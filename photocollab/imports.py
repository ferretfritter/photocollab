"""Brings a family tree from a file into PhotoCollab.

First comes a plan, which says who in the file is who here, who is new and what is added, and which the user can change.
Only what is still empty here is filled in. What an owner imports is saved at once, and what a user imports waits for the
owner as one change; see review.py. Either way it is done in one change of the database, so all of it is there or nothing.
"""
import json
import re
import secrets
import threading
import time
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from . import dates, relatives, review
from .gedcom import Tree
from .library import Library, Refused

MOST = 2000  # people added at once, because the drawing of the tree gets slow with many more
SMALL = 500  # files with more people than this bring in only the family around those who are here already, unless asked
NEW, OUT = 0, -1  # what someone in the file can be, instead of the number of a person who is here
KEPT_FOR = 2 * 3600


# ---- files being looked at -----------------------------------------------

@dataclass
class Opened:
    user_id: int
    name: str
    tree: Tree
    at: float


class Files:
    """The files that were just opened, in memory only, so that they need not be sent again for each change of the plan."""

    def __init__(self):
        self.lock, self.opened = threading.Lock(), {}

    def add(self, user_id: int, name: str, tree: Tree) -> str:
        with self.lock:
            now, token = time.time(), secrets.token_urlsafe(12)
            # One for each user, as the tree of a large file takes some memory.
            self.opened = {key: one for key, one in self.opened.items() if one.user_id != user_id and one.at > now - KEPT_FOR}
            self.opened[token] = Opened(user_id, name, tree, now)
            return token

    def get(self, user_id: int, token: str) -> Opened:
        with self.lock:
            one = self.opened.get(token)
        if not one or one.user_id != user_id:
            raise Refused("Choose the file again. It was opened too long ago, or PhotoCollab was restarted.")
        return one


# ---- who is who ----------------------------------------------------------

def _simple(name: str) -> str:
    """A name without accents, capitals, points and what is in brackets or quotes, such as a nickname."""
    name = re.sub(r"\([^)]*\)|[\"“”][^\"“”]*[\"“”]", " ", name)
    for letter, plain in (("ø", "o"), ("ł", "l"), ("đ", "d"), ("ß", "ss"), ("æ", "ae"), ("Ø", "O"), ("Ł", "L"), ("Đ", "D"), ("Æ", "AE")):
        name = name.replace(letter, plain)
    name = "".join(c for c in unicodedata.normalize("NFKD", name) if not unicodedata.combining(c)).casefold()
    return " ".join(re.findall(r"\w+", name))


_AFTER = re.compile(r" (jr|sr|[ivx]+)$")


def _loose(name: str) -> str:
    """Only the first and the last name."""
    words = _AFTER.sub("", _simple(name)).split()
    return f"{words[0]} {words[-1]}" if len(words) > 1 else ""


def _day(row, which: str) -> dict | None:
    return json.loads(row[which]) if row[which] else None


def _apart(one: dict | None, other: dict | None) -> int:
    """How many years are at least between two dates. Without one of them nothing is known, which is 0."""
    if not one or not other:
        return 0
    (a, b), (c, d) = dates.span(one), dates.span(other)
    years = max(c.year - b.year, a.year - d.year, 0)
    return max(0, years - 5) if "about" in (one["k"], other["k"]) else years or int(b < c or d < a)


def _fits(person, row) -> int:
    """How well the dates of someone in the file and someone here go together: 2 the same, 1 unknown, 0 nearly, -1 not at all."""
    born, died = _day(row, "born"), _day(row, "died")
    apart = max(_apart(person.born, born), _apart(person.died, died))
    if apart > 2:
        return -1
    if row["last"] and person.born and not person.died and row["last"] > person.born["y"] + 110:
        return -1
    if row["first"]:  # the years of their photos, some of which can have a wrong date
        if (person.died and row["last"] > dates.span(person.died)[1].year + 1) or (person.born and row["first"] < dates.span(person.born)[0].year - 1):
            return -1 if person.died and row["first"] > dates.span(person.died)[1].year + 1 else 0
    if apart:
        return 0
    return 2 if person.born and born or person.died and died else 1


def match(tree: Tree, known: list, answered=()) -> tuple[dict[str, int], dict[str, int]]:
    """Who in the file is certainly, and who is perhaps, someone who is here already. The user `answered` for some people."""
    here, loosely = defaultdict(list), defaultdict(list)
    for row in known:
        here[_simple(row["name"])].append(row)
        loosely[_loose(row["name"])].append(row)
    partners = defaultdict(set)
    for family in tree.families:
        for one in family.parents:
            partners[one] |= set(family.parents) - {one}
    exact, near = [], []
    for ref, person in tree.people.items():
        if not person.name or ref in answered:
            continue
        found = {row["id"]: row for name in person.names for row in here[_simple(name)]}
        exact += [(_fits(person, row), ref, row["id"]) for row in found.values()]
        # People here may have only their first and last name, or the last name of their husband or wife.
        given = re.split(r"[\s-]", person.given)[0]
        surnames = {person.surname} | {tree.people[other].surname for other in partners[ref]}
        others = {_loose(name) for name in person.names} | {_loose(f"{given} {surname}") for surname in surnames if given and surname}
        near += [(_fits(person, row), ref, row["id"]) for name in others - {""} for row in loosely[name] if row["id"] not in found]
    sure, maybe = {}, {}
    for level in (2, 1):  # with a date that fits, and then with only the name, each only if nobody else could be meant
        used = set(sure.values())
        fit = [(ref, i) for fits, ref, i in exact if fits >= level and ref not in sure and i not in used]
        refs, ids = Counter(ref for ref, _ in fit), Counter(i for _, i in fit)
        sure |= {ref: i for ref, i in fit if refs[ref] == ids[i] == 1}
    used = set(sure.values())
    # Of several, first the one who was born last, who is the likeliest to be in photos.
    young = lambda ref: -tree.people[ref].born["y"] if tree.people[ref].born else 0
    for *_, ref, i in sorted((-fits, at, young(ref), ref, i) for at, found in enumerate((exact, near)) for fits, ref, i in found if fits >= 0):
        if ref not in sure and ref not in maybe and i not in used:
            maybe[ref] = i
            used.add(i)
    return sure, maybe


def duplicates(known: list, family: dict[int, list[dict]]) -> list[tuple[int, int]]:
    """Pairs of people here who may be the same one, going by their names and dates, the likeliest first."""
    same, loosely, words = defaultdict(list), defaultdict(list), defaultdict(set)
    said = {row["id"]: set(_simple(row["name"]).split()) for row in known}
    for row in known:
        same[_simple(row["name"])].append(row["id"])
        loosely[_loose(row["name"])].append(row["id"])
        for word in said[row["id"]]:
            words[word].add(row["id"])
    groups = [them for by_name in (same, loosely) for name, them in by_name.items() if name]
    for i, them in said.items():  # someone with only a part of the name of another, unless that fits many people
        longer = set.intersection(*(words[word] for word in them)) - {i} if them else ()
        groups += [[i, other] for other in longer] if len(longer) <= 3 else []
    rows, related = {row["id"]: row for row in known}, {(i, one["id"]) for i, them in family.items() for one in them}
    pairs = dict.fromkeys((min(a, b), max(a, b)) for them in groups if len(them) <= 20 for at, a in enumerate(them) for b in them[at + 1:])
    return [pair for pair in pairs if pair not in related
            and all(_apart(*(_day(rows[i], which) for i in pair)) <= 2 for which in ("born", "died"))]


# ---- the plan ------------------------------------------------------------

@dataclass
class Plan:
    names: dict[str, str]  # what everyone who is brought in is called here
    same: dict[str, int]  # the number of those who are here already
    maybe: dict[str, int]
    new: list[str]
    lives: dict[str, dict[str, dict]] = field(default_factory=dict)  # the dates that are added
    kept: dict[str, dict[str, dict]] = field(default_factory=dict)  # dates in the file that are not used, as another is here
    links: list[tuple[str, str, str]] = field(default_factory=list)  # (one, what the other is to them, other)
    other_links: list[tuple[str, str, str, str]] = field(default_factory=list)  # not used either, with what is here
    reach: int = 0
    left_out: dict[str, int] = field(default_factory=dict)


def _around(tree: Tree, start, steps: int) -> set[str]:
    """Everyone within so many steps of these people, where parents, partners, children, brothers and sisters are one step."""
    families = defaultdict(list)
    for family in tree.families:
        for one in family.parents + family.children:
            families[one].append(family)
    found = last = set(start)
    for _ in range(steps):
        last = {other for one in last for family in families[one] for other in family.parents + family.children} - found
        found = found | last
    return found


def _links_between(tree: Tree, refs) -> list[tuple[str, str, str]]:
    """The relationships between these people, each once, as (one, what the other is to them, other)."""
    found, parents = {}, defaultdict(set)

    def say(one, kind, other):
        if one != other:
            found.setdefault(frozenset((one, other)), (one, kind, other))

    inside = [([p for p in family.parents if p in refs], [c for c in family.children if c in refs]) for family in tree.families]
    for them, _ in inside:
        for at, one in enumerate(them):
            for other in them[at + 1:]:
                say(one, "partner", other)
    for them, children in inside:
        for one in them:
            for child in children:
                say(one, "child", child)
                parents[child].add(one)
    for _, children in inside:  # those with a parent in common need no line of their own
        for at, one in enumerate(children):
            for other in children[at + 1:]:
                if not parents[one] & parents[other]:
                    say(one, "sibling", other)
    return list(found.values())


def _new_names(tree: Tree, new: list[str], taken: set[str]) -> dict[str, str]:
    """Names for new people. Here everyone has a name of their own, so those with the same one also get a year."""
    names, often = {}, defaultdict(int)
    for ref in new:
        often[tree.people[ref].name.lower()] += 1
    taken = set(taken)
    for ref in new:
        person = tree.people[ref]
        tries = [person.name] if often[person.name.lower()] == 1 else []
        tries += [f"{person.name} ({said}{day['y']})" for said, day in (("", person.born), ("died ", person.died)) if day]
        tries += [] if tries else [person.name]
        name = next((one for one in tries if one.lower() not in taken), None)
        number = 2
        while name is None:
            if (one := f"{person.name} ({number})").lower() not in taken:
                name = one
            number += 1
        names[ref] = name
        taken.add(name.lower())
    return names


def make_plan(tree: Tree, known: list, taken: set[str], family: dict[int, list[dict]], choices: dict[str, int], reach: int | None) -> Plan:
    """What importing would do. `known` has the people whom the user sees, with their dates and the years of their photos,
    `taken` all names in lower case, `family` the relationships that are here, and `choices` what the user said about people."""
    here = {row["id"]: row for row in known}
    choices = {ref: i for ref, i in choices.items() if ref in tree.people}
    picked = [i for i in choices.values() if i > 0]
    if not set(picked) <= set(here):
        raise Refused("Someone you chose is not here any more. Choose the file again.")
    for i in picked:
        if picked.count(i) > 1:
            raise Refused(f"{here[i]['name']} is chosen for two people in the file.")
    sure, maybe = match(tree, [row for row in known if row["id"] not in picked], choices)
    same = sure | {ref: i for ref, i in choices.items() if i > 0}
    out = {ref for ref, choice in choices.items() if choice == OUT}
    named = {ref for ref, person in tree.people.items() if person.name or ref in same} - out
    if reach is None or not same:
        reach = 2 if same and len(named) > SMALL else 0
    wanted = (named & _around(tree, same, reach) if reach else named) | set(same)
    links = _links_between(tree, wanted)
    # Someone new without any relationship would not show up anywhere.
    related = {one for a, _, b in links for one in (a, b)}
    new = [ref for ref in tree.people if ref in wanted and ref in related and ref not in same]
    alone = [ref for ref in wanted if ref not in related and ref not in same]
    names = {ref: here[i]["name"] for ref, i in same.items()} | _new_names(tree, new, taken)
    plan = Plan(names, same, maybe, new, reach=reach, left_out={
        "nameless": sum(not person.name and ref not in same and ref not in out for ref, person in tree.people.items()), "alone": len(alone),
        "far": len(named) - len(wanted), "dates": tree.odd_dates})
    for ref in names:
        person, row = tree.people[ref], here.get(same.get(ref))
        life, kept = {}, {}
        for which in ("born", "died"):
            new_day, old = getattr(person, which), _day(row, which) if row else None
            if not new_day or new_day == old:
                continue
            if not old or dates.within(new_day, old):
                life[which] = new_day
            elif not dates.within(old, new_day):
                kept[which] = new_day
        try:
            dates.check_life(**{which: life.get(which) or (_day(row, which) if row else None) for which in ("born", "died")})
        except dates.BadDate:  # what is here does not fit with the file
            kept |= life
            life = {}
        if life:
            plan.lives[ref] = life
        if kept:
            plan.kept[ref] = kept
    now = {(i, one["id"]): one["kind"] for i, them in family.items() for one in them}
    for one, kind, other in links:
        there = now.get((same.get(one), same.get(other)))
        if not there:
            plan.links.append((one, kind, other))
        elif there != kind:
            plan.other_links.append((one, kind, other, there))
    return plan


# ---- showing it ----------------------------------------------------------

def _years(person) -> str:
    return dates.life_label(person.born, person.died)


def _family_words(tree: Tree) -> dict[str, str]:
    """Something about everyone's family, to tell people with the same name apart."""
    said = {}
    names = lambda refs: " and ".join(filter(None, (tree.people[ref].name for ref in refs)))
    for family in tree.families:
        for child in family.children:
            if parents := names(family.parents):
                said.setdefault(child, f"child of {parents}")
    for family in tree.families:
        for one in family.parents:
            others = names(other for other in family.parents if other != one)
            if others or (children := names(family.children[:2])):
                said.setdefault(one, f"partner of {others}" if others else f"parent of {children}")
    return said


def everyone(tree: Tree) -> list[list[str]]:
    """The people in the file with words that belong to only one of them, to choose from."""
    words, seen, found = _family_words(tree), set(), []
    for ref, person in tree.people.items():
        if person.name:
            label = person.name + (f", {_years(person)}" if _years(person) else "")
            if label in seen and ref in words:
                label += f", {words[ref]}"
            start, number = label, 2
            while label in seen:
                label, number = f"{start}, number {number}", number + 1
            seen.add(label)
            found.append([ref, label])
    return found


def shown(tree: Tree, plan: Plan, known: list) -> dict:
    """The plan for the page."""
    words, here = _family_words(tree), {row["id"]: row for row in known}
    label = lambda days: {which: dates.label(day) for which, day in days.items()}

    def in_file(ref):
        return {"ref": ref, "name": tree.people[ref].name, "life": _years(tree.people[ref]), "family": words.get(ref, "")}

    def person_here(i):
        row = here[i]
        return {"id": i, "name": row["name"], "life": dates.life_label(_day(row, "born"), _day(row, "died")), "count": row["count"]}

    more = defaultdict(int)
    for one, _, other in plan.links:
        more[one] += 1
        more[other] += 1
    matched = set(plan.same.values()) | set(plan.maybe.values())
    return {"total": len(tree.people), "reach": plan.reach, "most": MOST, "left_out": plan.left_out,
            "same": [in_file(ref) | {"here": person_here(i), "adds": label(plan.lives.get(ref, {})), "links": more[ref], "keeps": [
                {"kind": which, "file": dates.label(day), "here": dates.label(_day(here[i], which))} for which, day in plan.kept.get(ref, {}).items()]}
                for ref, i in plan.same.items()],
            "maybe": [in_file(ref) | {"here": person_here(i)} for ref, i in plan.maybe.items()],
            "new": [in_file(ref) | {"name": plan.names[ref]} for ref in plan.new],
            "other_links": [{"person": plan.names[one], "other": plan.names[other], "file": kind, "here": there} for one, kind, other, there in plan.other_links],
            "unmatched": [person_here(row["id"]) for row in known if row["count"] and row["id"] not in matched],
            "links": len(plan.links), "dates": sum(map(len, plan.lives.values()))}


# ---- doing it ------------------------------------------------------------

def _keep_import(con, user_id: int, name: str, plan: Plan, status: str) -> int:
    counts = {"people": len(plan.new), "links": len(plan.links), "dates": sum(map(len, plan.lives.values()))}
    if not plan.links and not plan.lives:
        raise Refused("Everything in this file is here already.")
    if len(plan.new) > MOST:
        raise Refused(f"That would add {len(plan.new):,} people. PhotoCollab can add up to {MOST:,} from one file, so bring in only the closest family.")
    return con.execute("INSERT INTO tree_imports (user_id, file, people, links, dates, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (user_id, name, *counts.values(), status, time.time())).lastrowid


def _action(con) -> int | None:
    return con.execute("SELECT action_id FROM acting").fetchone()[0]


def save(con, user_id: int, name: str, plan: Plan) -> int:
    """Import for the owner."""
    number = _keep_import(con, user_id, name, plan, "approved")
    con.execute("UPDATE tree_imports SET action_id = ? WHERE id = ?", (_action(con), number))
    ids = dict(plan.same)
    text = lambda day: json.dumps(day) if day else None
    for ref in plan.new:
        life = plan.lives.get(ref, {})
        ids[ref] = con.execute("INSERT INTO people (name, born, died) VALUES (?, ?, ?)", (plan.names[ref], text(life.get("born")), text(life.get("died")))).lastrowid
    for ref in plan.same:
        for which, day in plan.lives.get(ref, {}).items():
            con.execute(f"UPDATE people SET {which} = ? WHERE id = ?", (text(day), ids[ref]))
    con.executemany("INSERT OR IGNORE INTO family VALUES (?, ?, ?)", [row for one, kind, other in plan.links for row in (
        (ids[one], ids[other], kind), (ids[other], ids[one], relatives.BACK[kind]))])
    return number


def suggest(con, user_id: int, name: str, plan: Plan) -> int:
    """Import for a user, for whom it is done now. For everyone else it waits for the owner."""
    number = _keep_import(con, user_id, name, plan, "pending")
    for one, kind, other in plan.links:
        review.change_person(con, user_id, plan.names[one], "family", kind, plan.names[other], number)
    for ref, life in plan.lives.items():
        for which, day in life.items():
            review.change_person(con, user_id, plan.names[ref], which, day, None, number)
    return number


def waiting(con, user_id: int) -> list[dict]:
    """The imports with something in them that waits for the owner."""
    return [{key: row[key] for key in ("id", "file", "people", "links", "dates", "left", "by")} | {"mine": row["user_id"] == user_id}
            for row in con.execute(f"SELECT i.*, (SELECT count(*) FROM main.person_changes WHERE import_id = i.id AND status = 'pending') AS left,"
                                   f" (SELECT {review.SHOWN_NAME} FROM users WHERE users.id = i.user_id) AS by FROM tree_imports i"
                                   " WHERE status = 'pending' ORDER BY i.id") if row["left"]]


def refused(con, user_id: int) -> list[str]:
    """The files that this user imported and the owner then ignored, for a short note to them."""
    return [row["file"] for row in con.execute("SELECT file FROM tree_imports WHERE user_id = ? AND status = 'declined' AND answered_at > ? ORDER BY id",
                                               (user_id, time.time() - review.ANSWER_SHOWN))]


def decide(con, number: int, approve: bool) -> int:
    """Approve or ignore all that still waits of an import. Returns how much was not used, because meanwhile something else
    was entered in its place."""
    rows = con.execute("SELECT * FROM person_changes WHERE import_id = ? AND status = 'pending' ORDER BY kind != 'family', id", (number,)).fetchall()
    if not rows:
        raise Refused("That import no longer waits.")
    con.execute("UPDATE tree_imports SET status = ?, answered_at = ?, action_id = ? WHERE id = ?",
                ("approved" if approve else "declined", time.time(), _action(con), number))
    skipped = 0
    for row in rows:
        value, now = json.loads(row["value"]), review._final(con, row) if approve else None
        good = approve and (not now or row["kind"] != "family" and dates.within(value, now))
        if good:
            try:
                review.decide_person(con, row, True, value, clean_up=False)
            except (Refused, dates.BadDate):
                good = False
        if not good:
            con.execute("UPDATE person_changes SET status = 'declined' WHERE id = ?", (row["id"],))
            skipped += approve and value != now
        else:  # the user is told about the import as a whole
            con.execute("UPDATE person_changes SET answered_at = NULL WHERE id = ?", (row["id"],))
    Library._drop_unused_people(con)
    return skipped


def undoable(con) -> list[dict]:
    """The imports that can still be taken back, the newest first."""
    return [dict(row) for row in con.execute(f"SELECT i.id, file, people, links, dates, coalesce(answered_at, i.created_at) AS at, {review.SHOWN_NAME} AS by"
                                             " FROM tree_imports i JOIN users ON users.id = user_id WHERE status = 'approved' AND action_id IS NOT NULL ORDER BY at DESC LIMIT 10")]


def undo(con, number: int) -> int | None:
    """Take back what an import did, except for what someone changed since. Returns the action that did it."""
    row = con.execute("SELECT action_id FROM tree_imports WHERE id = ? AND status = 'approved' AND action_id IS NOT NULL", (number,)).fetchone()
    if not row:
        raise Refused("That import was already undone, or cannot be.")
    con.execute("UPDATE tree_imports SET status = 'undone' WHERE id = ?", (number,))
    done = con.execute("SELECT * FROM history WHERE action_id = ? AND item IN ('people', 'family') ORDER BY id DESC", (row["action_id"],)).fetchall()
    for line in done:
        before, after = (json.loads(line[key]) if line[key] else {} for key in ("before", "after"))
        if line["item"] == "family" and line["change"] == "added":
            con.execute("DELETE FROM family WHERE person_id = ? AND other_id = ? AND kind = ?", (after["person_id"], after["other_id"], after["kind"]))
        elif line["item"] == "people" and line["change"] in ("added", "changed"):
            for which in ("born", "died"):
                if after.get(which):
                    con.execute(f"UPDATE people SET {which} = ? WHERE id = ? AND {which} = ?", (before.get(which), line["row_id"], after[which]))
    Library._drop_unused_people(con)
    return row["action_id"]
