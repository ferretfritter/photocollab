"""Slow work on photos, such as finding faces, done one job after another so that they do not compete for the processor."""
import logging
import threading
import time
from collections import deque
from contextlib import contextmanager
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Callable, Iterable, Iterator

from .problems import technical
from .processor import THREADS

log = logging.getLogger("photocollab")


WORKERS = min(16, THREADS)  # how many photos to copy or make pictures of together, which is work for the processor
PATIENCE = 60  # seconds that the jobs wait at most for something a person asked for


class _Turn:
    """Lets work that a person is waiting for go first. The jobs finish the photos they are at, and then wait."""

    def __init__(self):
        self.lock, self.asked, self.free = threading.Lock(), 0, threading.Event()
        self.free.set()

    @contextmanager
    def first(self):
        with self.lock:
            self.asked += 1
            self.free.clear()
        try:
            yield
        finally:
            with self.lock:
                self.asked -= 1
                if not self.asked:
                    self.free.set()

    def wait(self) -> None:
        self.free.wait(PATIENCE)


turn = _Turn()


class Pace:
    """How long a photo takes, measured on the last ones that were done, to say how long the rest will take."""

    ENOUGH, LAST = 5, 200  # photos needed to say anything, and how many are remembered

    def __init__(self):
        self.lock, self.took, self.since = threading.Lock(), deque(maxlen=self.LAST), None

    def begin(self) -> None:
        """Work starts now, unless it already had."""
        with self.lock:
            if self.since is None:
                self.since = time.monotonic()

    def tick(self) -> None:
        """One more photo is done."""
        with self.lock:
            now = time.monotonic()
            if self.since is not None:
                self.took.append(now - self.since)
            self.since = now

    def end(self) -> None:
        """Nothing is being done now, so the time until the next photo says nothing."""
        with self.lock:
            self.since = None

    def left(self, photos: int) -> float | None:
        """The seconds that this many photos will take, or None if that is not known yet."""
        if photos <= 0:
            return 0
        with self.lock:
            if len(self.took) < self.ENOUGH:
                return None
            each = sum(self.took) / len(self.took)
            waited = time.monotonic() - self.since if self.since is not None else 0
            if waited > each:  # this one takes longer, and so may the others
                each = (sum(self.took) + waited) / (len(self.took) + 1)
            return each * photos


def add(*seconds: float | None) -> float | None:
    """These times after each other, or None if one of them is not known."""
    return None if None in seconds else sum(seconds)


class Job:
    """Looks at each photo once. A job keeps its own record of the photos it has done.

    `status` is sent to the owner's browser. Its `processor` is what the models run on, for jobs that have any. `problem` is what it says when the job
    cannot go on, with the error itself as `details`.
    """

    problem = "Work on the photos stopped early and will be tried again."

    def __init__(self):
        self.status = {"running": False, "done": 0, "total": 0, "file": None, "error": None, "details": None, "failed_at": None, "processor": None}
        self.pace = Pace()
        self.hurry = threading.Event()  # set when there is work that should not wait for the next round

    def open(self) -> None:
        """Load what the job needs, such as a model. Called before every `look`, so do it only once."""

    def left(self, con) -> int:
        """How many photos are waiting."""
        raise NotImplementedError

    def look(self, stopping: threading.Event) -> None:
        """Do all photos that are waiting, returning early when `stopping` is set."""
        raise NotImplementedError


def workers(processor: dict) -> int:
    """How many photos to work on at once. A GPU is fast, so it needs several to be prepared for it."""
    return min(8, THREADS) if processor["gpu"] else min(2, THREADS)


def ahead(work: Callable, items: Iterable, workers: int) -> Iterator[tuple[object, Future]]:
    """Do the work on the next few items at the same time, and give each item with its result in the original order."""
    items, waiting = iter(items), deque()

    def in_turn(item):
        turn.wait()
        return work(item)

    with ThreadPoolExecutor(workers) as pool:
        try:
            while True:
                while len(waiting) < 2 * workers and (item := next(items, None)) is not None:
                    waiting.append((item, pool.submit(in_turn, item)))
                if not waiting:
                    return
                yield waiting.popleft()
        finally:
            for _, future in waiting:
                future.cancel()


def times_left(jobs: list[Job], left: dict[Job, int], coming: int = 0, until: float | None = 0) -> dict[Job, float | None]:
    """In how many seconds each of these jobs, which take turns, will be done with all of its photos, or None if that is
    not known yet. `left` has the photos that wait for each job, for the jobs that count them. `coming` more photos are
    still being copied, which takes `until`. Every job has to look at those too, and cannot be done before."""
    now = next((number for number, job in enumerate(jobs) if job.status["running"]), 0)
    result, before = {}, 0
    for job in jobs[now:] + jobs[:now]:
        if job not in left or job.status["error"]:  # it is quick, or stopped and does not keep the others waiting
            continue
        photos = left[job] + coming
        before = add(before, job.pace.left(photos))
        result[job] = 0 if not photos else None if before is None or until is None else max(before, until)
    return result


def run(jobs: list[Job], stopping: threading.Event) -> None:
    for job in jobs:  # all of them first, so that the owner can see at once what each one runs on
        try:
            job.open()
        except Exception:
            log.exception("%s did not start", type(job).__name__)  # it is tried again below, which also tells the owner
    while not stopping.is_set():
        wait = 10
        for job in jobs:
            job.hurry.clear()
            try:
                job.open()
                job.look(stopping)
                job.status.update(error=None, details=None, failed_at=None)
            except Exception as error:
                log.exception("%s stopped", type(job).__name__)
                job.status.update(error=job.problem, details=technical(error, trace=True), failed_at=time.time())
                wait = 300
            finally:
                job.pace.end()
                job.status.update(running=False, file=None)
        until = time.monotonic() + wait
        while time.monotonic() < until and not stopping.wait(.5) and not any(job.hurry.is_set() for job in jobs):
            pass
