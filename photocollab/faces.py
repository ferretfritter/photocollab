"""Finding faces, and grouping the ones that look like the same person.

Every face belongs to a group. Naming a face names its group, and a new face that
joins a named group gets that name. A person can have several groups, for example
as a child and as an adult.

A face that was named or corrected in one photo only is `fixed`: it has a group of its own that no other face
joins. It still counts when guessing who an unnamed face looks like.
"""
import logging
import threading
import time
from concurrent.futures import Future
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

from . import history, models, problems
from .background import Job, ahead, turn, workers
from .config import Config
from .db import Database
from .library import Library, Refused
from .processor import Model

log = logging.getLogger("photocollab")

SAME = 0.5  # how alike a face and the faces of a group must be, on average, to count as one person; strangers rarely pass 0.35
MAYBE = 0.45  # how alike a face and the average look of a person must be to ask "is this Mary?"
SPLIT = 1  # the database's user_version after `_split_groups`
SURE = 0.75  # how certain the finder must be that something is a face
UNSURE = 0.6  # enough when someone asked to look at a photo again, for faces as upright as the others
TURNED = 0.85  # and for faces turned another way, because patterns are often taken for those
DRAWN = 0.5  # enough inside a box that someone drew
SMALLEST = 30  # pixels across, in a photo made LARGE
SMALL, LARGE, FULL = 640, 1600, 4000
STEPS = (8, 16, 32)  # the finder looks for small, medium and large faces on grids this far apart
OUTPUTS = [f"{name}_{step}" for name in ("cls", "obj", "bbox", "kps") for step in STEPS]


@dataclass
class Face:
    """Where a face is, as fractions of the upright photo, and what it looks like."""
    x: float
    y: float
    w: float
    h: float
    score: float  # how certain it is, times how large it is, to choose the best picture of someone
    look: np.ndarray
    turn: int = 0  # quarter turns to the left that make it upright


class Engine:
    """The two models. Big faces are missed in a large picture and small ones in a small picture, so it looks at both."""

    length = 128  # how many numbers describe a look

    def __init__(self, folder: Path):
        cv2.setNumThreads(1)
        finder = Path(__file__).parent / "yunet.onnx"  # models.FINDER for pictures of any size, see tools/build_yunet.py
        self.finder = Model(finder, (1, 3, SMALL, SMALL))
        # A graphics card needs far longer to get ready for another size of picture than to look at one. So there it has
        # one model for small and one for large pictures, and each only ever gets squares of the same size.
        self.large_finder = Model(finder, (1, 3, LARGE, LARGE)) if self.finder.gpu else self.finder
        self.comparer = Model(folder / models.COMPARER, (1, 3, 112, 112))
        self.straightener = cv2.FaceRecognizerSF.create(str(folder / models.COMPARER), "")

    @property
    def processor(self) -> dict:
        return next((model.processor for model in (self.finder, self.large_finder) if not model.gpu), self.comparer.processor)

    def _find(self, image: np.ndarray, certain: float = SURE) -> np.ndarray:
        """Rows of left, top, width, height, five points on the face, and certainty."""
        height, width = image.shape[:2]
        side = SMALL if max(height, width) <= SMALL else LARGE
        finder = self.finder if side == SMALL else self.large_finder
        space = (side, side) if finder.gpu and max(height, width) <= side else (-(-height // 32) * 32, -(-width // 32) * 32)
        pixels = np.zeros((1, 3, *space), np.float32)
        pixels[0, :, :height, :width] = image.transpose(2, 0, 1)
        out = finder.run(OUTPUTS, {"input": pixels})
        rows = []
        for step, cls, obj, box, points in zip(STEPS, *(out[i:i + 3] for i in range(0, 12, 3))):
            sure = np.sqrt(np.clip(cls[0, :, 0], 0, 1) * np.clip(obj[0, :, 0], 0, 1))
            at = np.flatnonzero(sure >= certain)
            corner = np.stack([at % (pixels.shape[3] // step), at // (pixels.shape[3] // step)], 1).astype(np.float32)
            middle, size = (corner + box[0, at, :2]) * step, np.exp(box[0, at, 2:]) * step
            rows.append(np.hstack([middle - size / 2, size, (points[0, at] + np.tile(corner, 5)) * step, sure[at, None]]))
        rows = np.concatenate(rows).astype(np.float32)
        keep = cv2.dnn.NMSBoxes(rows[:, :4].tolist(), rows[:, 14].tolist(), 0, 0.3)
        return rows[np.asarray(keep, int).ravel()]

    def _compare(self, face: np.ndarray) -> np.ndarray:
        look = self.comparer.run(["fc1"], {"data": face[:, :, ::-1].transpose(2, 0, 1)[None].astype(np.float32)})[0][0]
        return look / np.linalg.norm(look)

    @staticmethod
    def _shrink(image: Image.Image, longest: int) -> np.ndarray:
        image = image.copy()
        image.thumbnail((longest, longest), Image.Resampling.LANCZOS)
        return np.ascontiguousarray(np.asarray(image)[:, :, ::-1])

    def _turn(self, image: np.ndarray, certain: float = SURE) -> tuple[int, float]:
        """How many quarter turns make the faces upright. Scans are often sideways, and the
        finder also accepts upside-down faces, but it is always surest of upright ones."""
        sure = [float(self._find(np.ascontiguousarray(np.rot90(image, turn)), certain)[:, 14].sum()) for turn in range(4)]
        best = int(np.argmax(sure))
        return best, sure[best]

    def find(self, path: Path) -> list[Face]:
        photo = self._open(path)
        small, large = self._shrink(photo, SMALL), self._shrink(photo, LARGE)
        turn, sure = self._turn(small)
        if not sure:
            turn, sure = self._turn(large)
        if not sure:
            return []
        photo = photo.rotate(90 * turn, expand=True)
        width, height = photo.size
        rows = []
        for image in (small, large):
            image = np.ascontiguousarray(np.rot90(image, turn))
            found = self._find(image).copy()
            found[:, :14] *= width / image.shape[1]
            rows.append(found)
        rows = np.concatenate(rows)
        keep = cv2.dnn.NMSBoxes(rows[:, :4].tolist(), rows[:, 14].tolist(), 0, 0.3)
        faces = []
        for row in rows[np.asarray(keep, int).ravel()]:
            size = float(row[2])
            if size * LARGE / max(width, height, LARGE) < SMALLEST:
                continue
            box = [row[0] / width, row[1] / height, row[2] / width, row[3] / height]
            faces.append(self._face(photo, row, self._turn_back([float(v) for v in box], turn), turn))
        return faces

    @staticmethod
    def _open(path: Path) -> Image.Image:
        with Image.open(path) as opened:
            opened.draft("RGB", (FULL, FULL))
            photo = ImageOps.exif_transpose(opened.convert("RGB"))
        photo.thumbnail((FULL, FULL))
        return photo

    def find_more(self, path: Path) -> list[Face]:
        """Look much harder than `find`: also for faces that are less certain, tiny, or not as upright as the others."""
        photo = self._open(path)
        small, large = self._shrink(photo, SMALL), self._shrink(photo, LARGE)
        best, sure = self._turn(large)
        if not sure:
            best, _ = self._turn(large, UNSURE)
        found, turned = [], {}
        for turn in range(4):
            turned[turn] = photo.rotate(90 * turn, expand=True)
            width, height = turned[turn].size
            parts = [(np.ascontiguousarray(np.rot90(image, turn)), 0, 0, width / np.rot90(image, turn).shape[1]) for image in (small, large)]
            if turn == best and max(width, height) > LARGE:  # in full size, in pieces that overlap
                step = LARGE * 3 // 4
                parts += [(np.ascontiguousarray(np.asarray(turned[turn].crop((x, y, min(x + LARGE, width), min(y + LARGE, height))))[:, :, ::-1]), x, y, 1)
                          for x in range(0, max(1, width - LARGE + step), step) for y in range(0, max(1, height - LARGE + step), step)]
            for image, left, top, scale in parts:
                for row in self._find(image, UNSURE if turn == best else TURNED):
                    row = row.copy()
                    row[:14] *= scale
                    row[0:2] += left, top
                    row[4:14] += np.tile(np.float32([left, top]), 5)
                    if row[2] >= SMALLEST:
                        found.append((turn, row, self._turn_back([float(v) for v in row[:4] / [width, height, width, height]], turn)))
        faces = []
        for turn, row, box in sorted(found, key=lambda item: -item[1][14]):
            if not any(_same_place(box, (face.x, face.y, face.w, face.h)) for face in faces):
                faces.append(self._face(turned[turn], row, box, turn))
        return faces

    def look_at(self, path: Path, box: tuple[float, float, float, float]) -> Face | None:
        """The face in a box that someone drew, or None if it is not clear enough to compare with others."""
        photo = self._open(path)
        (width, height), (x, y, w, h) = photo.size, box
        middle, side = (x * width + w * width / 2, y * height + h * height / 2), 2 * max(w * width, h * height)
        corner = [round(at - side / 2) for at in middle]
        around = photo.crop((*corner, *(round(at + side) for at in corner)))
        found = []
        for size in (160, 320, SMALL):
            image = np.ascontiguousarray(np.asarray(around.resize((size, size), Image.Resampling.LANCZOS))[:, :, ::-1])
            for turn in range(4):
                for row in self._find(np.ascontiguousarray(np.rot90(image, turn)), DRAWN):
                    row = row.copy()
                    row[:14] *= around.width / size
                    part = self._turn_back([float(v) / around.width for v in row[:4]], turn)
                    place = [(corner[0] + part[0] * around.width) / width, (corner[1] + part[1] * around.width) / height,
                             part[2] * around.width / width, part[3] * around.width / height]
                    if _same_place(place, box):
                        found.append((float(row[14]), turn, row))
        if not found:
            return None
        _, turn, row = max(found, key=lambda item: item[0])
        return self._face(around.rotate(90 * turn, expand=True), row, list(box), turn)

    def _face(self, photo: Image.Image, row: np.ndarray, box: list[float], turn: int) -> Face:
        """A face with its look. The photo is already turned, and the box is where the face is in the upright photo."""
        left, top = max(0.0, box[0]), max(0.0, box[1])
        return Face(left, top, min(1.0, box[0] + box[2]) - left, min(1.0, box[1] + box[3]) - top,
                    float(row[14]) * min(float(row[2]), 200), self._compare(self._straighten(photo, row)), turn)

    def _straighten(self, photo: Image.Image, row: np.ndarray) -> np.ndarray:
        """The face as the comparer wants it, cut out first so that a large face is made smaller smoothly."""
        x, y, w, h = (float(v) for v in row[:4])
        margin, scale = max(w, h) / 2, min(1.0, 160 / w)
        left, top = int(x - margin), int(y - margin)
        cut = photo.crop((left, top, int(x + w + margin), int(y + h + margin)))
        cut = cut.resize([max(1, round(side * scale)) for side in cut.size], Image.Resampling.LANCZOS)
        moved = row.copy()
        moved[0:14:2] = (moved[0:14:2] - left) * scale
        moved[1:14:2] = (moved[1:14:2] - top) * scale
        moved[2:4] = w * scale, h * scale
        return self.straightener.alignCrop(np.ascontiguousarray(np.asarray(cut)[:, :, ::-1]), moved)

    @staticmethod
    def _turn_back(box: list[float], turn: int) -> list[float]:
        x, y, w, h = box
        for _ in range(turn):  # undo one quarter turn to the left at a time
            x, y, w, h = 1 - y - h, x, h, w
        return [x, y, w, h]


def _same_place(a, b) -> bool:
    """Whether two boxes of left, top, width and height are about the same face."""
    shared = max(0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])) * max(0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
    one, other = a[2] * a[3], b[2] * b[3]
    return shared > 0.3 * (one + other - shared) or shared > 0.6 * min(one, other)


def _looks(rows) -> np.ndarray:
    return np.frombuffer(b"".join(row["look"] for row in rows), np.float32).reshape(len(rows), -1)


def _averages(rows, key) -> tuple[list, np.ndarray]:
    """The average look of the faces that share a key.

    Two of these multiplied say how alike the faces are on average. Do not make them as long as a single look before
    comparing with SAME: what the faces of a group have in common, such as being a child or a blurry scan, then counts
    more with every face, until a large group takes in strangers. For a guess that is fine, see `_directions`."""
    if not rows:
        return [], np.empty((0, 0), np.float32)
    keys = {}
    index = np.array([keys.setdefault(key(row), len(keys)) for row in rows])
    looks = _looks(rows)
    counts = np.bincount(index)
    # Added up in one go for each key, which is much faster than one face at a time.
    total = np.add.reduceat(looks[np.argsort(index, kind="stable")], np.cumsum(counts) - counts, axis=0)
    return list(keys), total / counts[:, None].astype(np.float32)


def _directions(averages: np.ndarray) -> np.ndarray:
    return averages / np.maximum(np.linalg.norm(averages, axis=1, keepdims=True), 1e-6)


def _parts(looks: np.ndarray) -> list[list[int]]:
    """Which of these faces are one person, the largest part first. It joins parts that are each most like the other,
    until none are alike enough."""
    parts, totals = [[i] for i in range(len(looks))], looks.copy()
    while True:
        averages = totals / np.array([len(part) for part in parts], np.float32)[:, None]
        alike = averages @ averages.T
        np.fill_diagonal(alike, -1)
        best = alike.argmax(1)
        top = int(alike.max(1).argmax())
        if alike[top, best[top]] < SAME:
            return sorted(parts, key=len, reverse=True)
        pairs = {(min(i, j), max(i, j)) for i, j in enumerate(best.tolist()) if best[j] == i and alike[i, j] >= SAME}
        for i, j in pairs or {(top, int(best[top]))}:  # with equally alike faces there may be no such pair
            parts[i], parts[j], totals[i] = parts[i] + parts[j], [], totals[i] + totals[j]
        kept = [i for i, part in enumerate(parts) if part]
        parts, totals = [parts[i] for i in kept], totals[kept]


def not_these(con) -> dict[int, set[str]]:
    """Names, in lower case, that unnamed groups were said not to have: for the whole group, or for each of its faces."""
    result = {}
    for row in con.execute(
            "SELECT group_id, lower(r.name) AS name FROM face_rejects r JOIN faces f ON f.id = face_id WHERE person_id IS NULL"
            " GROUP BY group_id, lower(r.name) HAVING max(everyone) OR count(*) = (SELECT count(*) FROM faces o"
            " WHERE o.group_id = f.group_id AND o.person_id IS NULL AND NOT o.hidden)"):
        result.setdefault(row["group_id"], set()).add(row["name"])
    return result


def named_looks(con) -> tuple[list[tuple[str, int]], np.ndarray]:
    """What everyone with a name looks like in each of their groups, to compare others with."""
    named, looks = _averages(con.execute(
        "SELECT name, group_id, look FROM faces JOIN people ON people.id = person_id").fetchall(),
        lambda row: (row["name"], row["group_id"]))
    return named, _directions(looks)


def guesses(con, groups: list[int], people=None) -> dict[int, list[str]]:
    """Names of people that unnamed groups look like, likeliest first. A group gets no more after one that
    was wrong, or after the owner cleared all suggested names. `people` is what `named_looks` returns, if it is known."""
    if not groups:
        return {}
    named, known = people or named_looks(con)
    marks = ",".join("?" * len(groups))
    unnamed, looks = _averages(con.execute(  # older versions did not keep which name was taken off a fixed face
        "SELECT group_id, look FROM faces WHERE person_id IS NULL"
        f" AND (NOT fixed OR id IN (SELECT face_id FROM face_rejects)) AND group_id IN ({marks})", groups).fetchall(),
        lambda row: row["group_id"])
    if not named or not unnamed:
        return {}
    looks = _directions(looks)
    result = {group: {} for group in unnamed}
    silent = {*not_these(con), *(row[0] for row in con.execute(
        f"SELECT group_id FROM faces WHERE quiet AND person_id IS NULL AND group_id IN ({marks})", groups))}
    for start in range(0, len(unnamed), 1000):  # few pairs are alike, so only those are looked at one by one
        alike = looks[start:start + 1000] @ known.T
        rows, columns = np.nonzero(alike >= MAYBE)
        for at in np.argsort(-alike[rows, columns], kind="stable").tolist():
            group = unnamed[start + rows[at]]
            if group not in silent:
                result[group][named[columns[at]][0]] = True  # a name with several groups counts once, where it is likeliest
    return {group: list(names) for group, names in result.items()}


class FaceFinder(Job):
    """Finds the faces in every photo of the library."""

    problem = "Looking for faces stopped and will be tried again."

    def __init__(self, config: Config, db: Database, library: Library):
        super().__init__()
        self.config, self.db, self.library = config, db, library
        self.engine, self.caught_up = None, False

    def open(self) -> None:
        self.engine = self.engine or Engine(self.config.models)
        self.status["processor"] = self.engine.processor

    WAITING = "FROM photos WHERE seconds IS NULL AND id NOT IN (SELECT photo_id FROM face_scans) AND id NOT IN (SELECT photo_id FROM deleted)"

    def left(self, con) -> int:
        return con.execute(f"SELECT count(*) {self.WAITING}").fetchone()[0]

    @history.by_app("faces")
    def look(self, stopping: threading.Event | None = None) -> None:
        """Look at every photo that was not looked at yet."""
        self.status.update(done=0)
        if not self.caught_up:
            self._catch_up()
            self.caught_up = True
        self._recognize_waiting(stopping)
        while not (stopping and stopping.is_set()):
            with self.db.read() as con:
                left = self.left(con)
                photos = con.execute(f"SELECT id, path {self.WAITING} ORDER BY id LIMIT 200").fetchall()
            if not photos:
                break
            self.status.update(running=True, total=self.status["done"] + left, file=photos[0]["path"])
            self.pace.begin()
            for photo, finding in ahead(self._find, photos, workers(self.engine.processor)):
                if stopping and stopping.is_set():
                    return
                self.status["file"] = photo["path"]
                self._look_at(photo["id"], photo["path"], finding)
                self.pace.tick()
                self.status["done"] += 1
                self.status["processor"] = self.engine.processor
            while self._join_groups():
                pass

    def _catch_up(self) -> None:
        """Join groups and tag recognized people, in case PhotoCollab was stopped between finding faces and doing that."""
        self._split_groups()
        while self._join_groups():
            pass
        with self.db.read() as con:
            rows = con.execute(
                "SELECT faces.id, name FROM faces JOIN (SELECT group_id, max(person_id) AS person FROM faces GROUP BY group_id) known"
                " ON known.group_id = faces.group_id JOIN people ON people.id = person"
                " WHERE person_id IS NULL AND NOT hidden AND NOT fixed").fetchall()
        for row in rows:
            self._tag(row["id"], row["name"])

    def _split_groups(self) -> None:
        """Once, take apart the groups that versions before 0.9.24 made too easily. No face gets or loses a name:
        someone whose group is taken apart has several groups afterwards."""
        with self.db.write() as con:
            if con.execute("PRAGMA user_version").fetchone()[0] >= SPLIT:
                return
            groups = {}
            for row in con.execute("SELECT id, group_id, look FROM faces WHERE NOT fixed ORDER BY id"):
                groups.setdefault(row["group_id"], []).append(row)
            for rows in groups.values():
                for part in _parts(_looks(rows))[1:]:  # the largest part stays the group
                    group = new_group(con)
                    con.executemany("UPDATE faces SET group_id = ? WHERE id = ?", [(group, rows[i]["id"]) for i in part])
            con.execute(f"PRAGMA user_version = {SPLIT}")

    def _find(self, photo) -> list[Face]:
        return self.engine.find(self.config.library / photo["path"])

    def _look_at(self, photo_id: int, path: str, finding: Future) -> None:
        found, problem, failed = [], None, None
        for attempt in range(3):
            try:
                found, problem = self.engine.find(self.config.library / path) if attempt else finding.result(), None
                failed = None
                break
            except FileNotFoundError as error:  # it was renamed while we were looking
                problem, failed = str(error), error
                with self.db.read() as con:
                    photo = con.execute("SELECT path FROM photos WHERE id = ?", (photo_id,)).fetchone()
                if not photo:  # it was deleted
                    return
                path = photo["path"]
            except Exception as error:
                problem, failed = str(error)[:500] or type(error).__name__, error
                break
        if problem:
            log.warning("Could not look for faces in %s: %s", path, problem)
        with self.db.write() as con:
            if not con.execute("SELECT 1 FROM photos WHERE id = ?", (photo_id,)).fetchone():
                return
            con.execute("INSERT OR REPLACE INTO face_scans VALUES (?, ?)", (photo_id, problem))
            if failed:
                problems.keep(con, "faces", photo_id, failed, photo_id)
            joined = self._add(con, photo_id, found)
        for face_id, name in joined:
            self._tag(face_id, name)

    def find_more(self, photo_id: int) -> None:
        """Look at one photo again, harder. All its faces stay, also those that were removed, and only others are added."""
        with turn.first():
            found = self._with_file(photo_id, lambda path: self.engine.find_more(path))
        with self.db.write() as con:
            if not con.execute("SELECT 1 FROM photos WHERE id = ?", (photo_id,)).fetchone():
                return
            con.execute("INSERT OR REPLACE INTO face_scans VALUES (?, NULL)", (photo_id,))
            joined = self._add(con, photo_id, found)
        for face_id, name in joined:
            self._tag(face_id, name)

    def add_drawn(self, photo_id: int, box: tuple[float, float, float, float]) -> int:
        """Add a face where someone drew a box, and return its id. It can be named at once, because nothing is looked at
        yet: `recognize` does that, at the latest when the job comes by."""
        with self.db.write() as con:
            if not con.execute("SELECT 1 FROM photos WHERE id = ?", (photo_id,)).fetchone():
                raise Refused("That photo was not found.")
            others = con.execute("SELECT x, y, w, h, turn FROM faces WHERE photo_id = ? AND NOT hidden", (photo_id,)).fetchall()
            if any(_same_place(box, tuple(other)[:4]) for other in others):
                raise Refused("There is a frame around that face already.")
            # Nothing is like an empty look, so until it is looked at, only a person can name this face.
            look = np.zeros((self.engine or Engine).length, np.float32)
            face_id = self.library.new_id(con, "face")
            con.execute("INSERT INTO faces (id, photo_id, group_id, x, y, w, h, score, look, turn, fixed, unseen) VALUES (?,?,?,?,?,?,?,0,?,?,1,1)",
                        (face_id, photo_id, new_group(con), *box, look.tobytes(), others[0]["turn"] if others else 0))
        return face_id

    def recognize(self, face_id: int) -> bool:
        """Look at a face that someone drew. Returns whether it is clear enough to recognize. A name that it got
        meanwhile stays, and then the look only helps to find that person in other photos."""
        waiting = "SELECT * FROM faces WHERE id = ? AND unseen"
        with self.db.read() as con:
            face = con.execute(waiting, (face_id,)).fetchone()
            if not face:
                done = con.execute("SELECT look FROM faces WHERE id = ?", (face_id,)).fetchone()
                return bool(done and _looks([done]).any())
        with turn.first():
            box = tuple(face[key] for key in "xywh")
            found = self._with_file(face["photo_id"], lambda path: self.engine.look_at(path, box))
        joined = []
        with self.db.write() as con:
            face = con.execute(waiting, (face_id,)).fetchone()
            if not face:  # it was taken back, or somebody else was first
                return False
            con.execute("UPDATE faces SET unseen = 0 WHERE id = ?", (face_id,))
            if not found:
                return False
            con.execute("UPDATE faces SET score = ?, look = ?, turn = ? WHERE id = ?",
                        (found.score, found.look.astype(np.float32).tobytes(), found.turn, face_id))
            answered = con.execute("SELECT 1 FROM face_rejects WHERE face_id = ?", (face_id,)).fetchone()
            if not (face["person_id"] or face["hidden"] or answered):
                there = con.execute("SELECT group_id, person_id FROM faces WHERE photo_id = ? AND id != ?",
                                    (face["photo_id"], face_id)).fetchall()
                group = self._choose(con, [found], there, drawn=True).get(0, face["group_id"])
                con.execute("UPDATE faces SET group_id = ?, fixed = 0 WHERE id = ?", (group, face_id))
                joined = con.execute("SELECT name FROM faces JOIN people ON people.id = person_id WHERE group_id = ? LIMIT 1",
                                     (group,)).fetchall()
        for row in joined:
            self._tag(face_id, row["name"])
        return True

    def _recognize_waiting(self, stopping: threading.Event | None) -> None:
        """Look at the faces that were drawn while PhotoCollab could not, or was stopped."""
        with self.db.read() as con:
            waiting = [row[0] for row in con.execute("SELECT id FROM faces WHERE unseen ORDER BY id")]
        for face_id in waiting:
            if stopping and stopping.is_set():
                return
            try:
                self.recognize(face_id)
            except Exception as error:
                log.warning("Could not look at a drawn face: %s", error)
                with self.db.write() as con:  # it can still be named by hand
                    con.execute("UPDATE faces SET unseen = 0 WHERE id = ?", (face_id,))

    def _with_file(self, photo_id: int, work):
        if not self.engine:
            raise Refused("Looking for faces has not started yet. Try again in a minute.")
        for attempt in range(3):
            with self.db.read() as con:
                photo = con.execute("SELECT path FROM photos WHERE id = ?", (photo_id,)).fetchone()
            if not photo:
                raise Refused("That photo was not found.")
            try:
                return work(self.config.library / photo["path"])
            except FileNotFoundError:  # it was renamed just now
                continue
            except OSError as error:
                raise Refused("The photo's file could not be read.") from error
        raise Refused("The photo's file was not found.")

    @staticmethod
    def _choose(con, found: list[Face], there: list, drawn: bool = False) -> dict[int, int]:
        """The group that each new face of a photo belongs to, for those that look like one. `there` are its other faces."""
        rows = con.execute("SELECT group_id, look FROM faces WHERE NOT fixed").fetchall()
        groups, looks = _averages(rows, lambda row: row["group_id"])
        # Nobody is in one photo twice, and a face that someone drew is not one to hide.
        choice, people = {}, {old["person_id"] for old in there if old["person_id"]}
        taken = {old["group_id"] for old in there} | {row["group_id"] for row in con.execute(
            "SELECT group_id, max(person_id) AS person, min(hidden) AS hidden FROM faces GROUP BY group_id")
            if row["person"] in people or drawn and row["hidden"]}
        if groups:
            alike = np.stack([face.look for face in found]) @ looks.T
            # The most alike pairs go first, and a group takes one face of the photo.
            for i, j in sorted(np.argwhere(alike >= SAME).tolist(), key=lambda pair: -alike[pair[0], pair[1]]):
                if i not in choice and groups[j] not in choice.values() and groups[j] not in taken:
                    choice[i] = groups[j]
        return choice

    def _add(self, con, photo_id: int, found: list[Face]) -> list[tuple[int, str]]:
        """Store the faces of one photo, and say which of them belong to someone with a name."""
        there = con.execute("SELECT x, y, w, h, group_id, person_id FROM faces WHERE photo_id = ?", (photo_id,)).fetchall()
        found = [face for face in found if not any(_same_place((face.x, face.y, face.w, face.h), tuple(old)[:4]) for old in there)]
        if not found:
            return []
        choice = self._choose(con, found, there)
        joined = []
        for i, face in enumerate(found):
            group = choice.get(i) or new_group(con)
            state = con.execute("SELECT min(hidden) AS hidden, max(person_id) AS person FROM faces WHERE group_id = ?",
                                (group,)).fetchone()
            face_id = self.library.new_id(con, "face")
            con.execute(
                "INSERT INTO faces (id, photo_id, group_id, x, y, w, h, score, look, turn, hidden) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (face_id, photo_id, group, face.x, face.y, face.w, face.h, face.score, face.look.astype(np.float32).tobytes(),
                 face.turn, state["hidden"] or 0))
            if state["person"]:
                joined.append((face_id, con.execute("SELECT name FROM people WHERE id = ?", (state["person"],)).fetchone()["name"]))
        return joined

    def _join_groups(self) -> bool:
        """Join groups that turned out to be alike now that they have more faces. True if any were joined."""
        joined = []
        with self.db.write() as con:
            rows = con.execute("SELECT id, photo_id, group_id, person_id, hidden, look FROM faces"
                               " WHERE NOT fixed").fetchall()
            groups, looks = _averages(rows, lambda row: row["group_id"])
            photos, people, shown = {}, {}, {}
            for row in rows:
                photos.setdefault(row["group_id"], set()).add(row["photo_id"])
                shown[row["group_id"]] = shown.get(row["group_id"], False) or not row["hidden"]
                if row["person_id"]:
                    people[row["group_id"]] = row["person_id"]
            pairs = []
            for start in range(0, len(groups), 1000):
                alike = looks[start:start + 1000] @ looks.T
                pairs += [(float(alike[i, j]), start + i, j) for i, j in np.argwhere(alike >= SAME).tolist() if start + i < j]
            used, wrong = set(), not_these(con)
            names = {row["id"]: row["name"] for row in con.execute("SELECT id, name FROM people")}
            for _, i, j in sorted(pairs, reverse=True):
                a, b = groups[i], groups[j]
                if a in used or b in used or photos[a] & photos[b] or shown[a] != shown[b] or a in people and b in people:
                    continue
                if names.get(people.get(a), "").lower() in wrong.get(b, ()) or names.get(people.get(b), "").lower() in wrong.get(a, ()):
                    continue
                used |= {a, b}  # its average look has changed, so it waits for the next round
                a, b = (b, a) if b in people else (a, b)
                if a in people:
                    name = names[people[a]]
                    joined += [(row["id"], name) for row in rows if row["group_id"] == b and not row["hidden"]]
                con.execute("UPDATE faces SET group_id = ? WHERE group_id = ?", (a, b))
        for face_id, name in joined:
            self._tag(face_id, name)
        return bool(used)

    @history.by_app("faces")
    def _tag(self, face_id: int, name: str) -> None:
        """Name a recognized face and tag the person in its photo."""
        try:
            with self.library.change() as con:
                face = con.execute("SELECT * FROM faces WHERE id = ?", (face_id,)).fetchone()
                if not face:  # its photo was deleted
                    return
                still = con.execute("SELECT 1 FROM faces JOIN people ON people.id = person_id WHERE group_id = ? AND name = ?",
                                    (face["group_id"], name)).fetchone()
                wrong = con.execute("SELECT 1 FROM face_rejects WHERE face_id = ?", (face_id,)).fetchone()  # a person decides now
                there = con.execute("SELECT 1 FROM faces JOIN people ON people.id = person_id WHERE photo_id = ? AND name = ?",
                                    (face["photo_id"], name)).fetchone()  # nobody is in one photo twice
                # Only a face without a name gets one here. A name that is there may be one that somebody confirmed.
                if still and not wrong and not there and not face["person_id"] and not face["hidden"]:
                    self.library.name_face(con, face, name)
        except Refused as error:
            log.warning("Could not tag %s: %s", name, error)


def new_group(con) -> int:
    return con.execute("SELECT coalesce(max(group_id), 0) + 1 FROM faces").fetchone()[0]
