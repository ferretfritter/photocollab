"""Work on many photos that the owner asked for, such as setting their place.

A task is kept in the database with a line for each photo, so it goes on when the page is closed and after a restart.
A photo is changed and its line is ticked off in one go, so none is skipped or done twice.
"""
import json
import logging
import threading
import time
from typing import Callable, NamedTuple

from . import history
from .background import Job
from .db import Database
from .library import Library, Refused
from .problems import explain, technical

log = logging.getLogger("photocollab")

WAITING, CHANGED, UNTOUCHED, FAILED = range(4)  # the state of each photo in a task
CLOSED, UNDONE = 1, 2  # why a finished task is not shown any more
KEPT = 30 * 86400  # seconds that finished tasks are remembered
SHOWN, SHOWN_FOR = 3, 86400  # how many finished tasks without problems the owner sees, and for how many seconds
UNDOABLE, STOPPABLE = ("change", "name"), ("change", "name", "erase")


class Item(NamedTuple):
    """One photo of a task. `ref` is the face or the change it is about, and `value` a name, if the task has those."""
    photo_id: int
    ref: int | None = None
    value: str | None = None


def _photos(count: int) -> str:
    return f"{count:,} photo{'s' * (count != 1)}"


def _words(kind: str, what: dict) -> tuple[str, str, str]:
    """What a task is doing and what it did, where {} is the number of photos, and what it says if nothing had to be done."""
    nothing = "Nothing had to be changed."
    if kind == "erase":
        return "Deleting {} for good", "Deleted {} for good.", nothing
    if kind == "undo":
        return "Undoing the change of {}", "Undone in {}.", nothing
    if kind == "name":
        who = " and ".join(what["names"])
        return f"Naming {who} in {{}}", f"Named {who} in {{}}.", nothing
    if kind == "rename":
        old, new = (what[key].replace("{", "{{").replace("}", "}}") for key in ("old", "name"))
        if what.get("joined"):
            return f"Moving {{}} of {old} to {new}", f"Moved {{}} of {old} to {new}.", nothing
        return f"Renaming {old} to {new} in {{}}", f"Renamed {old} to {new} in {{}}.", nothing
    if "add" in what:
        return f"Tagging {what['add']} in {{}}", f"Tagged {what['add']} in {{}}.", nothing
    if "place_name" in what or what.get("place"):
        return "Saving the place of {}", "Saved the place of {}.", nothing
    if "location" in what:
        if what["location"] is None:
            return "Removing the place from {}", "Removed the place from {}.", "None of these photos has a place."
        return "Setting the place of {}", "Set the place of {}.", nothing
    return "Setting the date of {}", "Dated {}.", nothing


class Tasks(Job):
    """Does the tasks, one photo at a time.

    `steps` has for each kind of task what to do with one photo, inside `Library.change()`. It returns whether it did
    anything, and the change to undo it if there is one. `last` has what is left to do after the photos, if anything. It
    returns more photos if some turned up meanwhile.
    """

    problem = "Your changes stopped early and will be tried again."

    def __init__(self, db: Database, library: Library, steps: dict[str, Callable], last: dict[str, Callable]):
        super().__init__()
        self.db, self.library, self.steps, self.last = db, library, steps, last

    # ---- giving tasks ----------------------------------------------------

    def add(self, con, kind: str, what: dict, items: list[Item], first: tuple[Item, int | None] | None = None) -> int:
        """Keep a new task, in the same database change as anything that belongs to it. `first` is a photo that was
        already done, with its change. Call `hurry.set()` after the database has it."""
        task_id = con.execute("INSERT INTO tasks (kind, what, created_at, action_id) VALUES (?, ?, ?, (SELECT action_id FROM acting))",
                              (kind, json.dumps(what, ensure_ascii=False), time.time())).lastrowid
        if first:
            self._add_items(con, task_id, [first[0]])
            con.execute("UPDATE task_items SET state = ?, change_id = ? WHERE task_id = ?", (CHANGED, first[1], task_id))
        self._add_items(con, task_id, items)
        return task_id

    @staticmethod
    def _add_items(con, task_id: int, items: list[Item]) -> None:
        start = con.execute("SELECT coalesce(max(position), 0) + 1 FROM task_items WHERE task_id = ?", (task_id,)).fetchone()[0]
        con.executemany("INSERT INTO task_items (task_id, position, photo_id, ref, value) VALUES (?, ?, ?, ?, ?)",
                        [(task_id, start + i, *item) for i, item in enumerate(items)])

    @staticmethod
    def _finished(con, task_id: int):
        task = con.execute("SELECT * FROM tasks WHERE id = ? AND finished_at IS NOT NULL", (task_id,)).fetchone()
        if not task:
            raise Refused("That is still being done, or was too long ago.")
        return task

    def undo(self, con, task_id: int) -> int:
        """Take back what a finished task did, as a new task."""
        task = self._finished(con, task_id)
        rows = con.execute("SELECT photo_id, change_id FROM task_items WHERE task_id = ? AND change_id IS NOT NULL"
                           " ORDER BY change_id DESC", (task_id,)).fetchall()
        if task["kind"] not in UNDOABLE or task["closed"] == UNDONE or not rows:
            raise Refused("That was already undone, or cannot be.")
        con.execute("UPDATE tasks SET closed = ? WHERE id = ?", (UNDONE, task_id))
        return self.add(con, "undo", {}, [Item(row["photo_id"], row["change_id"]) for row in rows])

    def stop(self, con, task_id: int) -> None:
        """Leave the photos that are still waiting as they are. What was done stays, and can be undone."""
        task = con.execute("SELECT kind FROM tasks WHERE id = ? AND finished_at IS NULL", (task_id,)).fetchone()
        if task and task["kind"] in STOPPABLE:
            con.execute("DELETE FROM task_items WHERE task_id = ? AND state = ?", (task_id, WAITING))
            con.execute("UPDATE tasks SET stopped = 1, finished_at = ? WHERE id = ?", (time.time(), task_id))

    def retry(self, con, task_id: int) -> None:
        """Try the photos again that something went wrong with."""
        if self._finished(con, task_id)["closed"]:
            raise Refused("That was closed or undone.")
        con.execute("UPDATE task_items SET state = ?, problem = NULL, details = NULL, failed_at = NULL WHERE task_id = ? AND state = ?", (WAITING, task_id, FAILED))
        con.execute("UPDATE tasks SET finished_at = NULL WHERE id = ?", (task_id,))

    @staticmethod
    def close(con, task_id: int) -> None:
        """Do not show a finished task any more."""
        con.execute("UPDATE tasks SET closed = ? WHERE id = ? AND finished_at IS NOT NULL AND NOT closed", (CLOSED, task_id))

    # ---- doing them ------------------------------------------------------

    def left(self, con) -> int:
        return con.execute("SELECT count(*) FROM tasks WHERE finished_at IS NULL").fetchone()[0]

    def look(self, stopping: threading.Event | None = None) -> None:
        stopping = stopping or threading.Event()
        with self.db.write() as con:
            con.execute("DELETE FROM tasks WHERE finished_at < ?", (time.time() - KEPT,))
        while not stopping.wait(.005) and self._next():  # the moment lets others who want to change something go first
            pass

    def _next(self) -> bool:
        """Do the next photo. Names go before other tasks, because people wait for them."""
        with self.db.read() as con:
            task = con.execute("SELECT * FROM tasks WHERE finished_at IS NULL ORDER BY kind NOT IN ('name', 'rename'), id").fetchone()
            row = task and self._waiting(con, task["id"])
        if not task:
            return False
        what = json.loads(task["what"])
        if not row:
            self._finish(task, what)
            return True
        where = (task["id"], row["position"])
        try:
            with history.rest_of(task["action_id"]), self.library.change() as con:
                if self._waiting(con, *where):  # it was not stopped just now
                    done, change = self.steps[task["kind"]](con, what, Item(row["photo_id"], row["ref"], row["value"]))
                    con.execute("UPDATE task_items SET state = ?, change_id = ? WHERE task_id = ? AND position = ?",
                                (CHANGED if done else UNTOUCHED, change, *where))
        except Exception as error:  # the other photos can still be done, and the owner is told about this one
            log.warning("Could not do a photo of a task (%s): %s", task["kind"], error, exc_info=not isinstance(error, Refused))
            with self.db.write() as con:
                con.execute("UPDATE task_items SET state = ?, problem = ?, details = ?, failed_at = ? WHERE task_id = ? AND position = ?",
                            (FAILED, explain(error), technical(error), time.time(), *where))
        return True

    @staticmethod
    def _waiting(con, task_id: int, position: int | None = None):
        return con.execute("SELECT * FROM task_items WHERE task_id = ? AND state = ? AND position = coalesce(?, position)"
                           " ORDER BY position LIMIT 1", (task_id, WAITING, position)).fetchone()

    def _finish(self, task, what: dict) -> None:
        with history.rest_of(task["action_id"]), self.db.write() as con:
            more = self.last[task["kind"]](con, what, task["id"]) if task["kind"] in self.last else []
            if more:
                self._add_items(con, task["id"], more)
            else:
                con.execute("UPDATE tasks SET finished_at = ? WHERE id = ? AND finished_at IS NULL", (time.time(), task["id"]))

    # ---- showing them ----------------------------------------------------

    @staticmethod
    def failed(con, task_id: int, limit: int = -1) -> list[dict]:
        """The photos of a task that something went wrong with."""
        return [{"kind": "task", "ref": f"{task_id}:{row['position']}", "file": row["name"] or "A photo that is gone", "why": row["problem"]}
                for row in con.execute("SELECT position, name, problem FROM task_items LEFT JOIN photos ON photos.id = photo_id"
                                       " WHERE task_id = ? AND state = ? ORDER BY position LIMIT ?", (task_id, FAILED, limit))]

    def shown(self, con) -> list[dict]:
        """The tasks that are being done or waiting, and the ones that ended a while ago, for the owner's page."""
        result, quiet = [], 0
        for task in con.execute("SELECT * FROM tasks WHERE NOT closed ORDER BY id DESC").fetchall():
            counts = dict(con.execute("SELECT state, count(*) FROM task_items WHERE task_id = ? GROUP BY state", (task["id"],)).fetchall())
            changed, failed, total = counts.get(CHANGED, 0), counts.get(FAILED, 0), sum(counts.values())
            finished = task["finished_at"] is not None
            if finished and not failed:
                quiet += 1
                if quiet > SHOWN or task["finished_at"] < time.time() - SHOWN_FOR:
                    continue
            doing, did, nothing = _words(task["kind"], json.loads(task["what"]))
            said = did.format(_photos(changed)) if changed else "No photo was changed." if failed or task["stopped"] else nothing
            now = None if finished else self._waiting(con, task["id"])
            file = con.execute("SELECT name FROM photos WHERE id = ?", (now["photo_id"],)).fetchone() if now else None
            result.append({
                "id": task["id"], "doing": doing.format(_photos(total)), "said": ("Stopped. " if task["stopped"] else "") + said if finished else None,
                "done": total - counts.get(WAITING, 0), "total": total, "file": file and file["name"], "failed": failed,
                "problems": self.failed(con, task["id"], 20) if failed else [],
                "can_stop": not finished and task["kind"] in STOPPABLE,
                "can_undo": finished and changed > 0 and task["kind"] in UNDOABLE})
        return result[::-1]
