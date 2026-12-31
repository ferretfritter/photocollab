"""What the files of PhotoCollab are and how much room they take, for the owner's page.

Measuring looks at every file, so it is done in the background: once after the start, and then only while the owner has
the page open that shows it. That page shows what was measured last.
"""
import os
import shutil
import stat
import threading
import time
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

from .background import Job
from .config import Config

AGAIN = 60  # seconds after which the sizes are measured again if somebody looks at them
SAME = {"JPEG": "JPG", "TIF": "TIFF", "HEIF": "HEIC"}  # endings that mean the same type
KINDS = ("photos", "thumb", "medium", "large", "full", "play", "faces", "database", "backups", "import", "other")


def _files(folder: Path, but: tuple[Path, ...] = ()) -> Iterator[tuple[Path, int]]:
    """Every file in a folder with its size. Files can come and go meanwhile."""
    for here, folders, names in os.walk(folder):
        folders[:] = [name for name in folders if Path(here, name) not in but]
        for name in names:
            try:
                info = os.lstat(os.path.join(here, name))
            except FileNotFoundError:
                continue
            if stat.S_ISREG(info.st_mode):
                yield Path(here, name), info.st_size


def _picture(path: Path) -> str:
    """Which kind of web copy a file in the cache is, such as `12-large.webp`."""
    size = path.stem.partition("-")[2]
    return "faces" if size.startswith("face") else size if size in KINDS else "other"


class Storage(Job):
    problem = "Measuring the storage stopped and will be tried again."

    def __init__(self, config: Config):
        super().__init__()
        self.config = config
        self.found: dict | None = None
        self.wanted = threading.Event()

    def shown(self, watching: bool) -> dict:
        """What was measured last. While someone is `watching`, it is measured again now and then."""
        if watching and self.found and not self.status["running"] and time.time() - self.found["at"] >= AGAIN:
            self.wanted.set()
            self.hurry.set()
        return {"found": self.found, "error": self.status["error"]}

    def look(self, stopping: threading.Event | None = None) -> None:
        if self.found and not self.wanted.is_set():
            return
        self.wanted.clear()
        self.status.update(running=True)
        config, files, sizes, types = self.config, Counter(), Counter(), Counter()
        inside = tuple(path for path in (config.library, config.cache, config.backups, config.import_folder) if path.is_relative_to(config.data))

        def measure(folder: Path, kind_of, but: tuple[Path, ...] = ()) -> None:
            for path, size in _files(folder, but):
                if stopping and stopping.is_set():
                    return
                kind = kind_of(path)
                files[kind] += 1
                sizes[kind] += size
                if kind == "photos":
                    ending = path.suffix[1:].upper()
                    types[SAME.get(ending, ending)] += 1

        measure(config.library, lambda path: "other" if path.name.startswith(".") else "photos")
        measure(config.cache, _picture)
        measure(config.backups, lambda path: "backups")
        if config.import_folder in inside:  # one elsewhere is not PhotoCollab's own storage
            measure(config.import_folder, lambda path: "import")
        measure(config.data, lambda path: "database" if path.name.startswith(config.database.name) else "other", inside)
        if stopping and stopping.is_set():
            return
        self.status.update(running=False)
        self.found = {"at": time.time(), "types": [{"type": name, "files": count} for name, count in types.most_common()],
                      "kinds": [{"kind": kind, "files": files[kind], "bytes": sizes[kind]} for kind in KINDS if files[kind]],
                      "files": files.total(), "bytes": sizes.total(), "free": shutil.disk_usage(config.data).free}
