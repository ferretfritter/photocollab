"""The list of what people did, and undoing something in it, also when much has happened since.

`history` says how each row of the database was before and after an action. Undoing puts back what the action changed, but
only where it is still as the action left it. What somebody changed again since stays, and the user is told about that.
An undo is an action too, so it is in the list and can be undone as well.
"""
import json
import math
import sqlite3
import time
from collections import Counter

from . import dates, history, imports, places
from .library import Library, Refused
from .profiles import SHOWN_NAME
from .tasks import UNDONE, WAITING, Item, Tasks

# What the owner can undo here. Other actions change nothing that can be put back, or have their own place for it.
OWNER = {"decide", "approve_all", "change_photos", "change_many", "undo", "tend_task", "undo_action", "delete_photos", "restore_photos",
         "name_face", "unname_face", "reject_name", "unreject_name", "clear_guesses", "suggest_again", "hide_face", "show_faces",
         "remove_face", "add_face", "rename_person", "edit_person", "combine_people", "set_birth_date", "set_death_date", "set_family",
         "set_details", "import_tree", "decide_import", "undo_import", "decide_person", "add_album", "change_album", "delete_album",
         "decide_album", "add_event", "change_event", "delete_event", "decide_event", "event_done", "event_again", "delete_comment"}
# What users can take back themselves, as long as it waits for the owner. The owner answers those in Changes to review.
USER = {"suggest", "change_album", "delete_album", "edit_person", "set_birth_date", "set_death_date", "set_details", "set_family",
        "combine_people", "import_tree", "add_event", "change_event", "delete_event"}
FINAL = {"add_album"}  # of what users do, this is final at once, so the owner can undo it
# Not in the list: messages are only for who is in them, and an account is only its user's own business.
PRIVATE = {"setup", "login", "logout", "change_password", "change_profile", "set_picture", "remove_picture", "forgot_password",
           "make_reset_link", "ignore_reset", "reset_password", "download", "download_many", "start_chat", "send_message", "delete_message", "change_chat", "leave_chat"}
UNDOING = ("undo", "tend_task", "undo_action", "undo_import")
MOVES = {"rename_person", "combine_people", "decide_person"}  # these give someone's photos to a person with another number
ANSWERS = {"decide", "approve_all", "decide_person", "decide_album", "decide_event"}

WAITS = ("suggestions", "album_changes", "person_changes", "event_changes", "tree_imports")  # with what users asked for
# Tables in the order in which rows are put back, so that what a row refers to is there.
ORDER = ("people", "albums", "events", "faces", "photo_people", "family", "album_photos", "album_users", "event_photos", "event_answers",
         "face_rejects", "deleted", "comments", *WAITS)
FIELDS = ("date", "source", "description", "location")  # of a photo, which are written into its file
LINES, READ, PAGE = 4, 300, 30  # lines to show for an action, rows to read for those, and actions on a page


def _keys(con, table: str) -> list[str]:
    """What tells the rows of a table apart."""
    columns = con.execute(f"PRAGMA table_info({table})").fetchall()
    return ["id"] if any(row["name"] == "id" for row in columns) else [row["name"] for row in columns if row["pk"]]


def _part(value):
    return value.lower() if isinstance(value, str) else value


def fold(con, rows) -> dict[tuple, list]:
    """What an action changed in the end: for each row how it was and how it became, without what is the same. None means
    that there was no such row."""
    keys, net = {}, {}
    for row in rows:
        table = row["item"]
        before, after = (json.loads(row[key]) if row[key] else None for key in ("before", "after"))
        if before is None and after is None:  # its photo was deleted for good
            continue
        if keys.setdefault(table, _keys(con, table)) == ["id"]:
            steps = [((table, row["row_id"]), before, after)]
        else:
            place = lambda line: (table, *(_part(line.get(key)) for key in keys[table]))
            steps = [(place(before), before, None)] if before else []
            steps += [(place(after), None, after)] if after else []
        for key, old, new in steps:
            if key not in net:
                net[key] = [old, new]
                continue
            was, now = net[key]
            if old and new:  # only what differs is in these
                net[key] = [{**old, **was} if was is not None else None, {**(now or {}), **new}]
            elif new:
                net[key][1] = new
            else:
                net[key] = [{**old, **was} if was is not None else None, None]
    result = {}
    for key, (was, now) in net.items():
        if was and now and (was == now or keys[key[0]] == ["id"]):  # rows without a number are put back whole
            same = {column for column in was if column in now and was[column] == now[column]}
            was, now = ({column: value for column, value in line.items() if column not in same} for line in (was, now))
        if was or now:
            result[key] = [was, now]
    return result


def _same(one, other) -> bool:
    return math.isclose(one, other, rel_tol=1e-9, abs_tol=1e-9) if isinstance(one, float) and isinstance(other, (int, float)) else one == other


class _Undo:
    """One undo, inside `Library.change()`."""

    def __init__(self, con, library: Library, action):
        self.con, self.library, self.action = con, library, action
        rows = con.execute("SELECT * FROM history WHERE action_id = ? ORDER BY id", (action["id"],)).fetchall()
        self.net, self.last = fold(con, rows), rows[-1]["id"] if rows else 0
        self.done = 0
        self.stays = []  # the rows that were changed again since
        self.numbers = {}  # rows that came back with another number, as theirs is used by something else now
        self.photos = set()  # those whose people changed
        self.became_known = {}
        self.columns = {table: {row["name"] for row in con.execute(f"PRAGMA table_info({table})")} for table in ORDER}

    # ---- who someone is now ----------------------------------------------

    def became(self, person: int | None) -> int | None:
        """The number that a person has now, if they were renamed or combined with someone since. It is -1 if they are gone."""
        if person is None:
            return None
        if person not in self.became_known:
            now = person
            gone = self.con.execute("SELECT id, action_id FROM history WHERE item = 'people' AND change = 'removed' AND row_id = ? AND id > ?"
                                    " ORDER BY id LIMIT 1", (person, self.last)).fetchone()
            there = self.con.execute("SELECT 1 FROM people WHERE id = ?", (person,)).fetchone()
            back = gone and there and self.con.execute("SELECT 1 FROM history WHERE item = 'people' AND change = 'added' AND row_id = ? AND id > ?",
                                             (person, gone["id"])).fetchone()
            if gone and not (back and undone(self.con, [gone["action_id"]])):
                to = self._moved(gone["action_id"], person) if _first_kind(self.con, gone["action_id"]) in MOVES else None
                now = self._follow(to, gone["id"]) if to else -1
            self.became_known[person] = now
        return self.became_known[person]

    def _follow(self, person: int, since: int) -> int | None:
        last, self.last = self.last, since
        try:
            return self.became(person)
        finally:
            self.last = last

    def _moved(self, action_id: int, person: int) -> int | None:
        """Who got the photos of a person in an action that gave them another name."""
        row = self.con.execute("SELECT json_extract(after, '$.person_id') FROM history WHERE action_id = ? AND item = 'faces'"
                               " AND json_extract(before, '$.person_id') = ? AND json_extract(after, '$.person_id') IS NOT NULL LIMIT 1",
                               (action_id, person)).fetchone()
        if not row:  # older photos can have people without a face
            photo = self.con.execute("SELECT photo_id FROM history WHERE action_id = ? AND item = 'photo_people' AND change = 'removed'"
                                     " AND json_extract(before, '$.person_id') = ? LIMIT 1", (action_id, person)).fetchone()
            row = photo and self.con.execute("SELECT json_extract(after, '$.person_id') FROM history WHERE action_id = ? AND photo_id = ?"
                                             " AND item = 'photo_people' AND change = 'added' LIMIT 1", (action_id, photo[0])).fetchone()
        return row[0] if row else None

    def person(self, number: int, name: str | None) -> int | None:
        """The person that a row is about, who is made again if nobody was left in any photo with that name."""
        if ("people", number) in self.numbers:
            return self.numbers["people", number]
        now = self.became(number)
        if self.con.execute("SELECT 1 FROM people WHERE id = ?", (now,)).fetchone():
            return now
        if not name:
            return None
        self.con.execute("INSERT OR IGNORE INTO people (name) VALUES (?)", (name,))
        return self.con.execute("SELECT id FROM people WHERE name = ?", (name,)).fetchone()["id"]

    # ---- rows ------------------------------------------------------------

    def now_at(self, key: tuple):
        """The row as it is now."""
        table, *place = key
        columns = _keys(self.con, table)
        if table in ("photo_people", "family"):
            place = [self.became(value) if column.endswith("n_id") or column == "other_id" else value for column, value in zip(columns, place)]
        return self.con.execute(f"SELECT * FROM {table} WHERE {' AND '.join(f'{column} = ?' for column in columns)}", place).fetchone()

    def as_left(self, table: str, line: dict, row) -> bool:
        """Whether a row is still as the action left it."""
        for column, value in line.items():
            if column not in self.columns[table] or (table, column) in history.SECRET or table == "faces" and column in ("group_id", "fixed"):
                continue
            if column == "person_id" or column == "other_id" and table == "family":
                value = self.became(value)
            if not _same(value, row[column]):
                return False
        return True

    def put(self, table: str, line: dict) -> bool:
        """Put a row back that is gone."""
        line = dict(line)
        for column, (name, other) in history.NAMED.items():
            if table == "event_answers" or column not in self.columns[table]:
                continue
            if line.get(column) is None:
                line.pop(name, None)
                continue
            kept = line.pop(name, None)
            line[column] = self.person(line[column], kept) if other == "people" else self.numbers.get((other, line[column]), line[column])
            if line[column] is None:
                return False
        line = {column: value for column, value in line.items() if column in self.columns[table]}
        if table in ("albums", "events"):  # when it was made is not in the history itself
            made = self.con.execute("SELECT min(at) FROM history WHERE item = ? AND row_id = ? AND change = 'added'", (table, line["id"])).fetchone()[0]
            line["created_at"] = made or self.action["at"]
        number = line.get("id")
        if number is not None and self.con.execute(f"SELECT 1 FROM {table} WHERE id = ?", (number,)).fetchone():
            line["id"] = None
        if table == "comments" and line.get("reply_to"):
            line["reply_to"] = self.numbers.get((table, line["reply_to"]), line["reply_to"])
        try:
            new = self.con.execute(f"INSERT INTO {table} ({', '.join(line)}) VALUES ({', '.join('?' * len(line))})", list(line.values())).lastrowid
        except sqlite3.IntegrityError:  # something else has its name or place now, or what it belongs to is gone
            if table == "people" and (there := self.con.execute("SELECT id FROM people WHERE name = ?", (line["name"],)).fetchone()):
                self.numbers[table, number] = there["id"]
            return False
        if number is not None:
            self.numbers[table, number] = number if line["id"] is not None else new
        return True

    def count(self, key: tuple, good: bool | None) -> None:
        """None means that it was as before already."""
        if good is None:
            return
        if good:
            self.done += 1
        else:
            self.stays.append(key)

    def back(self, table: str, key: tuple, was: dict | None, now: dict | None) -> None:
        """Put one row back as it was."""
        row = self.now_at(key)
        if was is not None and now is not None and _keys(self.con, table) != ["id"]:
            if not row or not self.as_left(table, now, row):
                return self.count(key, bool(row) and self.as_left(table, was, row) and None)
            self.con.execute(f"DELETE FROM {table} WHERE {' AND '.join(f'{column} = ?' for column in _keys(self.con, table))}",
                             [row[column] for column in _keys(self.con, table)])
            self.count(key, self.put(table, was))
        elif was is not None and now is not None:
            if not row or not self.as_left(table, now, row):
                return self.count(key, bool(row) and self.as_left(table, was, row) and None)
            columns = [column for column in was if column in self.columns[table]]
            try:
                self.con.execute(f"UPDATE {table} SET {', '.join(f'{column} = ?' for column in columns)} WHERE id = ?", [*(was[c] for c in columns), key[1]])
            except sqlite3.IntegrityError:  # another one has that name now
                return self.count(key, False)
            self.count(key, True)
            if table == "people" and {"name", "description", "links"} & set(columns):
                self.photos |= {row[0] for row in self.con.execute("SELECT photo_id FROM photo_people WHERE person_id = ?", (key[1],))}
        elif was is not None:
            if row and table not in ("people", "albums", "events", "comments", *WAITS):
                return self.count(key, self.as_left(table, was, row) and None)
            self.count(key, self.put(table, was))
        elif row:
            good = self.as_left(table, now, row)
            if good:
                columns = _keys(self.con, table)
                self.con.execute(f"DELETE FROM {table} WHERE {' AND '.join(f'{column} = ?' for column in columns)}", [row[column] for column in columns])
            self.count(key, good)

    # ---- faces and the people in photos ----------------------------------

    def face(self, key: tuple, was: dict | None, now: dict | None) -> None:
        row = self.now_at(key)
        if not row:
            return self.count(key, False)
        if was is None:  # it was drawn
            if row["person_id"] or not self.as_left("faces", now, row):
                return self.count(key, bool(row["hidden"]) and None)
            self.library.forget_face(self.con, {**dict(row), "name": None})
            return self.count(key, True)
        if now is None:
            return self.count(key, False)
        if not self.as_left("faces", now, row):
            return self.count(key, None if self.as_left("faces", was, row) else False)
        new = {column: value for column, value in was.items() if column in self.columns["faces"]}
        for column in ("group_id", "fixed"):  # the app may have put it in another group by itself
            if column in new and row[column] != now[column]:
                del new[column]
        if not new:
            return
        if new.get("person_id") is not None:
            new["person_id"] = self.person(new["person_id"], was.get("person"))
            other = self.con.execute("SELECT id FROM faces WHERE photo_id = ? AND person_id = ? AND id != ? AND NOT hidden",
                                     (row["photo_id"], new["person_id"], key[1])).fetchall()
            if new["person_id"] is None or any(("faces", one["id"]) not in self.net for one in other):  # nobody is in a photo twice
                return self.count(key, False)
        self.con.execute(f"UPDATE faces SET {', '.join(f'{column} = ?' for column in new)} WHERE id = ?", [*new.values(), key[1]])
        if "person_id" in new:
            self.named.append(key[1])
        if {"person_id", "hidden"} & set(new):
            self.photos.add(row["photo_id"])
        self.count(key, True)

    def regroup(self) -> None:
        """A group of faces is one person. Faces that got or lost a name leave a group that has someone else, or the app
        would give them that name again."""
        free, moved = self.con.execute("SELECT coalesce(max(group_id), 0) + 1 FROM faces").fetchone()[0], {}
        for face_id in self.named:
            face = self.con.execute("SELECT group_id, person_id FROM faces WHERE id = ?", (face_id,)).fetchone()
            if self.con.execute("SELECT 1 FROM faces WHERE group_id = ? AND id != ? AND person_id IS NOT NULL AND person_id IS NOT ? LIMIT 1",
                                (face["group_id"], face_id, face["person_id"])).fetchone():
                key = (face["group_id"], face["person_id"]) if face["person_id"] else face_id
                if key not in moved:
                    moved[key], free = free, free + 1
                self.con.execute("UPDATE faces SET group_id = ?, fixed = ? WHERE id = ?", (moved[key], int(not face["person_id"]), face_id))

    def people_in_photo(self, key: tuple, was: dict | None, now: dict | None) -> None:
        self.photos.add(key[1])
        if now is not None and was is None:
            person = self.became(key[2])
            if self.con.execute("SELECT 1 FROM faces WHERE photo_id = ? AND person_id = ?", (key[1], person)).fetchone():
                return
            self.done += self.con.execute("DELETE FROM photo_people WHERE photo_id = ? AND person_id = ?", (key[1], person)).rowcount
        elif was is not None and now is None:
            had = [k for k in self.stays if k[0] == "faces" and (self.net[k][0] or {}).get("person_id") == key[2]
                   and self.con.execute("SELECT 1 FROM faces WHERE id = ? AND photo_id = ?", (k[1], key[1])).fetchone()]
            if not had:  # or their face there is someone else's now, and a person is only in a photo with a face
                self.back("photo_people", key, was, now)

    # ---- everything ------------------------------------------------------

    def photo(self, key: tuple, was: dict | None, now: dict | None) -> None:
        photo = self.con.execute("SELECT * FROM photos WHERE id = ?", (key[1],)).fetchone()
        changed = [column for column in FIELDS if was and column in was]
        if not photo or was is None or now is None:
            return self.count(key, False)
        good = _fields(photo, was, now)
        if good:
            self.filed.append(key[1])
        for column in changed:
            if column in good:
                self.done += 1
            elif photo[column] != was[column]:
                self.stays.append((*key, column))
        for column in ("people_found", "regions_found"):  # what the file said about people by itself, which follows from the rest
            if column in was and photo[column] == now[column]:
                self.con.execute(f"UPDATE photos SET {column} = ? WHERE id = ?", (was[column], key[1]))
                self.photos.add(key[1])

    def made(self, key: tuple) -> bool:
        """Whether an album or event that the action made has only what the action put in it."""
        table, number = key
        for part, column in (("album_photos", "album_id"), ("album_users", "album_id")) if table == "albums" else (("event_photos", "event_id"),):
            there = {(part, *row) for row in self.con.execute(f"SELECT {', '.join(_keys(self.con, part))} FROM {part} WHERE {column} = ?", (number,))}
            if there - {k for k, (_, now) in self.net.items() if now}:
                return False
        return not (table == "albums" and self.con.execute("SELECT 1 FROM comments WHERE album_id = ?", (number,)).fetchone())

    def run(self) -> None:
        self.filed, self.named = [], []  # photos whose files have to be written again, and faces with another name
        by_table = {}
        for key, (was, now) in self.net.items():
            by_table.setdefault(key[0], []).append((key, was, now))
        for line in by_table.get("photos", []):
            self.photo(*line)
        later, made = [], []  # what the action made goes last, when nothing belongs to it any more
        whole = {line[0] for table in ("albums", "events") for line in by_table.get(table, []) if line[1] is None and self.made(line[0])}
        kept = {part: {line[0][1] for line in by_table.get(table, []) if line[1] is None and line[0] not in whole}
                for table, part in (("albums", "album_photos"), ("albums", "album_users"), ("events", "event_photos"))}
        for table in ORDER:
            # What is changed or goes first makes room for what comes back, such as someone's old name. But a comment that
            # comes back is needed by the answers to it.
            for key, was, now in sorted(by_table.get(table, []), key=lambda line: ((line[1] is not None and line[2] is None) != (table == "comments"), line[0][1] or 0)):
                if table == "faces":
                    self.face(key, was, now)
                elif table == "photo_people":
                    self.people_in_photo(key, was, now)
                elif was is None and table == "people":
                    later.append((key, now))
                elif was is None and table in ("albums", "events"):
                    if key in whole:
                        made.append((table, key, was, now))
                    else:
                        self.count(key, False)
                elif was is None and key[1] in kept.get(table, ()):  # it was put in an album or event that stays
                    pass
                else:
                    self.back(table, key, was, now)
            if table == "faces" and self.named:
                self.regroup()
        for line in made:
            self.back(*line)
        for photo_id in self.photos:  # someone with a face in a photo is in it
            self.con.execute("INSERT OR IGNORE INTO photo_people SELECT photo_id, person_id FROM faces WHERE photo_id = ? AND person_id IS NOT NULL", (photo_id,))
        for key, now in later:
            row = self.now_at(key)
            if row and self.as_left("people", now, row):
                self.done += self.con.execute("DELETE FROM people WHERE id = ? AND id NOT IN (SELECT person_id FROM photo_people)"
                                              " AND id NOT IN (SELECT person_id FROM family)", (key[1],)).rowcount
        self.library._drop_unused_people(self.con)
        touched = json.dumps(sorted(self.photos | set(self.filed)))
        if self.photos:
            self.con.execute("UPDATE photos SET unwritten = 1, modified_at = ? WHERE id IN (SELECT value FROM json_each(?))",
                             (time.time(), json.dumps(sorted(self.photos))))
        # The way back that was kept with older changes of these photos would bring this back too.
        self.con.execute("DELETE FROM changes WHERE photo_id IN (SELECT value FROM json_each(?))", (touched,))


def _fields(photo, was: dict, now: dict) -> dict:
    """What to put back of what is in the file of a photo, where it is still as the action left it."""
    return {column: was[column] for column in FIELDS if column in was and photo[column] == now.get(column)}


def put_back_fields(con, library: Library, action_id: int, photo_id: int) -> bool:
    """Undo what an action changed of one photo that is written into its file. Call it inside `Library.change()`, once."""
    rows = con.execute("SELECT * FROM history WHERE photo_id = ? AND action_id = ? AND item = 'photos' ORDER BY id", (photo_id, action_id)).fetchall()
    was, now = fold(con, rows).get(("photos", photo_id), (None, None))
    photo = con.execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone()
    fields = _fields(photo, was, now) if photo and was and now else {}
    if fields:
        library.update(con, photo_id, **{column: json.loads(value) if value and column in ("date", "location") else value for column, value in fields.items()})
        con.execute("DELETE FROM changes WHERE photo_id = ?", (photo_id,))
    return bool(fields)


def undo(con, library: Library, tasks: Tasks, action_id: int, user: dict) -> dict:
    """Undo an action, inside `Library.change()`. Says how much stays because it was changed again since, and which task does
    the rest, if there are many files to write."""
    action = con.execute("SELECT * FROM actions WHERE id = ? AND user_id IS NOT NULL", (action_id,)).fetchone()
    is_owner = user["role"] == "owner"
    if not action or not is_owner and action["user_id"] != user["id"]:
        raise Refused("That is not in the history any more.")
    if not can_undo(action, user):
        raise Refused("That cannot be undone here.")
    if undone(con, [action_id]):
        raise Refused("That was already undone.")
    history.about(action_id)
    for task_id, _ in tasks.unfinished(con, "rename") if is_owner else ():  # its people are not all moved yet
        tasks.settle(con, task_id)
    con.execute("DELETE FROM task_items WHERE state = ? AND task_id IN (SELECT id FROM tasks WHERE action_id = ? AND finished_at IS NULL)",
                (WAITING, action_id))
    con.execute("UPDATE tasks SET stopped = finished_at IS NULL, finished_at = coalesce(finished_at, ?), closed = ? WHERE action_id = ?",
                (time.time(), UNDONE, action_id))
    tree = con.execute("SELECT id FROM tree_imports WHERE action_id = ? AND status = 'approved'", (action_id,)).fetchone()
    if tree and is_owner:  # which only takes back what nobody added to since
        imports.undo(con, tree["id"])
        return {"stays": 0, "task": None}
    work = _Undo(con, library, action)
    if not is_owner and any(key[0] not in WAITS for key in work.net):
        raise Refused("That cannot be undone here.")
    work.run()
    if not is_owner and work.stays:
        raise Refused("The owner has answered this, or you changed it again since.")
    if work.stays and (not work.done or action["kind"] in ANSWERS and any(key[0] not in ("faces", "photo_people", "face_rejects") for key in work.stays)):
        raise Refused("Nothing was undone, because this was changed again since" + _by_whom(con, work.stays[0], work.last, action_id))
    if not work.done:
        raise Refused("This is already as it was before.")
    task = None
    if len(work.filed) == 1:
        put_back_fields(con, library, action_id, work.filed[0])
    elif work.filed:
        task = tasks.add(con, "back", {"action": action_id}, [Item(photo_id) for photo_id in work.filed])
    library._later = library._later or bool(work.photos)
    return {"stays": len(work.stays), "task": task}


def _by_whom(con, key: tuple, last: int, action_id: int) -> str:
    """Which action it was that changed something again, for in a sentence."""
    where, args = ("item = ? AND photo_id = ? AND json_type(after, '$.' || ?) IS NOT NULL", key) if key[0] == "photos" and len(key) > 2 else (
        "item = ? AND row_id = ?", key[:2])
    row = con.execute(f"SELECT kind, {SHOWN_NAME} AS by FROM history JOIN actions ON actions.id = action_id JOIN users ON users.id = user_id"
                      f" WHERE {where} AND history.id > ? AND action_id != ? ORDER BY history.id DESC LIMIT 1", (*args, last, action_id)).fetchone()
    return f", by {row['by']}: “{history.ACTIONS.get(row['kind'], row['kind'])}”. Undo that first." if row else "."


# ---- the list --------------------------------------------------------------

def can_undo(action, user: dict) -> bool:
    if user["role"] != "owner":
        return action["kind"] in USER
    return action["kind"] in (OWNER if action["user_id"] == user["id"] else FINAL)


def _first_kind(con, action_id: int) -> str:
    """The kind of an action, or of what it undid."""
    row = con.execute("SELECT kind, target FROM actions WHERE id = ?", (action_id,)).fetchone()
    about = json.loads(row["target"]).get("about") if row["kind"] in UNDOING else None
    return _first_kind(con, about[0]) if about else row["kind"]


def undone(con, ids: list[int]) -> set[int]:
    """Which of these actions are undone now. An undo that was itself undone does not count."""
    if not ids:
        return set()
    by = {}
    for row in con.execute(f"SELECT id, target FROM actions a WHERE kind IN ({','.join('?' * len(UNDOING))}) AND id > ? AND (EXISTS"
                           " (SELECT 1 FROM history WHERE action_id = a.id) OR EXISTS (SELECT 1 FROM tasks WHERE action_id = a.id AND kind IN ('undo', 'back')))"
                           " ORDER BY id DESC", (*UNDOING, min(ids))):
        if row["id"] not in by:  # the newest are first, so whether this one was undone is known
            for about in json.loads(row["target"]).get("about", []):
                by[about] = row["id"]
    return {i for i in ids if i in by}


def listed(con, user: dict, sees: str, args: list, before: int | None = None, whose: int | None = None) -> dict:
    """What people did, the newest first: the owner sees what everyone did, and others what they did themselves. `sees`
    limits the photos that are shown with it to those that the user may see."""
    whose = whose if user["role"] == "owner" else user["id"]
    shown = [kind for kind in history.ACTIONS if kind not in PRIVATE]
    rows = con.execute(
        f"SELECT a.*, {SHOWN_NAME} AS by FROM actions a JOIN users ON users.id = a.user_id WHERE a.kind IN (SELECT value FROM json_each(?))"
        " AND (? IS NULL OR a.id < ?) AND (? IS NULL OR a.user_id = ?) AND EXISTS (SELECT 1 FROM history WHERE action_id = a.id)"
        " ORDER BY a.id DESC LIMIT ?", (json.dumps(shown), before, before, whose, whose, PAGE + 1)).fetchall()
    more, rows = len(rows) > PAGE, rows[:PAGE]
    gone = undone(con, [row["id"] for row in rows])
    result = []
    for row in rows:
        changes = con.execute("SELECT * FROM history WHERE action_id = ? ORDER BY id LIMIT ?", (row["id"], READ)).fetchall()
        net = fold(con, changes)
        photos = [one[0] for one in con.execute("SELECT DISTINCT photo_id FROM history WHERE action_id = ? AND photo_id IS NOT NULL"
                                                f" AND photo_id IN (SELECT id FROM photos) AND {sees} LIMIT 4", (row["id"], *args))]
        about = json.loads(row["target"]).get("about", []) if row["kind"] in UNDOING else []
        of = con.execute("SELECT kind FROM actions WHERE id = ?", (about[0],)).fetchone() if about else None
        waits = user["role"] == "owner" and row["user_id"] != user["id"] and _waits(con, net)
        lines = Counter(_lines(con, net))
        result.append({"id": row["id"], "at": row["at"], "by": row["by"], "mine": row["user_id"] == user["id"],
                       "what": f"Undid “{history.ACTIONS.get(of['kind'], of['kind'])}”" if of else history.ACTIONS[row["kind"]],
                       "lines": [f"{line} ({count} times)" if count > 1 else line for line, count in lines.most_common(LINES)],
                       "more": max(0, len(lines) - LINES) if len(changes) < READ else 1,
                       "count": con.execute("SELECT count(DISTINCT photo_id) FROM history WHERE action_id = ?", (row["id"],)).fetchone()[0],
                       "photos": photos, "undone": row["id"] in gone, "waits": waits, "can_undo": row["id"] not in gone and can_undo(row, user)})
    return {"actions": result, "more": more, "users": [dict(one) for one in con.execute(
        f"SELECT id, {SHOWN_NAME} AS name FROM users WHERE id IN (SELECT user_id FROM actions) ORDER BY role != 'owner', name")] if user["role"] == "owner" else []}


def _waits(con, net: dict) -> bool:
    """Whether some of what a user asked for still waits for the owner."""
    return any(key[0] in WAITS and now and con.execute(f"SELECT 1 FROM {key[0]} WHERE id = ? AND status = 'pending'", (key[1],)).fetchone()
               for key, (_, now) in net.items())


def _short(text) -> str:
    text = " ".join(str(text or "").split())
    return f"“{text[:80]}{'…' * (len(text) > 80)}”" if text else "nothing"


def _shown(column: str, value) -> str:
    if column in ("date", "born", "died"):
        return dates.label(json.loads(value) if isinstance(value, str) else value) or "no date"
    if column == "location":
        return places.label(json.loads(value) if isinstance(value, str) else value) or "no place"
    return _short(", ".join(json.loads(value)) if column == "links" and isinstance(value, str) else value)


LABELS = {"date": "Date", "source": "Source", "description": "Description", "location": "Place", "born": "Born", "died": "Died", "links": "Links",
          "name": "Name", "details": "Details"}


def _asked(kind: str, value: str | None) -> str:
    """What a user asked for, from its JSON."""
    given = json.loads(value) if value else None
    if kind == "person":
        return f"This is {given}"
    if kind == "age" and isinstance(given, dict):
        return f"The age of {given.get('person')}"
    return f"{LABELS.get(kind, kind)}: {_short(', '.join(given)) if isinstance(given, list) else _shown(kind, given)}"


def _lines(con, net: dict) -> list[str]:
    """In plain words what an action changed. The same line comes once for each time that it happened."""
    lines, faces = [], any(key[0] == "faces" for key in net)

    def name(table: str, number, column: str = "name") -> str:
        row = con.execute(f"SELECT {column} FROM {table} WHERE id = ?", (number,)).fetchone()
        return (row and row[0]) or "someone or something that is gone"

    for (table, *key), (was, now) in net.items():
        old, new = was or {}, now or {}
        line = new or old
        gone = now is None
        if table == "photos" and was and now:
            lines += [f"{LABELS[column]}: {_shown(column, old[column])} → {_shown(column, new.get(column))}" for column in FIELDS if column in old]
        elif table == "faces":
            if was is None:
                lines.append("Drew a face")
            elif "person_id" in old:
                lines.append(f"{old.get('person')} → {new.get('person')}" if old["person_id"] and new.get("person_id") else
                             f"Named {new.get('person')}" if new.get("person_id") else f"Took the name {old.get('person')} off")
            elif "hidden" in old:
                lines.append("Face left out" if new.get("hidden") else "Face brought back")
        elif table == "photo_people" and not faces:
            lines.append(f"{'Took' if gone else 'Added'} {line.get('person')}{' off' if gone else ''}")
        elif table == "face_rejects":
            lines.append(f"{'May be' if gone else 'Not'} {line['name']}")
        elif table == "people":
            if was is None or gone:
                lines.append(f"{'Removed' if gone else 'Added'} {line['name']}")
                continue
            if "name" in old:
                lines.append(f"Name: {old['name']} → {new['name']}")
            lines += [f"{name('people', key[0])}. {LABELS[column]}: {_shown(column, old[column])} → {_shown(column, new.get(column))}"
                      for column in ("born", "died", "description", "links") if column in old]
        elif table == "family" and line["person_id"] < line["other_id"]:
            lines.append(f"{'No longer: ' * gone}{line.get('other')} is {line.get('person')}'s {line['kind']}")
        elif table in ("albums", "events"):
            if was is None or gone:
                lines.append(f"{'Deleted' if gone else 'Made'} {_short(line['name'])}")
            else:
                lines += [f"{LABELS[column]}: {_shown(column, old[column])} → {_shown(column, new.get(column))}" for column in ("name", "details", "date") if column in old]
        elif table in ("album_photos", "event_photos"):
            lines.append(f"{'Photo taken out of' if gone else 'Photo added to'} {_short(line.get('album' if table == 'album_photos' else 'event'))}")
        elif table == "album_users":
            lines.append(f"{_short(line.get('album'))} {'no longer ' * gone}shared with {name('users', line['user_id'], SHOWN_NAME)}")
        elif table == "comments":
            lines.append(_short(line["text"]) if line.get("text") else "A comment")
        elif table == "users":
            lines.append(name("users", key[0], SHOWN_NAME))
        elif table == "tree_imports" and line.get("file"):
            lines.append(line["file"])
        elif table in WAITS and table != "tree_imports" and was is None:
            if table == "person_changes":
                about = f"{line['person']} is {line['other']}" if line["kind"] == "combine" else f"{line['other']} and {line['person']} are related" if line["kind"] == "family" else None
                lines.append(about or f"{line['person']}. {_asked(line['kind'], line['value'])}")
            elif table == "suggestions":
                lines.append(_asked(line["kind"], line["value"]))
            elif table == "album_changes":
                lines.append(f"{_short(line.get('album'))}: " + {"add": "a photo added", "remove": "a photo taken out", "delete": "deleted"}.get(
                    line["kind"], f"new {line['kind']}"))
            else:
                lines.append(_short(json.loads(line["value"]).get("name") or line.get("event")))
        elif table in WAITS and "status" in new and new["status"] in ("approved", "declined"):
            lines.append("Approved" if new["status"] == "approved" else "Ignored")
    return lines
