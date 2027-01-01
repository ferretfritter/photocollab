"""Who did what and when, with how everything was before, so that there can be a history and undo for all of it.

`actions` has a line for everything a person asked for and for every change the app made by itself, which has no user.
`history` has what each action changed, one line for each row of the database: its values before and after. The database
writes `history` itself, with triggers, so no change made in `Database.write()` can be forgotten. `keeping` says whose action it is.
"""
import json
import time
from contextlib import contextmanager
from contextvars import ContextVar

SCHEMA = """
CREATE TABLE IF NOT EXISTS actions (
  id INTEGER PRIMARY KEY, at REAL NOT NULL, user_id INTEGER, kind TEXT NOT NULL, target TEXT NOT NULL DEFAULT '{}');
CREATE INDEX IF NOT EXISTS actions_user ON actions (user_id, at);
CREATE TABLE IF NOT EXISTS history (
  id INTEGER PRIMARY KEY, action_id INTEGER, at REAL NOT NULL, item TEXT NOT NULL, row_id INTEGER, photo_id INTEGER,
  change TEXT NOT NULL, before TEXT, after TEXT);
CREATE INDEX IF NOT EXISTS history_action ON history (action_id);
CREATE INDEX IF NOT EXISTS history_photo ON history (photo_id) WHERE photo_id IS NOT NULL;
"""

# What people can do, by the name of the function in main.py. These names are kept in the database: do not change them.
ACTIONS = {
    "setup": "Set up PhotoCollab", "login": "Signed in", "logout": "Signed out", "change_password": "Changed their password",
    "change_profile": "Changed their profile", "set_picture": "Set their picture", "remove_picture": "Removed their picture",
    "add_user": "Added a user", "change_user": "Changed a user", "delete_user": "Deleted a user",
    "forgot_password": "Asked for a new password without signing in", "make_reset_link": "Made a link to set a new password",
    "ignore_reset": "Ignored that someone asked for a new password", "reset_password": "Set a new password with a link",
    "suggest": "Changed something about a photo", "withdraw": "Took back a change to a photo",
    "add_comment": "Wrote a comment", "edit_comment": "Edited their comment", "delete_comment": "Deleted a comment",
    "decide": "Approved or ignored a change", "approve_all": "Approved the changes to a photo",
    "change_photos": "Changed photos", "change_many": "Changed many photos", "undo": "Undid a change", "undo_action": "Undid something in the history",
    "tend_task": "Undid, stopped, tried again or closed a change of many photos",
    "delete_photos": "Deleted photos", "restore_photos": "Restored photos", "erase_photos": "Deleted photos for good",
    "download": "Downloaded a photo", "download_many": "Downloaded several files",
    "name_face": "Named a face", "unname_face": "Took the name off a face", "reject_name": "Said who a face is not",
    "unreject_name": "Took back who a face is not", "clear_guesses": "Cleared the suggested names",
    "suggest_again": "Let names be suggested again", "hide_face": "Left a face without a name", "show_faces": "Brought back faces",
    "remove_face": "Removed a face", "forget_face": "Took back a drawn face", "add_face": "Drew a face",
    "recognize_face": "Had a drawn face looked at", "find_more_faces": "Looked for more faces in a photo",
    "rename_person": "Renamed a person", "edit_person": "Changed what is known about a person",
    "combine_people": "Combined two entries for the same person", "set_birth_date": "Set a birth date", "set_death_date": "Set a death date",
    "set_family": "Set someone's family", "set_details": "Set someone's details",
    "import_tree": "Imported a family tree", "decide_import": "Approved or ignored a family tree", "undo_import": "Took back an imported family tree",
    "add_album": "Made an album", "change_album": "Changed an album", "delete_album": "Deleted an album",
    "withdraw_album": "Took back changes to an album", "decide_album": "Approved or ignored changes to an album",
    "withdraw_person": "Took back a change to a person", "decide_person": "Approved or ignored a change to a person",
    "start_chat": "Started a conversation", "send_message": "Sent a message", "delete_message": "Took back a message",
    "change_chat": "Changed a group conversation", "leave_chat": "Left a group conversation",
    "add_event": "Made an event", "change_event": "Changed an event", "delete_event": "Deleted an event",
    "withdraw_event": "Took back changes to an event", "decide_event": "Approved or ignored changes to an event",
    "event_done": "Answered a possible event", "event_again": "Took back the answer to a possible event",
    "find_location": "Asked Claude where a photo was taken", "ask_claude": "Asked Claude about a photo", "scan": "Looked for new photos", "retry": "Tried failed files again"}
# These requests only work something out or remember what was read, and change nothing for others.
QUESTIONS = {"would_be", "find_address", "comments_seen", "read_messages", "look_at_reset", "test_mail", "open_tree", "plan_import", "prepare_download", "still_here"}
# What the app does by itself.
BY_ITSELF = {"import": "Copied or moved in photos and read their files", "faces": "Found and recognized faces", "app": "Something else"}

# The tables whose changes are kept, with the columns that are not: those that follow from others, and technical ones.
KEPT = {"users": {"created_at"}, "people": set(), "photo_people": set(), "family": set(), "albums": {"created_at"},
        "album_photos": set(), "album_users": set(), "suggestions": set(), "album_changes": set(), "person_changes": set(), "tree_imports": {"action_id"}, "comments": {"edited_at"}, "deleted": set(),
        "face_rejects": set(), "event_answers": set(), "events": {"created_at"}, "event_photos": set(), "event_changes": set(),
        "chats": {"created_at"}, "chat_users": {"read_id"}, "chat_messages": {"at"},
        "photos": {"sha256", "name", "width", "height", "date_label", "taken", "year", "added_at", "modified_at", "location_label",
                   "location_checked", "unwritten", "replacing", "moved", "seconds"},
        "faces": {"score", "look", "turn", "unseen"}}
# The others: who is signed in, pictures of users, what the jobs have done, and what is only there for a while.
NOT_KEPT = {"sessions", "reset_links", "reset_asked", "user_pictures", "seen_files", "erased", "changes", "tasks", "task_items", "face_scans", "contents", "errors",
            "locations_found", "questions", "comment_reads", "visits", "looks", "actions", "history"}
# Only that it changed. What people write to each other is only for them, so the record says who wrote and when.
SECRET = {("users", "password"), ("chat_messages", "text"), ("chats", "name")}
# Groups of faces are made and joined all the time, so that alone is only kept when a person does it.
APP_SKIPS = {"faces": {"group_id", "fixed"}}
# Numbers whose name is kept too, because it may be gone or changed when someone looks back.
NAMED = {"person_id": ("person", "people"), "other_id": ("other", "people"), "album_id": ("album", "albums"), "event_id": ("event", "events")}


def _triggers(con, table: str) -> dict[str, str]:
    """The triggers that keep the changes of one table."""
    there = [row["name"] for row in con.execute(f"PRAGMA table_info({table})")]
    columns = [column for column in there if column not in KEPT[table]]
    names = {column: name for column, name in NAMED.items() if column in there and not (table == "event_answers")}
    changed = {column: f"OLD.{column} IS NOT NEW.{column}" for column in columns if column != "id"}

    def value(row: str, column: str) -> str:
        return "'(hidden)'" if (table, column) in SECRET else f"{row}.{column}"

    def name(row: str, column: str) -> str:
        return f"(SELECT name FROM {names[column][1]} WHERE id = {row}.{column})"

    def whole(row: str) -> str:
        parts = [f"'{column}', {value(row, column)}" for column in columns]
        return f"json_object({', '.join(parts + [f"'{names[column][0]}', {name(row, column)}" for column in names])})"

    def different(row: str) -> str:
        parts = [f"SELECT '{column}' AS k, {value(row, column)} AS v WHERE {test}" for column, test in changed.items()]
        parts += [f"SELECT '{names[column][0]}', {name(row, column)} WHERE {changed[column]}" for column in names]
        return f"(SELECT json_group_object(k, v) FROM ({' UNION ALL '.join(parts)}))"

    def keep(change: str, row: str, before: str, after: str) -> str:
        number = f"{row}.id" if "id" in there else "NULL"
        photo = (f"{row}.id" if table == "photos" else f"{row}.photo_id" if "photo_id" in there else
                 f"(SELECT photo_id FROM faces WHERE id = {row}.face_id)" if table == "face_rejects" else "NULL")
        return (" BEGIN INSERT INTO history (action_id, at, item, row_id, photo_id, change, before, after) VALUES ("
                "(SELECT action_id FROM acting), (julianday('now') - 2440587.5) * 86400,"
                f" '{table}', {number}, {photo}, '{change}', {before}, {after}); END")

    always = [test for column, test in changed.items() if column not in APP_SKIPS.get(table, ())]
    when = " OR ".join(always)
    if len(always) < len(changed):
        when += f" OR (SELECT action_id FROM acting) IS NOT NULL AND ({' OR '.join(changed.values())})"
    # A row with a number is found again by it, so only what changed is needed. Others are kept whole.
    before, after = (different("OLD"), different("NEW")) if "id" in there else (whole("OLD"), whole("NEW"))
    return {f"keep_{table}_added": f"AFTER INSERT ON main.{table}{keep('added', 'NEW', 'NULL', whole('NEW'))}",
            f"keep_{table}_changed": f"AFTER UPDATE OF {', '.join(changed)} ON main.{table} WHEN {when}{keep('changed', 'NEW', before, after)}",
            f"keep_{table}_removed": f"AFTER DELETE ON main.{table}{keep('removed', 'OLD', whole('OLD'), 'NULL')}"}


def triggers(con) -> str:
    """What `Database.write()` has to do with each new connection, for the tables as they are now. The triggers are only
    there for that connection, so that the many connections that only read are not slowed down by them."""
    made = [f"CREATE TEMP TRIGGER {name} {trigger};" for table in KEPT for name, trigger in _triggers(con, table).items()]
    return "\n".join(["PRAGMA recursive_triggers = ON;",  # so that they also see rows that are replaced
                      "PRAGMA temp_store = MEMORY;",
                      "CREATE TEMP TABLE acting (action_id INTEGER);",  # the action that is being done, for the triggers
                      "INSERT INTO acting VALUES (NULL);", *made])


# ---- whose action it is --------------------------------------------------

class Action:
    """Something a person asked for. All database changes for one request belong to one action."""

    def __init__(self, kind: str, target: dict | None = None, id: int | None = None):
        self.kind, self.target, self.id = kind, dict(target or {}), id
        self.at, self.user_id = time.time(), None
        self.follows = id is not None  # it was kept before, and this is the rest of its work


_doing: ContextVar[Action | str | None] = ContextVar("doing", default=None)  # an action, or what the app does by itself


def start(action: Action | None) -> None:
    _doing.set(action)


def by(user_id: int) -> None:
    """Say who asked for the action."""
    if isinstance(action := _doing.get(), Action):
        action.user_id = user_id


def about(action_id: int | None) -> None:
    """Say which earlier action this one is about, such as the one it undoes."""
    action = _doing.get()
    if action_id and isinstance(action, Action) and not action.follows and action_id not in action.target.setdefault("about", []):
        action.target["about"].append(action_id)


def concerns(**more) -> None:
    """Add to what the action is about. Asking for a new password has no user, because anyone can type a name."""
    if isinstance(action := _doing.get(), Action):
        action.target |= more


@contextmanager
def by_app(kind: str):
    """What changes in here, the app does by itself, also when a person asked for something else just before."""
    token = _doing.set(kind)
    try:
        yield
    finally:
        _doing.reset(token)


@contextmanager
def rest_of(action_id: int | None):
    """What changes in here belongs to an action that a person asked for earlier."""
    token = _doing.set(Action("", id=action_id) if action_id else "app")
    try:
        yield
    finally:
        _doing.reset(token)


@contextmanager
def keeping(con):
    """Keep what is changed in here, inside a transaction. An action is also kept if it changed nothing."""
    action = _doing.get()
    if not isinstance(action, Action):
        yield
        _keep_own(con, action or "app")
        return
    number = action.id or _next(con)
    con.execute("UPDATE acting SET action_id = ?", (number,))
    yield
    if not action.follows:  # again for each transaction, as more may be known about it
        con.execute("INSERT OR REPLACE INTO actions VALUES (?, ?, ?, ?, ?)",
                    (number, action.at, action.user_id, action.kind, json.dumps(action.target)))


def kept(con) -> None:
    """The transaction is in the database, so the next one of the same request can go on with its action."""
    action = _doing.get()
    if isinstance(action, Action) and not action.id:
        action.id = con.execute("SELECT max(id) FROM actions").fetchone()[0]


def _next(con) -> int:
    return con.execute("SELECT coalesce(max(id), 0) + 1 FROM actions").fetchone()[0]


def _keep_own(con, kind: str) -> None:
    """Make an action of what changed without a person. Usually that is nothing, and then nothing is written."""
    if con.execute("SELECT 1 FROM history WHERE action_id IS NULL LIMIT 1").fetchone():
        number = _next(con)
        con.execute("INSERT INTO actions (id, at, kind) VALUES (?, ?, ?)", (number, time.time(), kind))
        con.execute("UPDATE history SET action_id = ? WHERE action_id IS NULL", (number,))


def forget_user(con, user_id: int) -> None:
    """After a user was deleted, keep who did what and when, but not the details that only they and the owner saw."""
    con.execute("UPDATE history SET before = json_remove(before, '$.email', '$.middle_name'),"
                " after = json_remove(after, '$.email', '$.middle_name') WHERE item = 'users' AND row_id = ?", (user_id,))


def forget_comments(con, user_id: int) -> None:
    """After all comments of a user were deleted for good, keep where and when they wrote, but not the words."""
    con.execute("UPDATE history SET before = json_remove(before, '$.text'), after = json_remove(after, '$.text')"
                " WHERE item = 'comments' AND row_id IN (SELECT row_id FROM history WHERE item = 'comments'"
                " AND ? IN (json_extract(before, '$.user_id'), json_extract(after, '$.user_id')))", (user_id,))


def forget_photo(con, photo_id: int) -> None:
    """After a photo was deleted for good, keep who did what to it and when, but not what was known about it."""
    con.execute("UPDATE history SET before = CASE WHEN item = 'photos' AND change = 'removed'"
                " THEN json_object('path', json_extract(before, '$.path'), 'original', json_extract(before, '$.original')) END,"
                " after = NULL WHERE photo_id = ?", (photo_id,))
