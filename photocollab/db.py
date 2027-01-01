"""SQLite storage. Every change happens inside `Database.write()`, except what is only for the owner's statistics."""
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

from . import activity, history, problems

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE COLLATE NOCASE,
  role TEXT NOT NULL CHECK (role IN ('owner', 'relative')),
  password TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, created_at REAL NOT NULL,
  first_name TEXT NOT NULL DEFAULT '', middle_name TEXT NOT NULL DEFAULT '', last_name TEXT NOT NULL DEFAULT '',
  email TEXT NOT NULL DEFAULT '', picture TEXT,
  can_suggest INTEGER NOT NULL DEFAULT 1, can_comment INTEGER NOT NULL DEFAULT 1,
  can_make_albums INTEGER NOT NULL DEFAULT 1, all_photos INTEGER NOT NULL DEFAULT 0, can_family INTEGER NOT NULL DEFAULT 1,
  renew_password INTEGER NOT NULL DEFAULT 0, -- whether they have to choose a new one at their next sign-in
  deleted REAL); -- when the owner deleted them; see profiles.delete
CREATE TABLE IF NOT EXISTS user_pictures (
  user_id INTEGER PRIMARY KEY REFERENCES users ON DELETE CASCADE, image BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (
  token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE, expires_at REAL NOT NULL);
-- Links to set a new password, and who waits for the owner to give them one; see resets.py.
CREATE TABLE IF NOT EXISTS reset_links (
  token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE, expires_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS reset_asked (user_id INTEGER PRIMARY KEY REFERENCES users ON DELETE CASCADE, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS photos (
  id INTEGER PRIMARY KEY, sha256 TEXT NOT NULL UNIQUE, original TEXT NOT NULL,
  path TEXT NOT NULL UNIQUE, name TEXT NOT NULL, width INTEGER NOT NULL, height INTEGER NOT NULL,
  date TEXT, date_label TEXT NOT NULL DEFAULT '', taken TEXT, year INTEGER,
  source TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
  added_at REAL NOT NULL, modified_at REAL NOT NULL,
  location TEXT, location_label TEXT NOT NULL DEFAULT '', location_checked INTEGER NOT NULL DEFAULT 0,
  people_found TEXT, regions_found TEXT, unwritten INTEGER NOT NULL DEFAULT 0, replacing INTEGER NOT NULL DEFAULT 0,
  moved INTEGER NOT NULL DEFAULT 0); -- from the import folder, so there is no original anywhere else; see inbox.py
CREATE INDEX IF NOT EXISTS photos_taken ON photos (taken);
CREATE INDEX IF NOT EXISTS photos_year ON photos (year);
-- Photos the owner deleted, which can still be restored.
CREATE TABLE IF NOT EXISTS deleted (photo_id INTEGER PRIMARY KEY REFERENCES photos ON DELETE CASCADE, at REAL NOT NULL);
-- Photos deleted for good, so that their originals are not copied in again. Their numbers are not used again either,
-- because browsers keep pictures by number.
CREATE TABLE IF NOT EXISTS erased (sha256 TEXT PRIMARY KEY, photo_id INTEGER NOT NULL, face_id INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS seen_files (
  original TEXT PRIMARY KEY, size INTEGER NOT NULL, mtime REAL NOT NULL, problem TEXT);
CREATE TABLE IF NOT EXISTS people (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE, born TEXT, died TEXT,
  description TEXT NOT NULL DEFAULT '', links TEXT NOT NULL DEFAULT '[]');
CREATE TABLE IF NOT EXISTS photo_people (
  photo_id INTEGER NOT NULL REFERENCES photos ON DELETE CASCADE,
  person_id INTEGER NOT NULL REFERENCES people ON DELETE CASCADE, PRIMARY KEY (photo_id, person_id));
CREATE INDEX IF NOT EXISTS photo_people_person ON photo_people (person_id);
-- What `other_id` is to `person_id`, such as a parent. Each is kept both ways; see relatives.py.
CREATE TABLE IF NOT EXISTS family (
  person_id INTEGER NOT NULL REFERENCES people ON DELETE CASCADE, other_id INTEGER NOT NULL REFERENCES people ON DELETE CASCADE,
  kind TEXT NOT NULL, PRIMARY KEY (person_id, other_id)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS family_other ON family (other_id);
-- An album with a `user_id` was made by that user. It never gives anyone a photo that is not shared with them.
CREATE TABLE IF NOT EXISTS albums (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL COLLATE NOCASE, created_at REAL NOT NULL, details TEXT NOT NULL DEFAULT '',
  user_id INTEGER REFERENCES users);
CREATE TABLE IF NOT EXISTS album_photos (
  album_id INTEGER NOT NULL REFERENCES albums ON DELETE CASCADE,
  photo_id INTEGER NOT NULL REFERENCES photos ON DELETE CASCADE, PRIMARY KEY (album_id, photo_id));
CREATE INDEX IF NOT EXISTS album_photos_photo ON album_photos (photo_id);
CREATE TABLE IF NOT EXISTS album_users (
  album_id INTEGER NOT NULL REFERENCES albums ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE, PRIMARY KEY (album_id, user_id));
CREATE TABLE IF NOT EXISTS suggestions (
  id INTEGER PRIMARY KEY, photo_id INTEGER NOT NULL REFERENCES photos ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users, kind TEXT NOT NULL,
  value TEXT NOT NULL, status TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'declined', 'note')),
  created_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS suggestions_photo ON suggestions (photo_id, status);
-- What the maker of an album changed in it after making it, which waits for the owner; see review.py. The kinds are name,
-- details, add and remove (a photo), and delete.
CREATE TABLE IF NOT EXISTS album_changes (
  id INTEGER PRIMARY KEY, album_id INTEGER NOT NULL REFERENCES albums ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users, kind TEXT NOT NULL,
  photo_id INTEGER REFERENCES photos ON DELETE CASCADE, value TEXT, status TEXT NOT NULL DEFAULT 'pending',
  created_at REAL NOT NULL, answered_at REAL);
CREATE INDEX IF NOT EXISTS album_changes_album ON album_changes (album_id, status);
-- Photos that people put together as one event, for the timeline; see timeline.py. An event with a `user_id` was made by that
-- user. What users change waits in `event_changes`, one line for each user and event with all of it. Without an `event_id`
-- it is a new event. `value` is what the user asked, and `saved` what the owner approved.
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, details TEXT NOT NULL DEFAULT '', date TEXT, user_id INTEGER REFERENCES users,
  created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS event_photos (
  event_id INTEGER NOT NULL REFERENCES events ON DELETE CASCADE,
  photo_id INTEGER NOT NULL REFERENCES photos ON DELETE CASCADE, PRIMARY KEY (event_id, photo_id));
CREATE INDEX IF NOT EXISTS event_photos_photo ON event_photos (photo_id);
CREATE TABLE IF NOT EXISTS event_changes (
  id INTEGER PRIMARY KEY AUTOINCREMENT, event_id INTEGER REFERENCES events ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users, value TEXT NOT NULL, saved TEXT, status TEXT NOT NULL DEFAULT 'pending',
  created_at REAL NOT NULL, answered_at REAL);
CREATE INDEX IF NOT EXISTS event_changes_status ON event_changes (status, user_id);
CREATE INDEX IF NOT EXISTS event_changes_event ON event_changes (event_id);
-- What users changed about a person, which waits for the owner; see review.py. The kinds are born, died, description, links,
-- family: what `other` is to the person, or null if they are not related, and combine: the person is the same as `other`, who
-- stays, with the dates to take over from the person. People are kept by name, as the owner may not have approved yet that
-- someone exists. `value` is what is saved in the end, and `asked` what the user entered.
CREATE TABLE IF NOT EXISTS person_changes (
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users, person TEXT NOT NULL COLLATE NOCASE, kind TEXT NOT NULL,
  other TEXT COLLATE NOCASE, value TEXT NOT NULL, asked TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
  created_at REAL NOT NULL, answered_at REAL);
CREATE INDEX IF NOT EXISTS person_changes_status ON person_changes (status, user_id);
CREATE INDEX IF NOT EXISTS person_changes_person ON person_changes (person, kind);
-- Family trees that were read from files, with how much each brought in; see imports.py. The status is pending, approved,
-- declined or undone, and `action_id` the action that saved it.
CREATE TABLE IF NOT EXISTS tree_imports (
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users, file TEXT NOT NULL, people INTEGER NOT NULL,
  links INTEGER NOT NULL, dates INTEGER NOT NULL, status TEXT NOT NULL, created_at REAL NOT NULL, answered_at REAL, action_id INTEGER);
-- What people say to each other about a photo or an album; see comments.py. No number is used twice, so that `last` in
-- `comment_reads`, the newest comment that a user has seen there, stays right after one is deleted.
CREATE TABLE IF NOT EXISTS comments (
  id INTEGER PRIMARY KEY AUTOINCREMENT, photo_id INTEGER REFERENCES photos ON DELETE CASCADE,
  album_id INTEGER REFERENCES albums ON DELETE CASCADE, user_id INTEGER NOT NULL REFERENCES users, text TEXT NOT NULL,
  created_at REAL NOT NULL, reply_to INTEGER REFERENCES comments ON DELETE SET NULL,
  CHECK ((photo_id IS NULL) != (album_id IS NULL)));
CREATE INDEX IF NOT EXISTS comments_photo ON comments (photo_id);
CREATE INDEX IF NOT EXISTS comments_album ON comments (album_id);
CREATE INDEX IF NOT EXISTS comments_reply ON comments (reply_to);
CREATE TABLE IF NOT EXISTS comment_reads (
  user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE, place TEXT NOT NULL, place_id INTEGER NOT NULL,
  last INTEGER NOT NULL, PRIMARY KEY (user_id, place, place_id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS changes (
  id INTEGER PRIMARY KEY, photo_id INTEGER NOT NULL REFERENCES photos ON DELETE CASCADE,
  before TEXT NOT NULL, created_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS changes_photo ON changes (photo_id);
-- Work on many photos that the owner asked for, and each photo of it; see tasks.py.
CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, what TEXT NOT NULL, created_at REAL NOT NULL, finished_at REAL,
  stopped INTEGER NOT NULL DEFAULT 0, closed INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS task_items (
  task_id INTEGER NOT NULL REFERENCES tasks ON DELETE CASCADE, position INTEGER NOT NULL, photo_id INTEGER NOT NULL,
  ref INTEGER, value TEXT, state INTEGER NOT NULL DEFAULT 0, change_id INTEGER, problem TEXT,
  PRIMARY KEY (task_id, position)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS task_items_state ON task_items (task_id, state, position);
-- Where Claude thinks a photo was taken, kept so that looking at it again costs nothing; see locate.py.
CREATE TABLE IF NOT EXISTS locations_found (
  photo_id INTEGER PRIMARY KEY REFERENCES photos ON DELETE CASCADE, answer TEXT NOT NULL, found_at REAL NOT NULL);
-- What the owner asked Claude about a photo, with the answers; see questions.py.
CREATE TABLE IF NOT EXISTS questions (
  id INTEGER PRIMARY KEY, photo_id INTEGER NOT NULL REFERENCES photos ON DELETE CASCADE, question TEXT NOT NULL,
  answer TEXT NOT NULL, at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS questions_photo ON questions (photo_id);
CREATE TABLE IF NOT EXISTS face_scans (
  photo_id INTEGER PRIMARY KEY REFERENCES photos ON DELETE CASCADE, problem TEXT);
CREATE TABLE IF NOT EXISTS contents (
  photo_id INTEGER PRIMARY KEY REFERENCES photos ON DELETE CASCADE, model TEXT NOT NULL, look BLOB, problem TEXT);
-- Pairs of photos that the owner has seen together among the possible events that the app found, the lower number first.
CREATE TABLE IF NOT EXISTS event_answers (
  photo_id INTEGER NOT NULL REFERENCES photos ON DELETE CASCADE, other_id INTEGER NOT NULL REFERENCES photos ON DELETE CASCADE,
  PRIMARY KEY (photo_id, other_id)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS event_answers_other ON event_answers (other_id);
CREATE TABLE IF NOT EXISTS faces (
  id INTEGER PRIMARY KEY, photo_id INTEGER NOT NULL REFERENCES photos ON DELETE CASCADE, group_id INTEGER NOT NULL,
  person_id INTEGER REFERENCES people ON DELETE SET NULL, x REAL NOT NULL, y REAL NOT NULL, w REAL NOT NULL, h REAL NOT NULL,
  score REAL NOT NULL, look BLOB NOT NULL, turn INTEGER NOT NULL DEFAULT 0,
  hidden INTEGER NOT NULL DEFAULT 0, fixed INTEGER NOT NULL DEFAULT 0,
  unseen INTEGER NOT NULL DEFAULT 0, -- `unseen` faces were drawn and still have to be looked at
  quiet INTEGER NOT NULL DEFAULT 0); -- the owner cleared the suggested names, so none is suggested for `quiet` faces
-- Whose face it is not. `everyone` says that this was answered for all faces of the group at once.
CREATE TABLE IF NOT EXISTS face_rejects (
  face_id INTEGER NOT NULL REFERENCES faces ON DELETE CASCADE, name TEXT NOT NULL COLLATE NOCASE,
  everyone INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (face_id, name));
CREATE INDEX IF NOT EXISTS faces_photo ON faces (photo_id);
CREATE INDEX IF NOT EXISTS faces_group ON faces (group_id);
CREATE INDEX IF NOT EXISTS faces_person ON faces (person_id);
-- A conversation between users; see chats.py. `pair` has the numbers of the two people if it is not a group, so that they have only one.
CREATE TABLE IF NOT EXISTS chats (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL DEFAULT '', pair TEXT UNIQUE, created_at REAL NOT NULL);
-- Who is in it. They see the messages after `since_id`, and have read those up to `read_id`.
CREATE TABLE IF NOT EXISTS chat_users (
  chat_id INTEGER NOT NULL REFERENCES chats ON DELETE CASCADE, user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE,
  since_id INTEGER NOT NULL DEFAULT 0, read_id INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (chat_id, user_id)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS chat_users_user ON chat_users (user_id);
-- No number is used twice, because what someone has read is kept by number.
CREATE TABLE IF NOT EXISTS chat_messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER NOT NULL REFERENCES chats ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users, text TEXT NOT NULL, at REAL NOT NULL, reply_to INTEGER);
CREATE INDEX IF NOT EXISTS chat_messages_chat ON chat_messages (chat_id, id);
"""
# Columns added to tables that older versions already made.
ADDED = {"users": {**dict.fromkeys(("first_name", "middle_name", "last_name", "email"), "TEXT NOT NULL DEFAULT ''"),
                   "picture": "TEXT",  # changes with each new picture, so that browsers fetch it
                   **dict.fromkeys(("can_suggest", "can_comment", "can_make_albums", "can_family"), "INTEGER NOT NULL DEFAULT 1"),
                   "all_photos": "INTEGER NOT NULL DEFAULT 0",  # sees every photo, not only those in shared albums
                   "renew_password": "INTEGER NOT NULL DEFAULT 0",
                   "deleted": "REAL",
                   "layout": "TEXT NOT NULL DEFAULT 'right'"},  # where a photo's details are: right or below
         "suggestions": {"face_id": "INTEGER REFERENCES faces ON DELETE SET NULL",
                         "everywhere": "INTEGER NOT NULL DEFAULT 0",
                         "asked": "TEXT", "answered_at": "REAL"},  # what the user entered, and when the owner decided
         "albums": {"details": "TEXT NOT NULL DEFAULT ''"},
         "faces": dict.fromkeys(("unseen", "quiet"), "INTEGER NOT NULL DEFAULT 0"),
         **dict.fromkeys(("changes", "tasks"), {"action_id": "INTEGER"}),  # see history.py
         "comments": {"edited_at": "REAL"},
         "person_changes": {"import_id": "INTEGER REFERENCES tree_imports"},  # the file it came from; see imports.py
         "task_items": {"details": "TEXT", "failed_at": "REAL"},  # the error itself, and when it happened
         "people": {"born": "TEXT", "died": "TEXT", "description": "TEXT NOT NULL DEFAULT ''", "links": "TEXT NOT NULL DEFAULT '[]'"},
         "photos": {"location": "TEXT", "location_label": "TEXT NOT NULL DEFAULT ''",
                    "location_checked": "INTEGER NOT NULL DEFAULT 0", "people_found": "TEXT", "regions_found": "TEXT",
                    "unwritten": "INTEGER NOT NULL DEFAULT 0",
                    "replacing": "INTEGER NOT NULL DEFAULT 0", "moved": "INTEGER NOT NULL DEFAULT 0",
                    "seconds": "REAL"}}  # how long a video takes, and nothing for a photo; see videos.py


class Database:
    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.RLock()
        self.version, self.remembered = 0, {}  # goes up with each change, and what was worked out; see `remember`
        with self.read() as con:
            con.execute("PRAGMA journal_mode = WAL")
            con.executescript(SCHEMA + problems.SCHEMA + history.SCHEMA + activity.SCHEMA)
            self._migrate(con)
            self.triggers = history.triggers(con)

    @staticmethod
    def _migrate(con) -> None:
        """Bring a database made by an earlier version up to date."""
        con.execute("PRAGMA foreign_keys = OFF")  # or replacing the table of albums would empty them
        con.execute("BEGIN IMMEDIATE")
        try:
            boxes = False
            for table, added in ADDED.items():
                there = {row["name"] for row in con.execute(f"PRAGMA table_info({table})")}
                for column, kind in added.items():
                    if column not in there:
                        con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
                        if column == "regions_found":  # `DetailsWriter` writes the boxes of the faces named so far
                            boxes = True
            made = con.execute("SELECT sql FROM sqlite_master WHERE name = 'suggestions'").fetchone()["sql"]
            limit = " CHECK (kind IN ('date', 'person', 'comment'))"  # it kept out new kinds of suggestions
            if limit in made:
                con.execute(made.replace(limit, "").replace("suggestions", "suggestions_new", 1))
                con.execute("INSERT INTO suggestions_new SELECT * FROM suggestions")
                con.execute("DROP TABLE suggestions")
                con.execute("ALTER TABLE suggestions_new RENAME TO suggestions")
                con.execute("CREATE INDEX suggestions_photo ON suggestions (photo_id, status)")
            # Comments used to be suggestions. What the owner had not seen yet is still new, and everything else was read.
            con.execute("INSERT INTO comments (photo_id, user_id, text, created_at) SELECT photo_id, user_id, json_extract(value, '$'),"
                        " created_at FROM suggestions WHERE kind = 'comment' ORDER BY id")
            con.execute("INSERT OR IGNORE INTO comment_reads SELECT users.id, 'photo', photo_id, max(comments.id) FROM comments, users"
                        " WHERE photo_id IN (SELECT photo_id FROM suggestions WHERE kind = 'comment') AND (role != 'owner' OR photo_id"
                        " NOT IN (SELECT photo_id FROM suggestions WHERE kind = 'comment' AND status = 'pending'))"
                        " GROUP BY users.id, photo_id")
            con.execute("DELETE FROM suggestions WHERE kind = 'comment'")
            made = con.execute("SELECT sql FROM sqlite_master WHERE name = 'albums'").fetchone()["sql"]
            if "UNIQUE" in made:  # two users may each have an album with the same name
                con.execute("CREATE TABLE albums_new (id INTEGER PRIMARY KEY, name TEXT NOT NULL COLLATE NOCASE,"
                            " created_at REAL NOT NULL, details TEXT NOT NULL DEFAULT '', user_id INTEGER REFERENCES users)")
                con.execute("INSERT INTO albums_new (id, name, created_at, details) SELECT id, name, created_at, details FROM albums")
                con.execute("DROP TABLE albums")
                con.execute("ALTER TABLE albums_new RENAME TO albums")
            con.execute("CREATE UNIQUE INDEX IF NOT EXISTS albums_name ON albums (ifnull(user_id, 0), name)")
            if boxes:
                con.execute("UPDATE photos SET unwritten = 1 WHERE id IN"
                            " (SELECT photo_id FROM faces WHERE person_id IS NOT NULL AND NOT hidden)")
            con.execute("CREATE INDEX IF NOT EXISTS photos_location ON photos (location_label)")
            con.execute("CREATE INDEX IF NOT EXISTS person_changes_import ON person_changes (import_id) WHERE import_id IS NOT NULL")
            con.execute("CREATE INDEX IF NOT EXISTS photos_unwritten ON photos (unwritten) WHERE unwritten")
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.path, timeout=30, isolation_level=None, check_same_thread=False)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        return con

    @contextmanager
    def read(self):
        con = self._connect()
        try:
            yield con
        finally:
            con.close()

    def remember(self, con, what: tuple, work_out):
        """What `work_out` returns, which is only done again after something in the database changed. For what takes long
        and is asked for at every step. `what` names it, with everything it depends on besides the database. Do not
        change what this returns."""
        # A user's own changes that still wait are only there for their connection, and so are those of a `write`.
        own = con.in_transaction or con.execute("SELECT 1 FROM temp.sqlite_master WHERE name IN ('faces', 'people', 'photo_people')").fetchone()
        if own:
            return work_out()
        version = self.version  # from before, so that a change that is made meanwhile is not missed
        known = self.remembered.get(what)
        if not known or known[0] != version:
            known = self.remembered[what] = version, work_out()
        return known[1]

    @contextmanager
    def note(self):
        """For writing down that someone is here, which happens all the time. It is quicker than `write`, is no part of the
        history, and leaves what `remember` knows, as nothing that it is worked out from may be changed in here."""
        with self.lock, self.read() as con:
            con.execute("BEGIN IMMEDIATE")
            try:
                yield con
                con.execute("COMMIT")
            except BaseException:
                con.execute("ROLLBACK")
                raise

    @contextmanager
    def write(self):
        """One writer at a time, so that filenames are chosen and used together. What changes is kept in the history,
        with the person whose request this is; see history.py."""
        with self.lock:
            con = self._connect()
            try:
                con.executescript(self.triggers)
                con.execute("BEGIN IMMEDIATE")
                with history.keeping(con):
                    yield con
                con.execute("COMMIT")
                self.version += 1
                history.kept(con)
            except BaseException:
                if con.in_transaction:
                    con.execute("ROLLBACK")
                raise
            finally:
                con.close()
