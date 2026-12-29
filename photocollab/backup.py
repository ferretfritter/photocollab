"""A whole copy of the database each day, beside the one in use.

The database can change while someone copies the data folder, and then the copy of it may be of no use. A copy made here
does not change anymore. The photos are not in it: they are ordinary files in `library/`.
"""
import os
import threading
from datetime import date
from pathlib import Path

from .background import Job
from .config import Config
from .db import Database

KEEP = 7  # copies, the newest ones


def check_whole(config: Config) -> None:
    """Refuse to start with copies of photos but no database. A new database knows none of them, so the photos would be
    copied in again over the ones that people worked on."""
    if not config.database.exists() and any(path.is_file() for path in config.library.rglob("*")):
        raise SystemExit(f"There are photos in {config.library}, but {config.database} is missing, so PhotoCollab did not start."
                         f" Copy that file too, or put back the newest one from {config.backups}. See Backups in the README.")


class Backup(Job):
    problem = "Making the daily copy of the database stopped and will be tried again."

    def __init__(self, config: Config, db: Database):
        super().__init__()
        self.folder, self.db = config.backups, db

    def made(self) -> list[Path]:
        """The copies there are, the oldest first."""
        return sorted(self.folder.glob("photocollab-????-??-??.db"))

    def last(self) -> float | None:
        return max((path.stat().st_mtime for path in self.made()), default=None)

    def look(self, stopping: threading.Event | None = None) -> None:
        target = self.folder / f"photocollab-{date.today()}.db"
        if target.exists():
            return
        self.folder.mkdir(exist_ok=True)
        partial = target.with_suffix(".tmp")
        partial.unlink(missing_ok=True)  # PhotoCollab was stopped while making it
        with self.db.read() as con:
            con.execute("VACUUM INTO ?", (str(partial),))  # all of it as it is at one moment, also while others make changes
        with partial.open("rb") as file:
            os.fsync(file.fileno())
        os.replace(partial, target)
        for old in self.made()[:-KEEP]:
            old.unlink(missing_ok=True)
