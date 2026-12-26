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

from . import models
from .background import Job, ahead, workers
from .config import Config
from .db import Database
from .library import Library, Refused
from .processor import Model

log = logging.getLogger("photocollab")

SAME = 0.5  # how alike a face and a group must be to count as one person; strangers rarely pass 0.35
MAYBE = 0.38  # alike enough to ask "is this Mary?"
ENOUGH = 2  # after this many names that were wrong, no more names are suggested for a face
SURE = 0.75  # how certain the finder must be that something is a face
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

    def __init__(self, folder: Path):
        cv2.setNumThreads(1)
        self.finder = Model(Path(__file__).parent / "yunet.onnx", (1, 3, SMALL, SMALL))  # models.FINDER for pictures of any size, see tools/build_yunet.py
        self.comparer = Model(folder / models.COMPARER, (1, 3, 112, 112))
        self.straightener = cv2.FaceRecognizerSF.create(str(folder / models.COMPARER), "")

    @property
    def processor(self) -> dict:
        return self.comparer.processor if self.finder.gpu else self.finder.processor

    def _find(self, image: np.ndarray) -> np.ndarray:
        """Rows of left, top, width, height, five points on the face, and certainty."""
        height, width = image.shape[:2]
        pixels = np.zeros((1, 3, -(-height // 32) * 32, -(-width // 32) * 32), np.float32)
        pixels[0, :, :height, :width] = image.transpose(2, 0, 1)
        out = self.finder.run(OUTPUTS, {"input": pixels})
        rows = []
        for step, cls, obj, box, points in zip(STEPS, *(out[i:i + 3] for i in range(0, 12, 3))):
            sure = np.sqrt(np.clip(cls[0, :, 0], 0, 1) * np.clip(obj[0, :, 0], 0, 1))
            at = np.flatnonzero(sure >= SURE)
            corner = np.stack([at % (pixels.shape[3] // step), at // (pixels.shape[3] // step)], 1).astype(np.float32)
            middle, size = (corner + box[0, at, :2]) * step, np.exp(box[0, at, 2:]) * step
            rows.append(np.hstack([middle - size / 2, size, (points[0, at] + np.tile(corner, 5)) * step, sure[at, None]]))
        rows = np.concatenate(rows).astype(np.float32)
        keep = cv2.dnn.NMSBoxes(rows[:, :4].tolist(), rows[:, 14].tolist(), SURE, 0.3)
        return rows[np.asarray(keep, int).ravel()]

    def _compare(self, face: np.ndarray) -> np.ndarray:
        look = self.comparer.run(["fc1"], {"data": face[:, :, ::-1].transpose(2, 0, 1)[None].astype(np.float32)})[0][0]
        return look / np.linalg.norm(look)

    @staticmethod
    def _shrink(image: Image.Image, longest: int) -> np.ndarray:
        image = image.copy()
        image.thumbnail((longest, longest), Image.Resampling.LANCZOS)
        return np.ascontiguousarray(np.asarray(image)[:, :, ::-1])

    def _turn(self, image: np.ndarray) -> tuple[int, float]:
        """How many quarter turns make the faces upright. Scans are often sideways, and the
        finder also accepts upside-down faces, but it is always surest of upright ones."""
        sure = [float(self._find(np.ascontiguousarray(np.rot90(image, turn)))[:, 14].sum()) for turn in range(4)]
        best = int(np.argmax(sure))
        return best, sure[best]

    def find(self, path: Path) -> list[Face]:
        with Image.open(path) as opened:
            opened.draft("RGB", (FULL, FULL))
            photo = ImageOps.exif_transpose(opened.convert("RGB"))
        photo.thumbnail((FULL, FULL))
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
            look = self._compare(self._straighten(photo, row))
            box = [row[0] / width, row[1] / height, row[2] / width, row[3] / height]
            x, y, w, h = self._turn_back([float(v) for v in box], turn)
            left, top = max(0.0, x), max(0.0, y)
            faces.append(Face(left, top, min(1.0, x + w) - left, min(1.0, y + h) - top,
                              float(row[14]) * min(size, 200), look, turn))
        return faces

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


def _looks(rows) -> np.ndarray:
    return np.frombuffer(b"".join(row["look"] for row in rows), np.float32).reshape(len(rows), -1)


def _averages(rows, key) -> tuple[list, np.ndarray]:
    """The average look of the faces that share a key."""
    if not rows:
        return [], np.empty((0, 0), np.float32)
    keys = {}
    index = np.array([keys.setdefault(key(row), len(keys)) for row in rows])
    looks = _looks(rows)
    total = np.zeros((len(keys), looks.shape[1]), np.float32)
    np.add.at(total, index, looks)
    return list(keys), total / np.maximum(np.linalg.norm(total, axis=1, keepdims=True), 1e-6)


def not_these(con) -> dict[int, set[str]]:
    """Names, in lower case, that unnamed groups were said not to have: for the whole group, or for each of its faces."""
    result = {}
    for row in con.execute(
            "SELECT group_id, lower(r.name) AS name FROM face_rejects r JOIN faces f ON f.id = face_id WHERE person_id IS NULL"
            " GROUP BY group_id, lower(r.name) HAVING max(everyone) OR count(*) = (SELECT count(*) FROM faces o"
            " WHERE o.group_id = f.group_id AND o.person_id IS NULL AND NOT o.hidden)"):
        result.setdefault(row["group_id"], set()).add(row["name"])
    return result


def guesses(con, groups: list[int]) -> dict[int, list[str]]:
    """Names of people that unnamed groups look like, likeliest first."""
    if not groups:
        return {}
    named, known = _averages(con.execute(
        "SELECT name, group_id, look FROM faces JOIN people ON people.id = person_id").fetchall(),
        lambda row: (row["name"], row["group_id"]))
    marks = ",".join("?" * len(groups))
    unnamed, looks = _averages(con.execute(  # older versions did not keep which name was taken off a fixed face
        "SELECT group_id, look FROM faces WHERE person_id IS NULL"
        f" AND (NOT fixed OR id IN (SELECT face_id FROM face_rejects)) AND group_id IN ({marks})", groups).fetchall(),
        lambda row: row["group_id"])
    if not named or not unnamed:
        return {}
    result, wrong = {}, not_these(con)
    for group, alike in zip(unnamed, looks @ known.T):
        order = [i for i in np.argsort(-alike) if alike[i] >= MAYBE] if len(wrong.get(group, ())) < ENOUGH else []
        result[group] = [name for name in dict.fromkeys(named[i][0] for i in order)
                         if name.lower() not in wrong.get(group, ())]
    return result


class FaceFinder(Job):
    """Finds the faces in every photo of the library."""

    problem = "Looking for faces stopped and will be tried again. The container log has the details."

    def __init__(self, config: Config, db: Database, library: Library):
        super().__init__()
        self.config, self.db, self.library = config, db, library
        self.engine, self.caught_up = None, False

    def open(self) -> None:
        self.engine = self.engine or Engine(self.config.models)
        self.status["processor"] = self.engine.processor

    WAITING = "FROM photos WHERE id NOT IN (SELECT photo_id FROM face_scans) AND id NOT IN (SELECT photo_id FROM deleted)"

    def left(self, con) -> int:
        return con.execute(f"SELECT count(*) {self.WAITING}").fetchone()[0]

    def look(self, stopping: threading.Event | None = None) -> None:
        """Look at every photo that was not looked at yet."""
        self.status.update(done=0)
        if not self.caught_up:
            self._catch_up()
            self.caught_up = True
        while not (stopping and stopping.is_set()):
            with self.db.read() as con:
                left = self.left(con)
                photos = con.execute(f"SELECT id, path {self.WAITING} ORDER BY id LIMIT 200").fetchall()
            if not photos:
                break
            self.status.update(running=True, total=self.status["done"] + left, file=photos[0]["path"])
            for photo, finding in ahead(self._find, photos, workers(self.engine.processor)):
                if stopping and stopping.is_set():
                    return
                self.status["file"] = photo["path"]
                self._look_at(photo["id"], photo["path"], finding)
                self.status["done"] += 1
                self.status["processor"] = self.engine.processor
            while self._join_groups():
                pass

    def _catch_up(self) -> None:
        """Join groups and tag recognized people, in case PhotoCollab was stopped between finding faces and doing that."""
        while self._join_groups():
            pass
        with self.db.read() as con:
            rows = con.execute(
                "SELECT faces.id, name FROM faces JOIN (SELECT group_id, max(person_id) AS person FROM faces GROUP BY group_id) known"
                " ON known.group_id = faces.group_id JOIN people ON people.id = person"
                " WHERE person_id IS NULL AND NOT hidden AND NOT fixed").fetchall()
        for row in rows:
            self._tag(row["id"], row["name"])

    def _find(self, photo) -> list[Face]:
        return self.engine.find(self.config.library / photo["path"])

    def _look_at(self, photo_id: int, path: str, finding: Future) -> None:
        found, problem = [], None
        for attempt in range(3):
            try:
                found, problem = self.engine.find(self.config.library / path) if attempt else finding.result(), None
                break
            except FileNotFoundError as error:  # it was renamed while we were looking
                problem = str(error)
                with self.db.read() as con:
                    photo = con.execute("SELECT path FROM photos WHERE id = ?", (photo_id,)).fetchone()
                if not photo:  # it was deleted
                    return
                path = photo["path"]
            except Exception as error:
                problem = str(error)[:500] or type(error).__name__
                break
        if problem:
            log.warning("Could not look for faces in %s: %s", path, problem)
        with self.db.write() as con:
            if not con.execute("SELECT 1 FROM photos WHERE id = ?", (photo_id,)).fetchone():
                return
            con.execute("INSERT OR REPLACE INTO face_scans VALUES (?, ?)", (photo_id, problem))
            joined = self._add(con, photo_id, found)
        for face_id, name in joined:
            self._tag(face_id, name)

    def _add(self, con, photo_id: int, found: list[Face]) -> list[tuple[int, str]]:
        """Store the faces of one photo, and say which of them belong to someone with a name."""
        if not found:
            return []
        rows = con.execute("SELECT group_id, look FROM faces WHERE NOT fixed").fetchall()
        groups, looks = _averages(rows, lambda row: row["group_id"])
        choice = {}
        if groups:
            alike = np.stack([face.look for face in found]) @ looks.T
            # The most alike pairs go first. Nobody is in one photo twice, so a group takes one face of it.
            for i, j in sorted(np.argwhere(alike >= SAME).tolist(), key=lambda pair: -alike[pair[0], pair[1]]):
                if i not in choice and groups[j] not in choice.values():
                    choice[i] = groups[j]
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

    def _tag(self, face_id: int, name: str) -> None:
        """Name a recognized face and tag the person in its photo."""
        try:
            with self.library.change() as con:
                face = con.execute("SELECT * FROM faces WHERE id = ?", (face_id,)).fetchone()
                if not face:  # its photo was deleted
                    return
                still = con.execute("SELECT 1 FROM faces JOIN people ON people.id = person_id WHERE group_id = ? AND name = ?",
                                    (face["group_id"], name)).fetchone()
                wrong = con.execute("SELECT 1 FROM face_rejects WHERE face_id = ? AND name = ?", (face_id, name)).fetchone()
                if still and not wrong and not face["person_id"] and not face["hidden"]:
                    self.library.name_face(con, face, name)
        except Refused as error:
            log.warning("Could not tag %s: %s", name, error)


def new_group(con) -> int:
    return con.execute("SELECT coalesce(max(group_id), 0) + 1 FROM faces").fetchone()[0]
