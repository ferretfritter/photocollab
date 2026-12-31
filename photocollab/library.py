"""The photo library: importing originals, and changing the copies."""
import hashlib
import io
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import BinaryIO

from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

from . import dates, history, metadata, places, problems, videos
from .background import WORKERS, Job, Pace, ahead, turn
from .config import Config
from .db import Database

register_heif_opener()
Image.MAX_IMAGE_PIXELS = 400_000_000  # large TIFF scans are expected here
log = logging.getLogger("photocollab")

FORMATS = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp", ".heic", ".heif", ".gif", ".bmp"} | videos.FORMATS
SIZES = {"thumb": 480, "medium": 1000, "large": 2000, "full": 16000}  # `full` is for zooming in, and WebP can be no larger


class Refused(ValueError):
    """The request cannot be carried out; the message is shown to the user. `photo` is the one whose file is the reason."""

    def __init__(self, text: str, photo=None):
        super().__init__(text)
        self.photo = photo


def clean_source(value) -> str:
    text = re.sub(r"[^a-z0-9-]", "", str(value or "").lower())[:20]
    if not text:
        raise Refused("The source needs at least one letter or number.")
    return text


def clean_text(value, limit: int, what: str) -> str:
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", str(value or "").replace("\r\n", "\n")).strip()
    if len(text) > limit:
        raise Refused(f"That {what} is too long.")
    return text


def clean_name(value) -> str:
    name = re.sub(r"\s+", " ", clean_text(value, 100, "name"))
    if not name:
        raise Refused("Enter a name.")
    return name


def to_disk(path: Path) -> None:
    """Make sure a file outlasts a power cut before the database counts on it."""
    file = os.open(path, os.O_RDONLY)  # which also works for a folder
    try:
        os.fsync(file)
    finally:
        os.close(file)


def digest_of(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


class Library:
    def __init__(self, config: Config, db: Database):
        self.config, self.db = config, db
        self.scan_lock = threading.Lock()
        self.pace = Pace()  # of copying new photos
        self.writing = defaultdict(threading.Lock)  # one for each photo, so that no two make a new version of its file at once
        self.unwritten = threading.Event()  # tells `DetailsWriter` that there is a file to write
        self.status = {"running": False, "done": 0, "total": 0, "added": 0, "problems": 0, "finished_at": None, "note": None, "step": "", "file": None,
                       "error": None, "details": None, "failed_at": None}
        for folder in (config.library, config.cache):
            folder.mkdir(parents=True, exist_ok=True)
        self.note = config.library / ".moving"
        try:
            self._tidy()
        except OSError:
            log.exception("Could not tidy up after the last stop")
        self.retry_failed()

    # ---- starting again --------------------------------------------------

    def _tidy(self) -> None:
        """Finish or take back the change that was being made if PhotoCollab was stopped in the middle of one.

        Only files that PhotoCollab was working on are removed, never others it does not know.
        """
        with self.db.read() as con:
            for row in con.execute("SELECT id, path FROM photos WHERE replacing").fetchall():
                self._put_in_place(row["id"], row["path"])
            try:
                moving = json.loads(self.note.read_text())
            except (FileNotFoundError, ValueError):  # it was stopped before any file was moved
                moving = []
            for path in moving:
                if not con.execute("SELECT 1 FROM photos WHERE path = ?", (path,)).fetchone():
                    self._remove(self.config.library / path)
        self.note.unlink(missing_ok=True)
        for path in self.config.library.rglob(".*"):
            if re.match(r"\.(incoming\.|\d+\.working\.)", path.name):
                path.unlink(missing_ok=True)
        for path in self.config.cache.glob("*/*.tmp"):
            path.unlink(missing_ok=True)

    def retry_failed(self) -> None:
        """Give every file that could not be copied, looked at or written another try."""
        with self.db.write() as con:
            for table in ("seen_files", "face_scans", "contents"):
                con.execute(f"DELETE FROM {table} WHERE problem IS NOT NULL")
            con.execute("DELETE FROM errors")
            con.execute("UPDATE photos SET unwritten = 1 WHERE unwritten = 2")

    @staticmethod
    def failed(con, limit: int = 100) -> dict:
        """The files that something went wrong with, for the owner."""
        found = problems.listed(con)
        return {"count": len(found), "files": found[:limit]}

    # ---- filenames -------------------------------------------------------

    def choose_path(self, con, date: dict | None, source: str, original: str, photo_id: int | None = None) -> str:
        """The library path for a photo, moved on by a second at a time while it is taken."""
        now = con.execute("SELECT path FROM photos WHERE id = ?", (photo_id,)).fetchone()

        def taken(path):
            if con.execute("SELECT 1 FROM photos WHERE path = ? AND id IS NOT ?", (path, photo_id)).fetchone():
                return True
            # A file that the database does not know, such as after an older database was put back, may be the only one.
            return not (now and now["path"] == path) and os.path.lexists(self.config.library / path)

        ext = Path(original).suffix.lower()
        if date:
            when = dates.moment(date)
            while True:
                path = f"{when.year:04}/{when.month:02}/{when.year:04}{when:%m%d_%H%M%S}_{source}{ext}"
                if not taken(path):
                    return path
                when += timedelta(seconds=1)
        stem, number = re.sub(r"[^\w .()-]", "_", Path(original).stem).strip(". ")[:120] or "photo", 1
        path = f"Undated/{stem}{ext}"
        while taken(path):
            number += 1
            path = f"Undated/{stem}_{number}{ext}"
        return path

    # ---- importing -------------------------------------------------------

    @history.by_app("import")
    def scan(self) -> None:
        """Copy any new photos from the source folder. Only one scan runs at a time."""
        if not self.scan_lock.acquire(blocking=False):
            return
        try:
            self.status.update(running=True, done=0, total=0, added=0, problems=0, error=None, details=None, failed_at=None, note=None, step="Updating photos")
            self._redate()
            self._read_files_again()
            self.status["step"] = "Looking for new photos"
            new = self._new_files()
            self.status.update(step="Copying new photos", total=len(new))
            self.pace.begin()
            for start in range(0, len(new), 50):
                batch = new[start:start + 50]
                try:
                    tags = metadata.read([self.config.source / name for name, _ in batch])
                except (metadata.MetadataError, OSError, ValueError, subprocess.SubprocessError) as error:
                    log.warning("Could not read metadata for a batch: %s", error)
                    tags = None
                for name, stat in batch:
                    self.status["file"] = name
                    self._import_one(name, stat, None if tags is None else tags.get(str(self.config.source / name), {}))
                    self.pace.tick()
                    self.status["done"] += 1
        except Exception as error:
            log.exception("The scan stopped")
            self.status.update(error="The scan stopped early.", details=problems.technical(error, trace=True), failed_at=time.time())
        finally:
            self.pace.end()
            self.status.update(running=False, file=None, finished_at=time.time())
            self.scan_lock.release()

    def _new_files(self) -> list[tuple[str, os.stat_result]]:
        """New or changed photos in the source folder and every folder inside it."""
        with self.db.read() as con:
            # Files the system would not let us copy are tried again, because that is usually fixed without changing them.
            seen = {row["original"]: (row["size"], row["mtime"]) for row in con.execute(
                "SELECT * FROM seen_files WHERE problem IS NULL OR problem NOT LIKE '[Errno%'")}
        found, blocked, others, visited, photos, films, looked, trouble = [], [], Counter(), set(), 0, 0, 0, []

        def cannot_open(error: OSError) -> None:
            log.warning("Could not open %s: %s", error.filename, error.strerror)
            if isinstance(error, FileNotFoundError):  # missing, or removed while we were looking
                return
            blocked.append(os.path.relpath(error.filename, self.config.source))
            trouble.append(("folder", "The whole photo folder" if blocked[-1] == "." else blocked[-1], error))

        if self.config.import_folder.exists():  # if it is inside the photo folder, `Inbox` takes care of it
            here = os.stat(self.config.import_folder)
            visited.add((here.st_dev, here.st_ino))
        for folder, folders, files in os.walk(self.config.source, onerror=cannot_open, followlinks=True):
            here = os.stat(folder)
            if (here.st_dev, here.st_ino) in visited:  # a link back to a folder already covered
                folders.clear()
                continue
            visited.add((here.st_dev, here.st_ino))
            looked += 1
            folders[:] = sorted(f for f in folders if not f.startswith((".", "@")))
            for file in sorted(files):
                path = Path(folder, file)
                if file.startswith("."):
                    continue
                if path.suffix.lower() not in FORMATS:
                    others[path.suffix.lower() or "no extension"] += 1
                    continue
                if videos.is_video(file):
                    films += 1
                else:
                    photos += 1
                try:
                    stat = path.stat()
                    name = str(path.relative_to(self.config.source))
                    name.encode()
                except (OSError, UnicodeEncodeError) as error:
                    log.warning("Could not look at %r: %s", str(path), error)
                    self.status["problems"] += 1
                    trouble.append(("look", path.relative_to(self.config.source), error))
                    continue
                still_copying = 0 <= time.time() - stat.st_mtime < 5
                if not still_copying and seen.get(name) != (stat.st_size, stat.st_mtime):
                    found.append((name, stat))
        with self.db.write() as con:
            problems.clear(con, "look", "folder")
            for kind, name, error in trouble:
                problems.keep(con, kind, name, error)
        self.status["note"] = self._describe(looked, photos, films, blocked, others)
        log.info("Looked in %d folders: %d photos and %d videos, %d new", looked, photos, films, len(found))
        return found

    @staticmethod
    def _describe(folders: int, photos: int, films: int, blocked: list[str], others: Counter) -> str:
        """What the last look at the source folder found, in words that help fix a wrong setup."""
        if not folders and not blocked:
            return "The photo folder is missing. Check the line ending in :/photos in the compose file."
        if "." in blocked:
            return (f"PhotoCollab is not allowed to open the photo folder. Give user {os.getuid()} "
                    "permission to read it and the folders inside it.")
        parts = []
        if photos or films:
            kinds = [f"{count:,} {kind}{'s' * (count != 1)}" for count, kind in ((photos, "photo"), (films, "video")) if count]
            parts.append(f"Found {' and '.join(kinds)} in {folders:,} folder{'s' * (folders != 1)}.")
        elif others:
            kinds = ", ".join(kind for kind, _ in others.most_common(4))
            parts.append(f"No photos in {folders:,} folder{'s' * (folders != 1)}, only other files ({kinds}).")
        elif not blocked:
            parts.append(f"The photo folder has no files in it ({folders - 1:,} folder{'s' * (folders != 2)} inside). Check the "
                         "path before :/photos in the compose file. If your photos are in a TrueNAS dataset inside that "
                         "path, point to that dataset itself.")
        if blocked:
            names = ", ".join(sorted(blocked)[:3]) + (" and others" if len(blocked) > 3 else "")
            parts.append(f"User {os.getuid()} is not allowed to open {len(blocked):,} folder{'s' * (len(blocked) != 1)}: {names}.")
        return " ".join(parts)

    def _redate(self) -> None:
        """File photos again if their name now says more than when they were imported. Photos people changed are left alone."""
        untouched, moved = "SELECT * FROM photos WHERE modified_at = added_at", 0
        with self.db.read() as con:
            rows = con.execute(f"{untouched} ORDER BY original").fetchall()
        for row in rows:
            date, _ = dates.from_path(row["original"])
            old = json.loads(row["date"]) if row["date"] else None
            if not date or date == old or old and dates.within(old, date):
                continue
            with self.change() as con:
                if not con.execute(f"{untouched} AND id = ?", (row["id"],)).fetchone():
                    continue
                path = self.choose_path(con, date, row["source"], row["original"], row["id"])
                con.execute("UPDATE photos SET path = ?, name = ?, date = ?, date_label = ?, taken = ?, year = ? WHERE id = ?",
                            (path, Path(path).name, *self._date_columns(date), row["id"]))
                if path != row["path"]:
                    current, final = self.config.library / row["path"], self.config.library / path
                    self._moving(final, current)
                    shutil.copyfile(current, final)
                    to_disk(final)
            moved += 1
        if moved:
            log.info("Read better dates from the names of %d photos", moved)

    def _read_files_again(self) -> None:
        """Read the places, people's details and boxes in photos copied in before PhotoCollab knew about those."""
        with self.db.read() as con:
            rows = con.execute("SELECT id, path FROM photos WHERE NOT location_checked OR people_found IS NULL"
                               " OR regions_found IS NULL").fetchall()
        for start in range(0, len(rows), 50):
            batch = rows[start:start + 50]
            try:
                tags = metadata.read([self.config.library / row["path"] for row in batch])
            except (metadata.MetadataError, OSError, ValueError, subprocess.SubprocessError) as error:
                log.warning("Could not read places and people for a batch: %s", error)
                with self.db.write() as con:
                    for row in batch:
                        if con.execute("SELECT 1 FROM photos WHERE id = ?", (row["id"],)).fetchone():
                            problems.keep(con, "read", row["id"], error, row["id"])
                continue
            with self.db.write() as con:
                for row in batch:
                    found = tags.get(str(self.config.library / row["path"]))
                    if found is not None:  # it is missing if the photo was just moved, and is then read next time
                        self._save_found(con, row["id"], found)

    def _save_found(self, con, photo_id: int, tags: dict) -> None:
        """Keep what a file said by itself. It is only new the first time, before anything of ours is in the file."""
        con.execute("UPDATE photos SET location = ?, location_label = ?, location_checked = 1"
                    " WHERE id = ? AND NOT location_checked", (*self._location_columns(metadata.location(tags)), photo_id))
        con.execute("UPDATE photos SET people_found = ? WHERE id = ? AND people_found IS NULL",
                    (json.dumps(metadata.found_people(tags), ensure_ascii=False), photo_id))
        con.execute("UPDATE photos SET regions_found = ? WHERE id = ? AND regions_found IS NULL",
                    (json.dumps(metadata.found_regions(tags), ensure_ascii=False), photo_id))

    def _import_one(self, name: str, stat, tags: dict | None) -> None:
        """Copy in one photo. If its `tags` could not be read together with those of others, it is tried alone. A photo is
        not copied without them, because what the file says about its date and people would be lost."""
        original = self.config.source / name
        incoming = self.config.library / f".incoming{Path(name).suffix.lower()}"
        failed = None
        try:
            shutil.copyfile(original, incoming)
            to_disk(incoming)
            digest = digest_of(incoming)
            with self.db.read() as con:
                known = con.execute("SELECT 1 FROM photos WHERE sha256 = ? UNION SELECT 1 FROM erased WHERE sha256 = ?",
                                    (digest, digest)).fetchone()
            if not known:
                if tags is None:
                    tags = metadata.read([original]).get(str(original), {})
                if self.add(name, incoming, digest, tags):
                    self.status["added"] += 1
        except Exception as error:
            log.warning("Could not import %s: %s", name, error)
            failed = error
            self.status["problems"] += 1
        finally:
            incoming.unlink(missing_ok=True)
        with self.db.write() as con:
            con.execute("INSERT OR REPLACE INTO seen_files VALUES (?, ?, ?, ?)",
                        (name, stat.st_size, stat.st_mtime, failed and (str(failed)[:500] or type(failed).__name__)))
            if failed:
                problems.keep(con, "copy", name, failed)

    def _guess_date(self, name: str, tags: dict) -> tuple[dict | None, str | None]:
        """A date from the filename or folder, or one in the file that is more exact and not just the scan date."""
        date, source = dates.from_path(name)
        recorded = videos.recorded(tags) if videos.is_video(name) else None
        try:
            when = recorded or datetime.strptime(str(tags.get("DateTimeOriginal", ""))[:19], "%Y:%m:%d %H:%M:%S")
            if when.year >= 2000 and not recorded and not self.config.trust_exif_dates:
                return date, source
            exact = dates.from_moment(when)
        except ValueError:
            return date, source
        if not date:
            return exact, source
        # The 1st of a month and noon are what people and programs fill in when they do not know.
        if when.hour == 12 and not when.second:
            exact.pop("t")
        if when.day == 1 and date["k"] != "day":
            if when.month == 1:
                return date, source
            exact = {"k": "month", "y": when.year, "m": when.month}
        return (exact if dates.within(exact, date) else date), source

    @staticmethod
    def preview(path: Path) -> tuple[int, int, bytes]:
        """The width and height of a photo as it is shown, and its small thumbnail. This is the slowest part of `add`."""
        with videos.still(path) if videos.is_video(path) else Image.open(path) as image:
            preview = ImageOps.exif_transpose(image.convert("RGB") if image.mode not in ("RGB", "RGBA") else image)
            width, height = preview.size
            preview.thumbnail((SIZES["thumb"],) * 2)
            preview.convert("RGB").save(made := io.BytesIO(), "WEBP", quality=82)
        return width, height, made.getvalue()

    def add(self, name: str, incoming: Path, digest: str, tags: dict, moved: int = 0,
            preview: tuple[int, int, bytes] | None = None) -> int | None:
        """Put a photo in the library and return its number, or nothing if the same one came in meanwhile. `moved` says
        that it is from the import folder; see inbox.py. `preview` is what the function with that name made, if it was
        done already."""
        width, height, thumbnail = preview or self.preview(incoming)
        date, source = self._guess_date(name, tags)
        source = source or clean_source(self.config.default_source)
        description = str(tags.get("Description") or tags.get("ImageDescription") or "").strip()[:5000]
        people = tags.get("PersonInImage") or []
        people = list(people) if isinstance(people, list) else [people]
        details = metadata.found_people(tags)
        boxes = metadata.found_regions(tags)
        names = [entry.get("PersonName", "") for entry in details]
        names += [box.get("Name", "") for box in boxes.get("RegionList", []) if metadata.is_face(box)]
        people += [name for name in names if 0 < len(name.strip()) <= 100]
        now = time.time()
        with self.change() as con:
            if con.execute("SELECT 1 FROM photos WHERE sha256 = ?", (digest,)).fetchone():
                return None
            path = self.choose_path(con, date, source, name)
            photo_id = self.new_id(con, "photo")
            con.execute(
                "INSERT INTO photos (id, sha256, original, path, name, width, height, date, date_label, taken, year, source,"
                " description, added_at, modified_at, location, location_label, location_checked, people_found, regions_found, moved, seconds)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?,?,?)",
                (photo_id, digest, name, path, Path(path).name, width, height, *self._date_columns(date), source,
                 description, now, now, *self._location_columns(metadata.location(tags)),
                 json.dumps(details, ensure_ascii=False), json.dumps(boxes, ensure_ascii=False), moved, videos.seconds(name, tags)))
            self._set_people(con, photo_id, [str(p) for p in people])
            placed = self.config.library / path
            self._moving(placed)
            os.replace(incoming, placed)
            self._cache_path(photo_id, "thumb").write_bytes(thumbnail)
        return photo_id

    @staticmethod
    def new_id(con, kind: str) -> int:
        """The number for a new photo or face, never one that was used before."""
        return con.execute(f"SELECT max((SELECT coalesce(max(id), 0) FROM {kind}s),"
                           f" (SELECT coalesce(max({kind}_id), 0) FROM erased)) + 1").fetchone()[0]

    def _cache_path(self, photo_id: int, size: str) -> Path:
        folder = self.config.cache / f"{photo_id % 256:02x}"
        folder.mkdir(exist_ok=True)
        return folder / f"{photo_id}-{size}.webp"

    def copy_to_play(self, photo_id: int) -> Path:
        """Where the copy is of a video that browsers do not play themselves; see playing.py."""
        return self._cache_path(photo_id, "play").with_suffix(".mp4")

    def picture(self, photo_id: int, path: str, size: str, waiting: bool = False) -> Path:
        """A web copy of a photo, made the first time it is asked for. While a person is `waiting` for it, the work in
        the background makes room."""
        target = self._cache_path(photo_id, size)
        if waiting and not target.exists():
            with turn.first():
                return self.picture(photo_id, path, size)
        if not target.exists():
            partial = target.with_name(f"{target.stem}-{threading.get_ident()}.tmp")
            with videos.still(self.config.library / path) if videos.is_video(path) else Image.open(self.config.library / path) as image:
                # A JPEG can be opened smaller, which is faster. At twice the size that is needed, nobody sees a difference.
                image.draft("RGB", [max(1, 2 * SIZES[size] * side // max(image.size)) for side in image.size])
                image = ImageOps.exif_transpose(image.convert("RGB") if image.mode not in ("RGB", "RGBA") else image)
                image.thumbnail((SIZES[size],) * 2)
                image.convert("RGB").save(partial, "WEBP", quality=85)
            os.replace(partial, target)
            with self.db.read() as con:
                failed = con.execute("SELECT 1 FROM errors WHERE kind = 'picture' AND ref = ?", (str(photo_id),)).fetchone()
            if failed:
                with self.db.write() as con:
                    con.execute("DELETE FROM errors WHERE kind = 'picture' AND ref = ?", (str(photo_id),))
        return target

    def not_shown(self, photo_id: int, error: Exception) -> None:
        """Remember why no picture of a photo could be made, unless the photo is gone or was filed elsewhere just now."""
        log.warning("Could not make a picture of photo %s: %s", photo_id, error)
        with self.db.write() as con:
            photo = con.execute("SELECT path FROM photos WHERE id = ?", (photo_id,)).fetchone()
            if photo and not (isinstance(error, FileNotFoundError) and (self.config.library / photo["path"]).exists()):
                problems.keep(con, "picture", photo_id, error, photo_id)

    def face_picture(self, face, path: str) -> Path:
        """A small square picture of one face, made the first time it is asked for."""
        target = self._cache_path(face["photo_id"], f"face{face['id']}")
        if not target.exists():
            partial = target.with_name(f"{target.stem}-{threading.get_ident()}.tmp")
            with Image.open(self.picture(face["photo_id"], path, "large")) as image:
                width, height = image.size
                middle_x, middle_y = (face["x"] + face["w"] / 2) * width, (face["y"] + face["h"] / 2) * height
                half = max(face["w"] * width, face["h"] * height) * .7
                box = [round(v) for v in (middle_x - half, middle_y - half, middle_x + half, middle_y + half)]
                cut = image.convert("RGB").crop(box).rotate(90 * face["turn"], expand=True)
                cut.thumbnail((240, 240))
                cut.save(partial, "WEBP", quality=85)
            os.replace(partial, target)
        return target

    # ---- changing photos -------------------------------------------------

    @contextmanager
    def change(self):
        """A database change that may also move or replace one photo's file.

        The old file is removed only after the database has the change, and the new one is taken away if it never
        gets there. `_tidy` does the same at the next start if PhotoCollab is stopped in between.
        """
        with self.db.lock:
            self._old = self._new = self._ready = None
            self._later = False
            try:
                with self.db.write() as con:
                    yield con
            except BaseException:
                self._remove(self._new)
                if self._ready:
                    self._remove(self._working(*self._ready))
                self.note.unlink(missing_ok=True)
                raise
            if self._ready:
                self._put_in_place(*self._ready)
            self._remove(self._old)
            self.note.unlink(missing_ok=True)
            if self._later:
                self.unwritten.set()

    def _moving(self, new: Path | None, old: Path | None = None) -> None:
        """Say which file is about to be made, and which one is to go. Call it inside `change()`, before making it."""
        if new:
            new.parent.mkdir(parents=True, exist_ok=True)
        self.note.write_text(json.dumps([str(path.relative_to(self.config.library)) for path in (new, old) if path]))
        self._new, self._old = new, old

    def _working(self, photo_id: int, path: str) -> Path:
        """Where the new version of a photo is made."""
        final = self.config.library / path
        return final.with_name(f".{photo_id}.working{final.suffix}")

    def _put_in_place(self, photo_id: int, path: str) -> None:
        """Replace a photo by its new version, once the database has the change."""
        working, final = self._working(photo_id, path), self.config.library / path
        for made, place in ((metadata.sidecar(working), metadata.sidecar(final)), (working, final)):
            if made.exists():
                os.replace(made, place)
        with self.db.write() as con:
            con.execute("UPDATE photos SET replacing = 0 WHERE id = ?", (photo_id,))

    @staticmethod
    def _remove(path: Path | None) -> None:
        if path:
            path.unlink(missing_ok=True)
            metadata.sidecar(path).unlink(missing_ok=True)

    @staticmethod
    def _date_columns(date: dict | None) -> tuple:
        if not date:
            return None, "", None, None
        return json.dumps(date), dates.label(date), dates.moment(date).isoformat(), date["y"]

    @staticmethod
    def _location_columns(place: dict | None) -> tuple:
        return (json.dumps(place, ensure_ascii=False) if place else None), places.label(place)

    @staticmethod
    def _set_people(con, photo_id: int, names: list[str]) -> None:
        names = list(dict.fromkeys(clean_name(n) for n in names if str(n).strip()))
        for name in names:
            con.execute("INSERT OR IGNORE INTO people (name) VALUES (?)", (name,))
            con.execute("INSERT OR IGNORE INTO photo_people SELECT ?, id FROM people WHERE name = ?", (photo_id, name))
        con.execute("DELETE FROM photo_people WHERE photo_id = ? AND person_id NOT IN (SELECT people.id FROM json_each(?) JOIN people"
                    " ON name = value)", (photo_id, json.dumps(names, ensure_ascii=False)))
        # Taking a person off a photo also takes the name off their face. That face then stays apart, so that
        # it is not recognized as them again.
        for face in con.execute("SELECT faces.id, name FROM faces JOIN people ON people.id = person_id"
                                " WHERE photo_id = ? AND person_id NOT IN"
                                " (SELECT person_id FROM photo_people WHERE photo_id = ?)", (photo_id, photo_id)).fetchall():
            con.execute("UPDATE faces SET person_id = NULL, fixed = 1, group_id = (SELECT max(group_id) + 1 FROM faces)"
                        " WHERE id = ?", (face["id"],))
            con.execute("INSERT OR IGNORE INTO face_rejects (face_id, name) VALUES (?, ?)", (face["id"], face["name"]))
        Library._drop_unused_people(con)

    @staticmethod
    def _drop_unused_people(con) -> None:
        """Forget people without photos. Someone with details or relatives is kept, for when they are tagged again."""
        con.execute("DELETE FROM people WHERE born IS NULL AND died IS NULL AND description = '' AND links = '[]'"
                    " AND id NOT IN (SELECT person_id FROM photo_people) AND id NOT IN (SELECT person_id FROM family)")

    @staticmethod
    def people_of(con, photo_id: int) -> list[str]:
        return [row["name"] for row in con.execute(
            "SELECT name FROM people JOIN photo_people ON person_id = people.id WHERE photo_id = ? ORDER BY name",
            (photo_id,))]

    @staticmethod
    def details_of(con, photo_id: int) -> list[dict]:
        """The people in a photo with what is written about them into its file."""
        return [{"name": row["name"], "description": row["description"], "links": json.loads(row["links"])} for row in con.execute(
            "SELECT name, description, links FROM people JOIN photo_people ON person_id = people.id WHERE photo_id = ? ORDER BY name",
            (photo_id,))]

    @staticmethod
    def named_faces(con, photo_id: int) -> list[dict]:
        """Where the people in a photo are, which is written into its file."""
        return [dict(row) for row in con.execute(
            "SELECT name, x, y, w, h FROM faces JOIN people ON people.id = person_id WHERE photo_id = ? AND NOT hidden"
            " ORDER BY x, faces.id", (photo_id,))]

    @staticmethod
    def set_details(con, person_id: int, description: str, links: list[str]) -> None:
        """Change a person's details. `DetailsWriter` then writes them into the files of their photos."""
        links = json.dumps(links, ensure_ascii=False)
        if con.execute("UPDATE people SET description = ?, links = ? WHERE id = ? AND (description != ? OR links != ?)",
                       (description, links, person_id, description, links)).rowcount:
            con.execute("UPDATE photos SET unwritten = 1 WHERE id IN (SELECT photo_id FROM photo_people WHERE person_id = ?)",
                        (person_id,))

    @staticmethod
    def ages_in(con, photo_id: int, date: dict | None) -> dict[str, str]:
        """How old the people in a photo were on a date, for those whose birth date is known."""
        return {row["name"]: dates.age_label(json.loads(row["born"]), date, json.loads(row["died"] or "null")) for row in con.execute(
            "SELECT name, born, died FROM people JOIN photo_people ON person_id = people.id WHERE photo_id = ?"
            " AND born IS NOT NULL ORDER BY name", (photo_id,))} if date else {}

    def name_face(self, con, face, name: str) -> int:
        """Name one face and tag the person in its photo. Call it inside `change()`; returns the change, to undo it.
        This only takes a moment, because the file is written afterwards."""
        change = self.snapshot(con, face["photo_id"])
        people = self.people_of(con, face["photo_id"])
        self.set_face(con, face["id"], name)
        if name.lower() not in (n.lower() for n in people):
            self.update(con, face["photo_id"], later=True, people=[*people, name])
        else:  # the file has the name already, but not where they are
            self.update(con, face["photo_id"], later=True)
        return change

    def name_one_face(self, con, face, name: str) -> int:
        """Name or correct a face in its own photo only. Call it like `name_face`."""
        change = self.snapshot(con, face["photo_id"])
        before = self.people_of(con, face["photo_id"])
        self.set_face(con, face["id"], name)
        self.keep_apart(con, face["id"])
        if face["name"]:
            con.execute("INSERT OR IGNORE INTO face_rejects (face_id, name) VALUES (?, ?)", (face["id"], face["name"]))
        there = {row["name"].lower() for row in con.execute(
            "SELECT name FROM faces JOIN people ON people.id = person_id WHERE photo_id = ?", (face["photo_id"],))}
        gone = (face["name"] or "").lower()  # unless they have another face in this photo
        people = [n for n in before if n.lower() != gone or gone in there]
        if name.lower() not in (n.lower() for n in people):
            people.append(name)
        self.update(con, face["photo_id"], later=True, **({"people": people} if people != before else {}))
        return change

    def unname_face(self, con, face) -> int:
        """Take the wrong name off a face, and off its photo unless another face there has it. The face stays, to be
        named later, and is not taken for that person again. Call it like `name_face`."""
        change = self.snapshot(con, face["photo_id"])
        before = self.people_of(con, face["photo_id"])
        con.execute("UPDATE faces SET person_id = NULL WHERE id = ?", (face["id"],))
        self.keep_apart(con, face["id"])
        con.execute("INSERT OR IGNORE INTO face_rejects (face_id, name) VALUES (?, ?)", (face["id"], face["name"]))
        other = con.execute("SELECT 1 FROM faces JOIN people ON people.id = person_id WHERE photo_id = ? AND name = ?",
                            (face["photo_id"], face["name"])).fetchone()
        people = [n for n in before if n.lower() != face["name"].lower()]
        self.update(con, face["photo_id"], later=True, **({} if other else {"people": people}))
        return change

    def remove_face(self, con, face) -> int | None:
        """Take a face off its photo, with its name if it has one. The picture stays as it is. Returns the change of
        the photo's people, if any. The face is only hidden, so that it is not found again and can be brought back."""
        change = self.unname_face(con, face) if face["name"] else None
        con.execute("UPDATE faces SET hidden = 1 WHERE id = ?", (face["id"],))
        return change

    def forget_face(self, con, face) -> None:
        """Take back a face that was drawn just now, as if it had never been there: it may be found or drawn again.
        An empty row stays, so that its number is never used for another face."""
        self.remove_face(con, face)
        self.keep_apart(con, face["id"])
        con.execute("UPDATE faces SET x = 0, y = 0, w = 0, h = 0, unseen = 0, look = zeroblob(length(look)) WHERE id = ?", (face["id"],))

    @staticmethod
    def keep_apart(con, face_id: int) -> None:
        """Take a face out of its group for good, so that what is said about it is about this photo only."""
        con.execute("UPDATE faces SET fixed = 1, group_id = (SELECT max(group_id) + 1 FROM faces) WHERE id = ?", (face_id,))

    @staticmethod
    def set_face(con, face_id: int, name: str) -> None:
        """Say whose face it is. The person must be tagged in the photo before the change ends."""
        con.execute("INSERT OR IGNORE INTO people (name) VALUES (?)", (name,))
        con.execute("UPDATE faces SET person_id = (SELECT id FROM people WHERE name = ?), hidden = 0 WHERE id = ?",
                    (name, face_id))
        con.execute("DELETE FROM face_rejects WHERE face_id = ? AND name = ?", (face_id, name))

    def _photo(self, con, photo_id: int):
        """A photo about to be changed. What its file says by itself must be known, or it would be lost."""
        photo = con.execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone()
        if not photo["location_checked"] or photo["people_found"] is None or photo["regions_found"] is None:
            path = self.config.library / photo["path"]
            try:
                self._save_found(con, photo_id, metadata.read([path])[str(path)])
            except (metadata.MetadataError, KeyError, ValueError, OSError, subprocess.SubprocessError) as error:
                log.error("Could not read %s: %s", photo["path"], error)
                raise Refused("The photo's file could not be read, so nothing was changed.", dict(photo)) from error
            photo = con.execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone()
        return photo

    def snapshot(self, con, photo_id: int) -> int:
        """Remember how a photo is now, so the change about to be made can be undone."""
        photo = self._photo(con, photo_id)
        before = {"date": json.loads(photo["date"]) if photo["date"] else None, "source": photo["source"],
                  "description": photo["description"], "people": self.people_of(con, photo_id),
                  "found": json.loads(photo["people_found"]), "regions": json.loads(photo["regions_found"]),
                  "location": json.loads(photo["location"]) if photo["location"] else None,
                  "suggestions": {row["id"]: [row["status"], row["value"]] for row in con.execute(
                      "SELECT id, status, value FROM suggestions WHERE photo_id = ?", (photo_id,))},
                  "faces": [list(row) for row in con.execute(
                      "SELECT faces.id, group_id, fixed, name FROM faces LEFT JOIN people ON people.id = person_id"
                      " WHERE photo_id = ?", (photo_id,))],
                  "rejects": [list(row) for row in con.execute(
                      "SELECT face_id, name, everyone FROM face_rejects WHERE face_id IN"
                      " (SELECT id FROM faces WHERE photo_id = ?)", (photo_id,))]}
        return con.execute("INSERT INTO changes (photo_id, before, created_at, action_id)"
                           " VALUES (?, ?, ?, (SELECT action_id FROM acting))",
                           (photo_id, json.dumps(before), time.time())).lastrowid

    def update(self, con, photo_id: int, renamed: tuple[str, str] | None = None, later: bool = False, **new) -> str:
        """Set any of date, source, description, people and location, and write them all into the file.

        `renamed` says that someone has a new name, `found` and `regions` replace what the file said about people by
        itself, and `faces` puts the names on faces back as they were in a `snapshot`.
        Without anything new, only the file is brought up to date. With `later`, `DetailsWriter` writes the file, unless
        more than its people changed. Call it once inside `change()`, which tidies up
        the file it replaces.
        """
        photo = self._photo(con, photo_id)
        old_date = json.loads(photo["date"]) if photo["date"] else None
        date = new.get("date", old_date)
        source = new.get("source", photo["source"])
        description = new.get("description", photo["description"])
        found = new.get("found", json.loads(photo["people_found"]))
        regions = new.get("regions", json.loads(photo["regions_found"]))
        if "people" in new:
            before = {name.lower() for name in self.people_of(con, photo_id)}
            self._set_people(con, photo_id, new["people"])
            gone = before - {name.lower() for name in self.people_of(con, photo_id)}
            if "found" not in new:
                found = self._found_without(found, gone, renamed)
            if "regions" not in new and regions:
                boxes = [{**box, "Name": renamed[1]} if renamed and box.get("Name", "").lower() == renamed[0].lower() else box
                         for box in regions["RegionList"] if not self._box_goes(box, gone, renamed)]
                regions = {**regions, "RegionList": boxes} if boxes else {}
        for face_id, group_id, fixed, name in new.get("faces", []):
            con.execute("UPDATE faces SET group_id = ?, fixed = ?, person_id = (SELECT id FROM people WHERE name = ?)"
                        " WHERE id = ?", (group_id, fixed, name, face_id))
        old_place = json.loads(photo["location"]) if photo["location"] else None
        place = new.get("location", old_place)
        if place != old_place:
            con.execute("UPDATE photos SET location = ?, location_label = ?, location_checked = 1 WHERE id = ?",
                        (*self._location_columns(place), photo_id))
        refiled = date != old_date or source != photo["source"]
        path = self.choose_path(con, date, source, photo["original"], photo_id) if refiled else photo["path"]
        con.execute("UPDATE photos SET path = ?, name = ?, date = ?, date_label = ?, taken = ?, year = ?, source = ?,"
                    " description = ?, modified_at = ?, people_found = ?, regions_found = ?, unwritten = 0 WHERE id = ?",
                    (path, Path(path).name, *self._date_columns(date), source, description,
                     time.time() if new else photo["modified_at"], json.dumps(found, ensure_ascii=False),
                     json.dumps(regions, ensure_ascii=False), photo_id))

        if later and path == photo["path"] and place == old_place and (date, source, description) == (old_date, photo["source"], photo["description"]):
            con.execute("UPDATE photos SET unwritten = 1 WHERE id = ?", (photo_id,))
            self._later = True
            return path

        current, final = self.config.library / photo["path"], self.config.library / path
        if photo["seconds"] is not None:  # writing a large video takes long, so `DetailsWriter` does that and nobody waits
            if final != current:
                self._moving(final, current)
                try:
                    os.link(current, final)
                except OSError:  # this disk has no second names for a file
                    try:
                        shutil.copyfile(current, final)
                    except OSError as error:
                        raise Refused("The video could not be moved to its new folder, so nothing was changed.", dict(photo)) from error
                    to_disk(final)
            con.execute("UPDATE photos SET unwritten = 1 WHERE id = ?", (photo_id,))
            self._later = True
            return path
        final.parent.mkdir(parents=True, exist_ok=True)
        working = self._working(photo_id, path)
        try:
            shutil.copyfile(current, working)
            metadata.write(working, **self._contents(con, photo_id), clear_date=bool(old_date and not date), moved=place != old_place)
            to_disk(working)
            if final == current:  # `change()` puts it in place
                self._ready = photo_id, path
                con.execute("UPDATE photos SET replacing = 1 WHERE id = ?", (photo_id,))
                return path
            self._moving(final, current)
            if metadata.sidecar(working).exists():
                os.replace(metadata.sidecar(working), metadata.sidecar(final))
            os.replace(working, final)
        except BaseException as error:
            self._remove(working)
            if not isinstance(error, (metadata.MetadataError, OSError, subprocess.SubprocessError)):
                raise
            log.error("Could not write %s: %s", photo["path"], error)
            raise Refused("The change could not be written into the photo, so nothing was changed.", dict(photo)) from error
        return path

    def _contents(self, con, photo_id: int) -> dict:
        """What the database says that a photo's file should say, for `metadata.write`."""
        photo = con.execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone()
        known = {key: json.loads(photo[key]) if photo[key] else None for key in ("date", "location", "people_found", "regions_found")}
        return {"date": known["date"], "people": self.people_of(con, photo_id), "description": photo["description"],
                "source": photo["source"], "place": known["location"],
                "details": metadata.person_entries(self.details_of(con, photo_id), known["people_found"]),
                "faces": self.named_faces(con, photo_id), "size": (photo["width"], photo["height"]), "regions": known["regions_found"]}

    def file_to_give(self, photo_id: int, path: str) -> Path:
        """The photo's file for someone who is not the owner: without the notes about people, which only the owner sees.
        All else is the same, and the photo itself is not touched."""
        file = self.config.library / path
        if not self._may_have_notes(photo_id, file):
            return file
        target = self._cache_path(photo_id, "given").with_suffix(file.suffix)
        with self.writing[photo_id]:  # a browser asks for several parts of a video at once
            times = file.stat()
            if not target.exists() or target.stat().st_mtime_ns != times.st_mtime_ns:
                partial = target.with_name(f"{target.stem}-{threading.get_ident()}.tmp")
                try:
                    shutil.copyfile(file, partial)
                    metadata.without_notes(partial, metadata.patience(file))
                    os.utime(partial, ns=(times.st_atime_ns, times.st_mtime_ns))  # also lets a download go on after a break
                    os.replace(partial, target)
                finally:
                    partial.unlink(missing_ok=True)
        return target

    def _may_have_notes(self, photo_id: int, file: Path) -> bool:
        if file.suffix.lower() in metadata.SIDECAR_ONLY:  # they are in the file beside it, which is not given
            return False
        with self.db.read() as con:
            noted = any(person["description"] or person["links"] for person in self.details_of(con, photo_id))
            written = con.execute("SELECT NOT unwritten FROM photos WHERE id = ?", (photo_id,)).fetchone()
        return noted or not written or not written[0]

    def open_to_give(self, photo_id: int, path: str, notes: bool) -> BinaryIO:
        """The photo's file, opened to be sent with others. Without `notes` it is the same as in `file_to_give`, but no
        copy is kept, because those of thousands of photos would take a lot of room."""
        file = self.config.library / path
        if notes or not self._may_have_notes(photo_id, file):
            return file.open("rb")
        copy = self._cache_path(photo_id, "given").with_name(f"{photo_id}-given-{uuid.uuid4().hex}.tmp")
        try:
            shutil.copyfile(file, copy)
            metadata.without_notes(copy, metadata.patience(file))
            shutil.copystat(file, copy)
            return copy.open("rb")  # it can still be read after its name is gone
        finally:
            copy.unlink(missing_ok=True)

    def write_file(self, photo_id: int) -> None:
        """Bring the file of a photo marked `unwritten` up to date. The slow part is done without keeping others from
        making changes. If this photo is changed meanwhile, it stays marked, to be written again."""
        with self.writing[photo_id]:
            self._write_file(photo_id)

    def _write_file(self, photo_id: int) -> None:
        waiting = "SELECT path FROM photos WHERE id = ? AND unwritten = 1"
        with self.change() as con:
            photo = con.execute(waiting, (photo_id,)).fetchone()
            if not photo:  # another change has written it meanwhile
                return
            self._photo(con, photo_id)
            contents = self._contents(con, photo_id)
        path = photo["path"]
        working = self._working(photo_id, path)
        making = working.with_name(f".{photo_id}.working.next{working.suffix}")
        try:
            current = self.config.library / path
            if videos.is_video(path) and making.suffix.lower() in metadata.SIDECAR_ONLY:  # only the file beside it is made
                current.stat()
                metadata.write(making, **contents)
                to_disk(metadata.sidecar(making))
            else:
                shutil.copyfile(current, making)
                metadata.write(making, **contents, **(metadata.differs(making, contents) if videos.is_video(path) else {}))
                to_disk(making)
            with self.change() as con:
                photo = con.execute(waiting, (photo_id,)).fetchone()
                if not photo or photo["path"] != path or self._contents(con, photo_id) != contents:
                    return
                self._ready = photo_id, path
                con.execute("UPDATE photos SET unwritten = 0, replacing = 1 WHERE id = ?", (photo_id,))
                for made, place in ((metadata.sidecar(making), metadata.sidecar(working)), (making, working)):
                    if made.exists():
                        os.replace(made, place)
        except FileNotFoundError:
            with self.db.read() as con:
                photo = con.execute(waiting, (photo_id,)).fetchone()
            if photo and photo["path"] == path:  # it was not moved or deleted, but is gone
                raise
        finally:
            self._remove(making)

    @staticmethod
    def _box_goes(box: dict, gone: set[str], renamed: tuple[str, str] | None) -> bool:
        """Whether a box that was in the file is around the face of someone just taken off the photo."""
        name = box.get("Name", "").lower()
        return metadata.is_face(box) and name in gone and not (renamed and renamed[0].lower() == name)

    @staticmethod
    def _found_without(found: list[dict], gone: set[str], renamed: tuple[str, str] | None) -> list[dict]:
        """What a file said about people by itself, without those just taken off the photo and with new names."""
        kept = []
        for entry in found:
            names = metadata.names_in(entry)
            if renamed and renamed[0].lower() in names & gone:
                entry = {key: part for key, part in entry.items() if key.split("-")[0] != "PersonName"} | {"PersonName": renamed[1]}
            elif names & gone:
                continue
            kept.append(entry)
        return kept

    def erase(self, con, photo_id: int) -> None:
        """Delete a photo for good, with everything that is known about it. Call it inside `change()`, once."""
        photo = con.execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone()
        last = con.execute("SELECT coalesce(max(id), 0) FROM faces WHERE photo_id = ?", (photo_id,)).fetchone()[0]
        con.execute("INSERT OR REPLACE INTO erased VALUES (?, ?, ?)", (photo["sha256"], photo_id, last))
        con.execute("DELETE FROM face_rejects WHERE face_id IN (SELECT id FROM faces WHERE photo_id = ?)", (photo_id,))
        con.execute("DELETE FROM photos WHERE id = ?", (photo_id,))
        history.forget_photo(con, photo_id)
        self._drop_unused_people(con)
        for path in self._cache_path(photo_id, "thumb").parent.glob(f"{photo_id}-*"):
            path.unlink(missing_ok=True)
        self._moving(None, self.config.library / photo["path"])

    def undo(self, con, change_id: int) -> int:
        change = con.execute("SELECT * FROM changes WHERE id = ?", (change_id,)).fetchone()
        if not change:
            raise Refused("That change was already undone.")
        latest = con.execute("SELECT max(id) FROM changes WHERE photo_id = ?", (change["photo_id"],)).fetchone()[0]
        if latest != change_id:
            raise Refused("This photo was changed again since, so undo that change first.")
        history.about(change["action_id"])
        before = json.loads(change["before"])
        for suggestion_id, (status, value) in before["suggestions"].items():
            # A later suggestion can have the number of one that was withdrawn, or of an old comment.
            con.execute("UPDATE suggestions SET status = ?, value = ? WHERE id = ? AND photo_id = ? AND created_at <= ?",
                        (status, value, suggestion_id, change["photo_id"], change["created_at"]))
        keys = ("date", "source", "description", "people", "location", "found", "regions", "faces")  # older changes do not have the last ones
        self.update(con, change["photo_id"], **{key: before[key] for key in keys if key in before})
        was, now = [tuple(reject) for reject in before.get("rejects", [])], [tuple(row) for row in con.execute(
            "SELECT face_id, name, everyone FROM face_rejects WHERE face_id IN (SELECT id FROM faces WHERE photo_id = ?)",
            (change["photo_id"],))]
        con.executemany("DELETE FROM face_rejects WHERE face_id = ? AND name = ? AND everyone = ?", [r for r in now if r not in was])
        con.executemany("INSERT INTO face_rejects VALUES (?, ?, ?)", [r for r in was if r not in now])
        con.execute("DELETE FROM changes WHERE id = ?", (change_id,))
        return change["photo_id"]


class PictureMaker(Job):
    """Makes one of the web copies of all photos before anyone asks for them: the larger thumbnails, or what an enlarged
    photo shows. Making one takes a moment, and while a browser waits for several, a click on a photo has to wait too."""

    problem = "Preparing pictures stopped and will be tried again."

    def __init__(self, db: Database, library: Library, size: str):
        super().__init__()
        self.db, self.library, self.size = db, library, size
        self.upto = 0  # photos up to this number were seen to. Which have this copy shows in the cache itself

    WAITING = "FROM photos WHERE id > ? AND id NOT IN (SELECT photo_id FROM deleted)"

    def left(self, con) -> int:
        return con.execute(f"SELECT count(*) {self.WAITING}", (self.upto,)).fetchone()[0]

    def look(self, stopping: threading.Event | None = None) -> None:
        with self.db.read() as con:
            photos = con.execute(f"SELECT id, path {self.WAITING} ORDER BY id", (self.upto,)).fetchall()
        made = {path.name for path in self.library.config.cache.glob(f"*/*-{self.size}.webp")} if photos else ()
        missing = [photo for photo in photos if f"{photo['id']}-{self.size}.webp" not in made]
        if missing:
            self.upto = missing[0]["id"] - 1  # so that `left` does not count the ones that were made before a restart
        self.pace.begin()
        self.status.update(running=bool(missing), done=0, total=len(missing))
        for photo, making in ahead(self._make, missing, WORKERS):
            if stopping and stopping.is_set():
                return
            self.status["file"] = photo["path"]
            try:
                making.result()
            except Exception as error:  # it is tried again when someone looks at it
                self.library.not_shown(photo["id"], error)
            self.upto = photo["id"]
            self.pace.tick()
            self.status["done"] += 1
        if photos:
            self.upto = photos[-1]["id"]

    def _make(self, photo) -> None:
        picture = self.library.picture(photo["id"], photo["path"], self.size)
        with self.db.lock, self.db.read() as con:  # nothing may stay of a photo that was deleted for good meanwhile
            if not con.execute("SELECT 1 FROM photos WHERE id = ?", (photo["id"],)).fetchone():
                picture.unlink(missing_ok=True)


class DetailsWriter(Job):
    """Brings files up to date after what is written about their people changed, such as someone's details."""

    problem = "Writing details into files stopped and will be tried again."

    def __init__(self, db: Database, library: Library):
        super().__init__()
        self.db, self.library = db, library
        self.status["problems"] = 0
        self.hurry = library.unwritten

    def left(self, con) -> int:
        return con.execute("SELECT count(*) FROM photos WHERE unwritten = 1").fetchone()[0]

    def look(self, stopping: threading.Event | None = None) -> None:
        with self.db.read() as con:
            ids = [row[0] for row in con.execute("SELECT id FROM photos WHERE unwritten = 1 ORDER BY id")]
        if not ids:
            return
        self.status.update(running=True, done=0, total=len(ids), problems=0)
        self.pace.begin()
        for photo_id in ids:
            if stopping and stopping.is_set():
                return
            with self.db.read() as con:
                photo = con.execute("SELECT path FROM photos WHERE id = ?", (photo_id,)).fetchone()
            if not photo:  # it was deleted
                continue
            self.status["file"] = photo["path"]
            try:
                self.library.write_file(photo_id)
            except (Refused, metadata.MetadataError, OSError, subprocess.SubprocessError) as error:
                log.warning("Could not write people into %s: %s", photo["path"], error)
                self.status["problems"] += 1
                with self.db.write() as con:  # 2 marks files that could not be written, which `retry_failed` tries again
                    if con.execute("UPDATE photos SET unwritten = 2 WHERE id = ?", (photo_id,)).rowcount:
                        problems.keep(con, "write", photo_id, error, photo_id)
            self.pace.tick()
            self.status["done"] += 1
