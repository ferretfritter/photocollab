"""Finding photos that were taken at the same event, also when they were scanned in different boxes.

It compares what `ContentFinder` found out about each photo: photos of one event mostly show the same room or place,
with the same clothes and things. The people in both photos count too, and dates that cannot both be right rule an
event out. Nothing is changed in the photos. The owner looks at each group and decides.
"""
import json
import math
import re
import threading
from collections import Counter
from dataclasses import dataclass, field
from itertools import combinations

import numpy as np

from . import dates
from .background import Job
from .contents import ContentFinder
from .db import Database

# On 811 holiday photos of about 300 scenes, spread over made-up boxes and dates, 9 of 10 groups were of one scene, and 6 to 8
# of 10 scenes were found.
# How alike two photos must be to be one event. The library itself says where exactly, see `_limit`.
USUAL, LOWEST, HIGHEST = 0.75, 0.5, 0.9
STEP = 0.05  # the limit moves in steps this large, so that groups stay the same while photos are dated
RIGHT = 0.8  # how many of the pairs above the limit should be right, by estimate
ENOUGH = 20  # pairs needed for that estimate
SIMILAR = 0.3  # alike enough to be shown for one photo
SHOWN = 100  # how many photos are shown for one photo at most
APART = 366  # days between two dates that cannot be one event. Slides were often dated when they were developed
ABOUT = 2 * 365  # days that a date such as "about 1977" can be wrong, before and after
PEOPLE = 0.15  # how much more alike two photos count when both have someone who is in few others
MOST_PEOPLE = 0.2  # the most that people can add, as the same people are at many events
LOOSER = 0.05  # how much less alike the photos of a group may be on average
LARGEST = 60  # photos in a group
ALWAYS, NEVER = -10**7, 10**7  # the days that an undated photo can be from

_ORDER = re.compile(r"_([A-Za-z0-9]+)_d\d+-\d+(?!\d)")  # ScanCafe ends its names with the order and the disc


def box(original: str) -> str:
    """The box of scans that a photo came from: its ScanCafe order, or else its folder."""
    folder, _, name = original.rpartition("/")
    match = _ORDER.search(name)
    return f"Box {match[1]}" if match else f"Folder {folder.replace('/', ' / ')}" if folder else "Not in a folder"


@dataclass
class Snapshot:
    """What is known about every photo that was looked at, in the same order everywhere."""
    ids: np.ndarray
    looks: np.ndarray
    boxes: np.ndarray  # numbers, the same one for the same box
    first: np.ndarray  # the first and last day that each photo can be from
    last: np.ndarray
    people: list[frozenset]
    rare: dict  # how much each person says about an event: 1 if they are in one photo, 0 if they are in all of them
    limit: float = USUAL  # how alike two photos with a date must be
    undated: float = USUAL  # and two of which one has no date, so that nothing rules out a wrong pair
    at: dict[int, int] = field(default_factory=dict)

    def bonus(self, a: int, b: int) -> float:
        return min(MOST_PEOPLE, PEOPLE * sum(self.rare[who] for who in self.people[a] & self.people[b]))

    def needed(self, a, b) -> np.ndarray:
        return np.where((self.first[a] == ALWAYS) | (self.first[b] == ALWAYS), self.undated, self.limit)

    def far_apart(self, a, b) -> np.ndarray:
        """Whether the dates of the photos `a` and `b` rule out that they are of one event."""
        return np.maximum(self.first[a], self.first[b]) - np.minimum(self.last[a], self.last[b]) > APART


@dataclass
class Group:
    ids: list[int]
    pairs: list[tuple[int, int]]  # those that are alike and from different boxes, the best first


def _days(date: str | None) -> tuple[int, int]:
    if not date:
        return ALWAYS, NEVER
    value = json.loads(date)
    first, last = dates.span(value)
    spare = ABOUT if value["k"] == "about" else 0
    return first.toordinal() - spare, last.toordinal() + spare


class EventFinder(Job):
    """Keeps the groups of photos that are probably of one event. They are only in memory, as finding them is quick."""

    problem = "Looking for photos of the same event stopped and will be tried again."

    def __init__(self, db: Database, contents: ContentFinder):
        super().__init__()
        self.db, self.contents, self.lock = db, contents, threading.Lock()
        self.known: tuple[tuple | None, Snapshot | None] = (None, None)
        self.grouped, self.groups = None, []  # the state of the library that the groups are for

    @staticmethod
    def _state(con) -> tuple:
        """Changes whenever something that is compared does."""
        return (*con.execute("SELECT count(*), max(photo_id) FROM contents WHERE look IS NOT NULL").fetchone(),
                *con.execute("SELECT count(*), max(modified_at) FROM photos").fetchone(),
                *con.execute("SELECT count(*), sum(photo_id) FROM deleted").fetchone(),
                *con.execute("SELECT count(*), sum(group_id), sum(person_id), sum(hidden) FROM faces").fetchone())

    def _snapshot(self) -> tuple[tuple, Snapshot]:
        with self.lock:
            with self.db.read() as con:
                state = self._state(con)
                if self.known[0] == state:
                    return self.known
                photos = {row["id"]: row for row in con.execute(
                    "SELECT id, original, date FROM photos WHERE id NOT IN (SELECT photo_id FROM deleted)")}
                people = {}
                for photo_id, who in con.execute(
                        "SELECT photo_id, ifnull('p' || person_id, 'g' || group_id) FROM faces WHERE NOT hidden"
                        " UNION SELECT photo_id, 'p' || person_id FROM photo_people"):
                    people.setdefault(photo_id, set()).add(who)
            ids, looks = self.contents.looks()
            kept = np.array([photo_id in photos for photo_id in ids.tolist()], bool)
            ids, looks = ids[kept], looks[kept]
            if len(ids):  # what all photos have in common says nothing, and hides the differences
                looks = looks - looks.mean(0)
                looks /= np.maximum(np.linalg.norm(looks, axis=1, keepdims=True), 1e-6)
            order = ids.tolist()
            numbers, days = {}, np.array([_days(photos[i]["date"]) for i in order], np.int64).reshape(-1, 2)
            known = [frozenset(people.get(i, ())) for i in order]
            times = Counter(who for some in known for who in some)
            snapshot = Snapshot(
                ids, looks, np.array([numbers.setdefault(box(photos[i]["original"]), len(numbers)) for i in order], np.int64),
                days[:, 0], days[:, 1], known,
                {who: 1 - math.log(count) / math.log(max(2, len(order))) for who, count in times.items()},
                at={photo_id: at for at, photo_id in enumerate(order)})
            if self.known[1]:  # good enough until `look` has worked them out again
                snapshot.limit, snapshot.undated = self.known[1].limit, self.known[1].undated
            self.known = state, snapshot
            return self.known

    # ---- groups in the whole library ---------------------------------------

    def look(self, stopping: threading.Event | None = None) -> None:
        with self.db.read() as con:
            if self.grouped == self._state(con):
                return
        self.status.update(running=True)
        state, photos = self._snapshot()
        groups = self._find(photos, stopping)
        if groups is not None:
            self.grouped, self.groups = state, groups

    def _find(self, photos: Snapshot, stopping: threading.Event | None) -> list[Group] | None:
        size, edges = len(photos.ids), np.linspace(-1.001, 1.001, 2003)
        same, undated, different, pairs = np.zeros(2002, np.int64), np.zeros(2002, np.int64), np.zeros(2002, np.int64), []
        dated = photos.first > ALWAYS
        for start in range(0, size, 500):
            if stopping and stopping.is_set():
                return None
            rows = np.arange(start, min(size, start + 500))
            alike = photos.looks[rows] @ photos.looks.T
            later, other = rows[:, None] < np.arange(size), photos.boxes[rows, None] != photos.boxes
            far = photos.far_apart(rows[:, None], np.arange(size)) & later
            fits, both = later & other & ~far, dated[rows, None] & dated
            same += np.histogram(alike[fits & both], edges)[0]
            undated += np.histogram(alike[fits & ~both], edges)[0]
            different += np.histogram(alike[far], edges)[0]
            a, b = np.nonzero(later & ~far & (alike >= LOWEST - MOST_PEOPLE))
            pairs.append((rows[a], b, alike[a, b]))
        photos.limit, photos.undated = _limit(edges[:-1], same, different), _limit(edges[:-1], undated, different)
        if not pairs:
            return []
        a, b, alike = (np.concatenate(part) for part in zip(*pairs))
        needed = photos.needed(a, b)
        near = alike >= needed - MOST_PEOPLE
        found = [(float(fit) + photos.bonus(x, y), x, y, least) for x, y, fit, least in
                 zip(a[near].tolist(), b[near].tolist(), alike[near].tolist(), needed[near].tolist())]
        found.sort(key=lambda pair: (-pair[0], pair[1:]))
        return _group(photos, [pair[:3] for pair in found if pair[0] >= pair[3]])

    def waiting(self, con) -> list[Group]:
        """The groups that the owner has not answered yet, those that are most alike first."""
        answered = {tuple(row) for row in con.execute("SELECT photo_id, other_id FROM event_answers")}
        gone = {row[0] for row in con.execute("SELECT photo_id FROM deleted")}
        made = {}  # the events that people put a photo in: two photos of the same one need no answer any more
        for photo_id, event_id in con.execute("SELECT photo_id, event_id FROM event_photos"):
            made.setdefault(photo_id, set()).add(event_id)
        result = []
        for group in self.groups:
            pairs = [pair for pair in group.pairs if pair not in answered and not gone.intersection(pair)
                     and not made.get(pair[0], set()) & made.get(pair[1], set())]
            if pairs:
                result.append(Group([i for i in group.ids if i not in gone], pairs))
        return result

    @staticmethod
    def answer(con, ids: list[int]) -> None:
        """Do not ask about these photos together any more. With a photo that is found later, they are asked about again."""
        con.executemany("INSERT OR IGNORE INTO event_answers SELECT a.id, b.id FROM photos a, photos b WHERE a.id = ? AND b.id = ?",
                        combinations(sorted(set(ids)), 2))

    @staticmethod
    def ask_again(con, ids: list[int]) -> None:
        con.executemany("DELETE FROM event_answers WHERE photo_id = ? AND other_id = ?", combinations(sorted(set(ids)), 2))

    # ---- photos like one photo ----------------------------------------------

    def similar(self, photo_id: int, among: list[int], other_boxes: bool) -> tuple[dict[int, float], set[int]]:
        """The photos out of `among` that are most like this one, with how alike they are, and those out of them that are
        probably of the same event. With `other_boxes`, only those from another box that can be of the same date."""
        _, photos = self._snapshot()
        me = photos.at.get(photo_id)
        if me is None:
            return {}, set()
        alike = photos.looks @ photos.looks[me]
        wanted = np.isin(photos.ids, among) & (alike >= SIMILAR - MOST_PEOPLE)
        if other_boxes:
            wanted &= (photos.boxes != photos.boxes[me]) & ~photos.far_apart(me, slice(None))
        wanted[me] = False
        fits = {int(photos.ids[at]): float(alike[at]) + photos.bonus(me, at) for at in np.flatnonzero(wanted).tolist()}
        best = sorted(((fit, i) for i, fit in fits.items() if fit >= SIMILAR), reverse=True)[:SHOWN]
        return {i: fit for fit, i in best}, {i for fit, i in best if fit >= photos.needed(me, photos.at[i])}


def _limit(starts: np.ndarray, same: np.ndarray, different: np.ndarray) -> float:
    """How alike photos must be in this library to be one event. Photos with dates far apart cannot be, so how many of
    those are this much alike tells how many of the others are so by chance."""
    if not same.sum() or not different.sum():
        return USUAL
    chance = same.sum() / different.sum()
    best = None
    for step in range(round((HIGHEST - LOWEST) / STEP), -1, -1):
        limit = round(LOWEST + step * STEP, 2)
        above = starts >= limit - 1e-6
        pairs, wrong = same[above].sum(), different[above].sum() * chance
        if pairs + wrong < ENOUGH:
            continue
        if wrong > (1 - RIGHT) * pairs:
            return best or HIGHEST
        best = limit
    return best or USUAL


def _group(photos: Snapshot, pairs: list[tuple[float, int, int]]) -> list[Group]:
    """Join photos that are alike, the most alike first, while a group as a whole stays alike and its dates fit."""
    group_of, groups = {}, {}
    for _, a, b in pairs:
        for one in (a, b):
            if one not in group_of:
                group_of[one] = one
                groups[one] = [[one], photos.looks[one], photos.first[one], photos.last[one], photos.first[one] == ALWAYS]
        x, y = group_of[a], group_of[b]
        if x == y:
            continue
        (some, look, first, last, undated), (others, other_look, other_first, other_last, other_undated) = groups[x], groups[y]
        if len(some) + len(others) > LARGEST or max(first, other_first) - min(last, other_last) > APART:
            continue
        if len(some) + len(others) > 2 and look @ other_look / len(some) / len(others) < (photos.undated if undated or other_undated else photos.limit) - LOOSER:
            continue
        groups[x] = [some + others, look + other_look, max(first, other_first), min(last, other_last), undated or other_undated]
        del groups[y]
        for one in others:
            group_of[one] = x
    across = {}
    for _, a, b in pairs:  # the best first, so the groups with the best pairs come first too
        if group_of[a] == group_of[b] and photos.boxes[a] != photos.boxes[b]:
            across.setdefault(group_of[a], []).append(tuple(sorted((int(photos.ids[a]), int(photos.ids[b])))))
    return [Group(sorted(int(photos.ids[one]) for one in groups[key][0]), found) for key, found in across.items()]
