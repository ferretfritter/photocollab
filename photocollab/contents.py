"""Finding photos by what they show, such as "pool" or "kids in the snow".

One model turns photos and words into vectors that point the same way when the
photo shows what the words say, so any words can be searched for.
"""
import logging
import re
import threading
from pathlib import Path

import numpy as np
from PIL import Image
from tokenizers import Tokenizer

from . import models, problems
from .background import Job, ahead, workers
from .config import Config
from .db import Database
from .library import Library
from .processor import Model

log = logging.getLogger("photocollab")

# Which photos are shown for a search. On 1,324 labelled photos and 71 searches, these limits found 72% of the photos that
# had the thing, and 76% of what they showed was right. Faded and black-and-white copies did as well.
ALIKE = 0.075  # how well a photo and words must agree
NEAR = 0.04  # how much worse than the best match a photo may be
SIDE, WORDS, END = 256, 64, 1  # what the model was trained with: picture size, text length and the token that ends a text


def _unit(vector: np.ndarray) -> np.ndarray:
    return (vector / np.linalg.norm(vector)).astype(np.float32)


class Engine:
    """The two halves of the model. The one for words is loaded at the first search."""

    def __init__(self, folder: Path):
        self.folder, self.lock = folder, threading.Lock()
        self.pictures = Model(folder / models.PICTURES, (1, 3, SIDE, SIDE))
        self.texts = self.tokenizer = None

    @property
    def processor(self) -> dict:
        return self.pictures.processor

    def picture(self, path: Path) -> np.ndarray:
        with Image.open(path) as image:
            pixels = np.asarray(image.convert("RGB").resize((SIDE, SIDE), Image.Resampling.BILINEAR), np.float32)
        pixels = (pixels / 127.5 - 1).transpose(2, 0, 1)[None]
        return _unit(self.pictures.run(["pooler_output"], {"pixel_values": pixels})[0][0])

    def text(self, words: str) -> np.ndarray:
        with self.lock:
            if not self.texts:
                self.tokenizer = Tokenizer.from_file(str(self.folder / models.TOKENIZER)).compile()
                self.texts = Model(self.folder / models.TEXTS)  # small, and made for the CPU
        looks = []
        for wording in (words.lower(), f"a photo of {words.lower()}"):  # the two together do a little better than either
            tokens = self.tokenizer.encode(wording, add_special_tokens=False).ids
            tokens = [token for token in tokens if token][:WORDS - 1] + [END]  # without the filling
            tokens += [0] * (WORDS - len(tokens))
            looks.append(_unit(self.texts.run(["pooler_output"], {"input_ids": np.array([tokens], np.int64)})[0][0]))
        return _unit(looks[0] + looks[1])


class ContentFinder(Job):
    """Keeps a vector of what every photo shows, and searches them."""

    problem = "Looking at what photos show stopped and will be tried again."

    def __init__(self, config: Config, db: Database, library: Library):
        super().__init__()
        self.config, self.db, self.library = config, db, library
        self.engine, self.lock = None, threading.Lock()
        self.known = (None, np.empty(0, np.int64), np.empty((0, 0), np.float32))
        self.recent: dict[str, np.ndarray] = {}

    def open(self) -> None:
        with self.lock:
            self.engine = self.engine or Engine(self.config.models)
        self.status["processor"] = self.engine.processor

    WAITING = "FROM photos WHERE id NOT IN (SELECT photo_id FROM contents WHERE model = ?) AND id NOT IN (SELECT photo_id FROM deleted)"

    def left(self, con) -> int:
        return con.execute(f"SELECT count(*) {self.WAITING}", (models.PICTURES,)).fetchone()[0]

    def look(self, stopping: threading.Event | None = None) -> None:
        """Look at every photo that was not looked at yet, or only by another model."""
        self.status.update(done=0)
        while not (stopping and stopping.is_set()):
            with self.db.read() as con:
                left = self.left(con)
                photos = con.execute(f"SELECT id, path {self.WAITING} ORDER BY id LIMIT 200", (models.PICTURES,)).fetchall()
            if not photos:
                break
            self.status.update(running=True, total=self.status["done"] + left, file=photos[0]["path"])
            self.pace.begin()
            for photo, looking in ahead(self._look_at, photos, workers(self.engine.processor)):
                if stopping and stopping.is_set():
                    return
                self.status["file"] = photo["path"]
                look = problem = failed = None
                try:
                    look = looking.result().tobytes()
                except Exception as error:
                    failed, problem = error, str(error)[:500] or type(error).__name__
                    log.warning("Could not look at what %s shows: %s", photo["path"], problem)
                with self.db.write() as con:
                    con.execute("INSERT OR REPLACE INTO contents SELECT id, ?, ?, ? FROM photos WHERE id = ?",
                                (models.PICTURES, look, problem, photo["id"]))
                    if failed and con.execute("SELECT 1 FROM photos WHERE id = ?", (photo["id"],)).fetchone():
                        problems.keep(con, "contents", photo["id"], failed, photo["id"])
                self.pace.tick()
                self.status["done"] += 1
                self.status["processor"] = self.engine.processor

    def _look_at(self, photo) -> np.ndarray:
        return self.engine.picture(self.library.picture(photo["id"], photo["path"], "thumb"))

    def looks(self) -> tuple[np.ndarray, np.ndarray]:
        """The photos that were looked at and their vectors, read again only when there are more."""
        with self.lock, self.db.read() as con:
            size = con.execute("SELECT count(*), max(photo_id) FROM contents WHERE model = ? AND look IS NOT NULL",
                               (models.PICTURES,)).fetchone()
            if self.known[0] != tuple(size):
                rows = con.execute("SELECT photo_id, look FROM contents WHERE model = ? AND look IS NOT NULL",
                                   (models.PICTURES,)).fetchall()
                looks = np.frombuffer(b"".join(row["look"] for row in rows), np.float32).reshape(len(rows), -1 if rows else 0)
                self.known = (tuple(size), np.array([row["photo_id"] for row in rows], np.int64), looks)
            return self.known[1:]

    def search(self, words: str, among: list[int]) -> dict[int, float]:
        """The photos out of `among` that show this, with how well each one fits."""
        words = re.sub(r"\s+", " ", words).strip().lower()
        photos, looks = self.looks()
        seen = np.isin(photos, among)
        if not seen.any() or not re.search(r"[^\W\d_]{2}", words) or re.search(r"\d", words):  # a date or filename
            return {}
        try:
            self.open()
            text = self.recent.get(words)
            if text is None:
                text = self.engine.text(words)
                if len(self.recent) > 200:
                    self.recent.clear()
                self.recent[words] = text
        except Exception:
            log.exception("Could not search by what photos show")
            return {}
        photos, alike = photos[seen], looks[seen] @ text
        return {int(photos[i]): float(alike[i]) for i in np.flatnonzero(alike >= max(ALIKE, alike.max() - NEAR))}
