"""Slow work on photos, such as finding faces, done one job after another so that they do not compete for the processor."""
import logging
import threading

log = logging.getLogger("photocollab")


class Job:
    """Looks at each photo once. A job keeps its own record of the photos it has done.

    `status` is sent to the owner's browser. `problem` is what it says when the job cannot go on.
    """

    problem = "Work on the photos stopped early and will be tried again. The container log has the details."

    def __init__(self):
        self.status = {"running": False, "done": 0, "total": 0, "file": None, "error": None}

    def open(self) -> None:
        """Load what the job needs, such as a model. Called before every `look`, so do it only once."""

    def left(self, con) -> int:
        """How many photos are waiting."""
        raise NotImplementedError

    def look(self, stopping: threading.Event) -> None:
        """Do all photos that are waiting, returning early when `stopping` is set."""
        raise NotImplementedError


def run(jobs: list[Job], stopping: threading.Event) -> None:
    while not stopping.is_set():
        wait = 10
        for job in jobs:
            try:
                job.open()
                job.look(stopping)
                job.status["error"] = None
            except Exception:
                log.exception("%s stopped", type(job).__name__)
                job.status["error"], wait = job.problem, 300
            finally:
                job.status.update(running=False, file=None)
        stopping.wait(wait)
