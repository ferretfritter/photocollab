"""The import folder: photos that are put in it are moved into the library, so afterwards they are only there.

A file leaves the folder only after the library has the same photo, on disk and in the database. Until then `moved` is
`LEAVING` for that photo, so that the next start knows a file that still has to go if PhotoCollab was stopped in between.
No other file is ever deleted here: photos that are not taken in are put in a folder beside them. The only exception is what
computers leave in every folder, such as .DS_Store, and only to remove a folder that was emptied and has nothing else in it.
"""
import errno
import logging
import os
import shutil
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from . import history, metadata, problems
from .background import THREADS, Job, ahead
from .config import Config
from .db import Database
from .library import FORMATS, Library, Refused, digest_of, to_disk

log = logging.getLogger("photocollab")

LEAVING, GONE = 1, 2  # `photos.moved`: whether the file still has to be taken out of the import folder. Others have 0.
SETTLED = 8  # seconds that a file has to stay the same before it is taken, because it may still be being copied
QUIET = 60  # seconds in which nothing may arrive in the import folder before folders that were emptied are removed
LEFTOVERS = {".ds_store", "thumbs.db", "desktop.ini"}  # what computers put in folders by themselves, besides ._ files
ASIDE = "Not imported"
ALREADY, DELETED = "Already in PhotoCollab", "Deleted for good before"
WORKERS = min(16, THREADS)  # how many photos to copy and look at together; most of the time goes to the processor
ITSELF = "The import folder"  # what it is called in the list of problems


@dataclass
class Copy:
    """A photo of which the library has a copy on disk, but not in the database yet."""
    path: Path
    digest: str
    tags: dict
    preview: tuple[int, int, bytes]


class Inbox(Job):
    problem = "Moving photos in from the import folder stopped and will be tried again."

    def __init__(self, config: Config, db: Database, library: Library):
        super().__init__()
        self.config, self.db, self.library, self.folder = config, db, library, config.import_folder
        self.waiting: dict[str, tuple] = {}  # each file with how it looked, and since when it looks like that
        self.failed: dict[str, object] = {}  # what is in the list of problems, with how it looked then
        self.seen: dict[str, tuple] | None = None  # everything in the folder at the last look, with how it looked
        self.arrived = 0.0  # when something was last new or different
        self.emptied: set[Path] | None = None  # folders that files were taken out of
        self.status.update(moved=0, aside=0, others=0, folder=str(self.folder), usual=self.folder == config.data / "import")

    def again(self) -> None:
        """Try the files again that something went wrong with."""
        self.failed = {}
        self.hurry.set()

    @history.by_app("import")
    def look(self, stopping: threading.Event) -> None:
        try:
            files, trouble = self._find()
        except (OSError, Refused) as error:
            files, trouble = {}, {ITSELF: error}
        else:  # right after looking, because moving many photos takes long, and more may arrive meanwhile
            self._remove_empty()
        for name, error in trouble.items():
            if self.failed.get(name) != str(error):
                self._keep(name, str(error), error)
        self._forget([name for name in self.failed if name not in trouble and files.get(name) != self.failed[name]])
        now = time.monotonic()
        self.waiting = {name: self.waiting[name] if name in self.waiting and self.waiting[name][0] == sign else (sign, now)
                        for name, sign in files.items()}
        ready = [name for name, (_, since) in self.waiting.items() if now - since >= SETTLED and name not in self.failed]
        if ready:
            self.status.update(running=True, done=0, total=len(ready))
            self.pace.begin()
        try:
            self._move_all(ready, files, stopping)
        finally:  # copies that were made ahead, but not used because of a stop
            for copy in self.config.library.glob(".incoming.import*"):
                copy.unlink(missing_ok=True)

    def _move_all(self, ready: list[str], files: dict[str, tuple], stopping: threading.Event) -> None:
        """Copy and look at several photos at the same time, but add them to the library and remove their files one by one."""
        def copy(item):
            number, name = item
            return None if stopping.is_set() else self._copy(number, name, files[name])

        for (_, name), copying in ahead(copy, enumerate(ready), WORKERS):
            if stopping.is_set():
                return
            self.status["file"] = name
            try:
                if made := copying.result():
                    self._move(name, files[name], made)
            except (FileNotFoundError, sqlite3.IntegrityError) as error:
                if (self.folder / name).exists():
                    self._keep(name, files[name], error)  # and otherwise someone took it away meanwhile
            except Exception as error:
                self._keep(name, files[name], error)
            self.pace.tick()
            self.status["done"] += 1

    def _keep(self, name: str, sign, error: Exception) -> None:
        log.warning("Import folder, %r: %s", name, error)
        with self.db.write() as con:
            problems.keep(con, "import", name, error)
        self.failed[name] = sign

    def _forget(self, names: list[str]) -> None:
        if names:
            with self.db.write() as con:
                con.executemany("DELETE FROM errors WHERE kind = 'import' AND ref = ?",
                                [(name.encode("utf-8", "backslashreplace").decode(),) for name in names])
            for name in names:
                self.failed.pop(name, None)

    # ---- looking ---------------------------------------------------------

    @staticmethod
    def _sign(path: Path) -> tuple:
        """What changes when somebody writes to a file. Programs that copy can set the time it was modified, but not `ctime`."""
        stat = path.lstat()
        return stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns

    def _find(self) -> tuple[dict[str, tuple], dict[str, Exception]]:
        """The photos in the import folder, and what could not be looked at."""
        config = self.config
        if self.status["usual"]:
            self.folder.mkdir(exist_ok=True)
        elif not self.folder.is_dir():
            raise FileNotFoundError(errno.ENOENT, "The import folder is missing", str(self.folder))
        # Everything found here is taken away, so never look in the folders that PhotoCollab itself works with.
        theirs = {(stat.st_dev, stat.st_ino) for path in (config.source, config.data, config.library, config.cache, config.backups)
                  if path.exists() and (stat := path.stat())}
        if any(self.folder.resolve().is_relative_to(path.resolve()) for path in (config.library, config.cache, config.backups)):
            raise Refused("The import folder is inside a folder that PhotoCollab uses itself, so nothing is moved in. Choose another folder.")
        files, trouble, others, aside, seen = {}, {}, 0, 0, {}

        def cannot_open(error: OSError) -> None:
            if not isinstance(error, FileNotFoundError):
                where = os.path.relpath(error.filename, self.folder)
                trouble[ITSELF if where == "." else where] = error

        for folder, folders, names in os.walk(self.folder, onerror=cannot_open):
            try:
                here = os.stat(folder)
            except FileNotFoundError:
                continue
            if (here.st_dev, here.st_ino) in theirs:
                raise Refused("The import folder is or contains the photo folder or the data folder of PhotoCollab, so nothing is moved in."
                              " Choose a folder that is only for importing.")
            inside = os.path.relpath(folder, self.folder)
            if inside.split("/")[0] != ASIDE:
                seen[inside] = (here.st_ino,)  # not its times, because those also change when a file is taken out
            folders[:] = sorted(f for f in folders if not f.startswith((".", "@")))
            for file in sorted(names):
                path = Path(folder, file)
                name = str(path.relative_to(self.folder))
                if name.startswith(ASIDE + "/"):
                    aside += not file.startswith(".")
                    continue
                try:
                    seen[name] = self._sign(path)
                except FileNotFoundError:
                    continue
                except OSError as error:
                    trouble[name] = error
                    continue
                if file.startswith(".") or self._leftover(file):
                    continue
                if path.suffix.lower() not in FORMATS or path.is_symlink():
                    others += 1
                else:
                    try:
                        name.encode()
                        files[name] = seen[name]
                    except UnicodeEncodeError as error:
                        trouble[name] = error
        # While something is being copied in, there is a new file or folder, or one that grows, at every look.
        if self.seen is None or any(self.seen.get(name) != sign for name, sign in seen.items()):
            self.arrived = time.monotonic()
        self.seen = seen
        self.status.update(others=others, aside=aside)
        return files, trouble

    # ---- moving ----------------------------------------------------------

    def _copy(self, number: int, name: str, sign: tuple) -> Copy | None:
        """Copy one photo to the library's disk and read what is needed from it, or nothing if the file changes meanwhile.
        Several of these run at once, so nothing is decided or changed here."""
        file = self.folder / name
        if not os.access(file.parent, os.W_OK | os.X_OK):  # then it could only be copied, and not moved
            raise PermissionError(errno.EACCES, "Not allowed to take files out of this folder", str(file.parent))
        incoming = self.config.library / f".incoming.import{number}{file.suffix.lower()}"
        try:
            shutil.copyfile(file, incoming)
            to_disk(incoming)
            digest = digest_of(incoming)
            if self._sign(file) == sign:
                return Copy(incoming, digest, metadata.read([incoming]).get(str(incoming), {}), self.library.preview(incoming))
        except BaseException:
            incoming.unlink(missing_ok=True)
            raise
        incoming.unlink(missing_ok=True)
        return None

    def _move(self, name: str, sign: tuple, copy: Copy) -> None:
        """Take in one photo, or put it aside. If the file changes meanwhile it stays, and is looked at again later."""
        file = self.folder / name
        try:
            if self._sign(file) != sign:
                return
            with self.db.read() as con:
                photo = con.execute("SELECT id, original, moved FROM photos WHERE sha256 = ?", (copy.digest,)).fetchone()
                erased = con.execute("SELECT 1 FROM erased WHERE sha256 = ?", (copy.digest,)).fetchone()
            if erased:
                return self._put_aside(file, DELETED)
            if photo and (photo["moved"], photo["original"]) != (LEAVING, name):
                return self._put_aside(file, ALREADY)
            if photo:  # PhotoCollab was stopped before the file was gone, or was not allowed to remove it
                photo_id = photo["id"]
            else:
                photo_id = self.library.add(name, copy.path, copy.digest, copy.tags, moved=LEAVING, preview=copy.preview)
                if not photo_id:  # it came in from the photo folder at the same moment
                    return
            self._take_out(file, sign, copy.digest, photo_id)
        finally:
            copy.path.unlink(missing_ok=True)

    def _take_out(self, file: Path, sign: tuple, digest: str, photo_id: int) -> None:
        with self.db.read() as con:
            photo = con.execute("SELECT path FROM photos WHERE id = ?", (photo_id,)).fetchone()
        if not photo or not (self.config.library / photo["path"]).is_file():
            raise Refused("PhotoCollab's copy of this photo is missing, so the file stays in the import folder.")
        folder = (self.config.library / photo["path"]).parent
        while folder.is_relative_to(self.config.library):  # the name of the copy has to outlast a power cut too
            to_disk(folder)
            folder = folder.parent
        if digest_of(file) != digest or self._sign(file) != sign:
            return
        try:
            file.unlink()
        except OSError as error:
            raise Refused("The photo was copied in, but could not be taken out of the import folder.") from error
        with self.db.write() as con:
            con.execute("UPDATE photos SET moved = ? WHERE id = ?", (GONE, photo_id))
        self.status["moved"] += 1
        self.emptied.add(file.parent)

    def _put_aside(self, file: Path, why: str) -> None:
        """Keep a photo that is not taken in, in a folder that says why, where it is out of the way."""
        wanted = target = self.folder / ASIDE / why / file.relative_to(self.folder)
        target.parent.mkdir(parents=True, exist_ok=True)
        number = 1
        while os.path.lexists(target):
            number += 1
            target = wanted.with_name(f"{wanted.stem}_{number}{wanted.suffix}")
        os.rename(file, target)
        self.status["aside"] += 1
        self.emptied.add(file.parent)

    @staticmethod
    def _leftover(name: str) -> bool:
        return name.lower() in LEFTOVERS or name.startswith("._")

    def _emptied_before(self) -> set[Path]:
        """The folders that files were taken out of before PhotoCollab was started again."""
        with self.db.read() as con:
            names = [Path(row["original"]) for row in con.execute("SELECT original FROM photos WHERE moved")]
        for why in (ALREADY, DELETED):
            names += [path.relative_to(self.folder / ASIDE / why) for path in (self.folder / ASIDE / why).rglob("*") if path.is_file()]
        return {self.folder / folder for name in names for folder in name.parents}

    def _remove_empty(self) -> None:
        """Remove folders that were emptied here, once nothing arrives anymore: more may still be copied into them. Folders
        that were always empty stay, because someone may have made them to put photos in."""
        if self.emptied is None:
            self.emptied = self._emptied_before()
        if time.monotonic() - self.arrived < QUIET:
            return
        # Only real folders inside the import folder, so never one that a link leads to.
        for folder in [folder for folder in self.emptied if str(folder.relative_to(self.folder)) in self.seen]:
            while folder != self.folder:
                try:
                    inside = list(folder.iterdir())
                    if not all(self._leftover(path.name) and path.is_file() for path in inside):
                        break
                    for path in inside:
                        path.unlink()
                    folder.rmdir()  # which only works if there is still nothing in it
                except OSError:
                    break
                self.emptied.discard(folder)
                folder = folder.parent
