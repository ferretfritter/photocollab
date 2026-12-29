"""Conversations about a photo or an album. They stay in the app and are never written into a file."""
import time

from . import profiles
from .library import Refused, clean_text

PLACES = ("photo", "album")
# The comments `c` by others that a user has not seen. What was said before they had an account does not count.
NEW = ("c.user_id != :me AND c.created_at > (SELECT created_at FROM users WHERE id = :me) AND c.id > ifnull((SELECT last FROM"
       " comment_reads WHERE user_id = :me AND place = '{0}' AND place_id = c.{0}_id), 0)")


def new(place: str, user_id: int) -> str:
    return NEW.format(place).replace(":me", str(int(user_id)))


def listed(con, place: str, place_id: int, user_id: int) -> list[dict]:
    """A conversation, the oldest first."""
    fresh = {row[0] for row in con.execute(f"SELECT c.id FROM comments c WHERE c.{place}_id = ? AND {new(place, user_id)}", (place_id,))}
    return [{"id": row["id"], "by": row["name"], "mine": row["user_id"] == user_id, "text": row["text"], "at": row["created_at"], "edited": row["edited_at"],
             "reply_to": row["reply_to"], "new": row["id"] in fresh} for row in con.execute(
        f"SELECT c.*, {profiles.SHOWN_NAME} AS name FROM comments c JOIN users ON users.id = user_id WHERE c.{place}_id = ? ORDER BY c.id",
        (place_id,))]


def _clean(text: str) -> str:
    text = clean_text(text, 5000, "comment")
    if not text:
        raise Refused("Write something first.")
    return text


def add(con, place: str, place_id: int, user_id: int, text: str, reply_to: int | None) -> int:
    text = _clean(text)
    if reply_to and not con.execute(f"SELECT 1 FROM comments WHERE id = ? AND {place}_id = ?", (reply_to, place_id)).fetchone():
        raise Refused("The comment you reply to was deleted.")
    return con.execute(f"INSERT INTO comments ({place}_id, user_id, text, created_at, reply_to) VALUES (?, ?, ?, ?, ?)",
                       (place_id, user_id, text, time.time(), reply_to)).lastrowid


def edit(con, comment_id: int, text: str) -> None:
    """Say it in other words. It keeps its place, and is not new again for those who read it."""
    con.execute("UPDATE comments SET text = :text, edited_at = :now WHERE id = :id AND text != :text",
                {"text": _clean(text), "now": time.time(), "id": comment_id})


def seen(con, place: str, place_id: int, user_id: int, last: int) -> None:
    con.execute("INSERT INTO comment_reads VALUES (?, ?, ?, ?) ON CONFLICT DO UPDATE SET last = max(last, excluded.last)",
                (user_id, place, place_id, last))
