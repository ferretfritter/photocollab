"""Messages between users, to one person or to a group. Only the people in a conversation can read it, so the owner sees
those of others neither here nor in the history."""
import json
import re
import time

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field

from .library import Refused, clean_text
from .profiles import SHOWN_NAME

PAGE = 100  # messages that are sent to the browser at a time
LARGEST = 50  # people in a group


class NewMessage(BaseModel):
    text: str


class Answer(NewMessage):
    reply_to: int | None = Field(None, ge=0, lt=2**63)


class NewChat(NewMessage):
    users: list[int] = Field(min_length=1, max_length=1000)
    name: str = ""


class ChatChange(BaseModel):
    name: str | None = None
    add: list[int] = Field([], max_length=1000)


class ReadUpTo(BaseModel):
    id: int = Field(ge=0, lt=2**63)


def clean_message(text: str) -> str:
    if not (text := clean_text(text, 5000, "message")):
        raise Refused("Write something first.")
    return text


def group_name(name: str) -> str:
    """Empty for a group that is called after the people in it."""
    return re.sub(r"\s+", " ", clean_text(name, 100, "name"))


def newest(con) -> int:
    return con.execute("SELECT coalesce(max(id), 0) FROM chat_messages").fetchone()[0]


def member(con, chat_id: int, user_id: int):
    """The conversation, if this user is in it. It is not told apart from one that does not exist."""
    row = con.execute("SELECT * FROM chats JOIN chat_users ON chat_id = id WHERE id = ? AND user_id = ?", (chat_id, user_id)).fetchone()
    if not row:
        raise HTTPException(404, "That conversation was not found.")
    return row


def join(con, chat_id: int, ids) -> None:
    """Put people in a conversation. They see what is written from now on."""
    now = newest(con)
    for user_id in ids:
        if not con.execute("SELECT 1 FROM users WHERE id = ? AND active", (user_id,)).fetchone():
            raise Refused("One of these people can no longer sign in.")
        con.execute("INSERT OR IGNORE INTO chat_users VALUES (?, ?, ?, ?)", (chat_id, user_id, now, now))
    if con.execute("SELECT count(*) FROM chat_users WHERE chat_id = ?", (chat_id,)).fetchone()[0] > LARGEST:
        raise Refused(f"A group can have up to {LARGEST} people.")


def write(con, chat_id: int, user_id: int, text: str, reply_to: int | None = None) -> int:
    if not con.execute("SELECT 1 FROM chat_users JOIN users ON users.id = user_id WHERE chat_id = ? AND user_id != ? AND active",
                       (chat_id, user_id)).fetchone():
        raise Refused("There is no one here who can read this.")
    return con.execute("INSERT INTO chat_messages (chat_id, user_id, text, at, reply_to) VALUES (?, ?, ?, ?, ?)",
                       (chat_id, user_id, text, time.time(), reply_to)).lastrowid


UNREAD = "m.id > max(c.since_id, c.read_id) AND m.user_id != c.user_id"


def unread(con, user_id: int) -> int:
    return con.execute(f"SELECT count(*) FROM chat_users c JOIN chat_messages m USING (chat_id) WHERE c.user_id = ? AND {UNREAD}",
                       (user_id,)).fetchone()[0]


def add_routes(app: FastAPI, db, signed_in) -> None:
    def shown(row, user) -> dict:
        """A user as others see them. Pictures are only for the owner and that person."""
        return {"id": row["id"], "name": row["name"], "active": bool(row["active"]), "picture": row["picture"] if user["role"] == "owner" else None}

    def listed(con, user, only: int | None = None) -> list[dict]:
        """The user's conversations, the one with the newest message first."""
        found = []
        for chat in con.execute(
                "SELECT chats.*, c.since_id, (SELECT max(id) FROM chat_messages m WHERE m.chat_id = c.chat_id AND m.id > c.since_id) AS last_id,"
                f" (SELECT count(*) FROM chat_messages m WHERE m.chat_id = c.chat_id AND {UNREAD}) AS unread"
                " FROM chat_users c JOIN chats ON chats.id = c.chat_id WHERE c.user_id = ? AND ? IN (0, c.chat_id)"
                " ORDER BY coalesce(last_id, since_id) DESC, chats.id DESC", (user["id"], only or 0)):
            people = [shown(row, user) for row in con.execute(
                f"SELECT users.id, active, picture, {SHOWN_NAME} AS name FROM chat_users JOIN users ON users.id = user_id"
                " WHERE chat_id = ? AND user_id != ? ORDER BY name COLLATE NOCASE", (chat["id"], user["id"]))]
            last = con.execute(f"SELECT text, at, user_id, {SHOWN_NAME} AS name FROM chat_messages JOIN users ON users.id = user_id"
                               " WHERE chat_messages.id = ?", (chat["last_id"],)).fetchone()
            found.append({"id": chat["id"], "name": chat["name"], "group": chat["pair"] is None, "people": people, "unread": chat["unread"],
                          "last": last and {"text": last["text"][:200], "at": last["at"], "by": last["name"], "mine": last["user_id"] == user["id"]}})
        return found

    @app.get("/api/chats")
    def chats(user=Depends(signed_in)):
        with db.read() as con:
            return listed(con, user)

    @app.get("/api/chats/people")
    def people_to_write_to(user=Depends(signed_in)):
        with db.read() as con:
            return [shown(row, user) for row in con.execute(
                f"SELECT id, active, picture, {SHOWN_NAME} AS name FROM users WHERE active AND id != ? ORDER BY name COLLATE NOCASE", (user["id"],))]

    @app.post("/api/chats")
    def start_chat(body: NewChat, user=Depends(signed_in)):
        """Send the first message to one person or a new group. Two people always have the same conversation."""
        text, name, others = clean_message(body.text), group_name(body.name), sorted(set(body.users) - {user["id"]})
        if not others:
            raise Refused("Choose who to write to.")
        with db.write() as con:
            pair = json.dumps(sorted((user["id"], others[0]))) if len(others) == 1 else None
            old = con.execute("SELECT id FROM chats WHERE pair = ?", (pair,)).fetchone() if pair else None
            if old:
                chat_id = old["id"]
            else:
                chat_id = con.execute("INSERT INTO chats (name, pair, created_at) VALUES (?, ?, ?)", ("" if pair else name, pair, time.time())).lastrowid
                join(con, chat_id, [user["id"], *others])
            write(con, chat_id, user["id"], text)
        return {"id": chat_id}

    @app.get("/api/chats/{chat_id}")
    def chat(chat_id: int, limit: int = PAGE, user=Depends(signed_in)):
        """A conversation with its newest messages, the oldest of them first."""
        limit = max(1, min(limit, 100_000))
        with db.read() as con:
            mine = member(con, chat_id, user["id"])
            rows = con.execute(f"SELECT m.id, m.text, m.at, m.reply_to, m.user_id, {SHOWN_NAME} AS name FROM chat_messages m JOIN users ON users.id = m.user_id"
                               " WHERE chat_id = ? AND m.id > ? ORDER BY m.id DESC LIMIT ?", (chat_id, mine["since_id"], limit + 1)).fetchall()
            messages = [{"id": row["id"], "text": row["text"], "at": row["at"], "by": row["name"], "reply_to": row["reply_to"], "mine": row["user_id"] == user["id"]} for row in reversed(rows[:limit])]
            return {**listed(con, user, chat_id)[0], "messages": messages, "more": len(rows) > limit}

    @app.post("/api/chats/{chat_id}/messages")
    def send_message(chat_id: int, body: Answer, user=Depends(signed_in)):
        text = clean_message(body.text)
        with db.write() as con:
            mine = member(con, chat_id, user["id"])
            if body.reply_to is not None and not con.execute("SELECT 1 FROM chat_messages WHERE id = ? AND chat_id = ? AND id > ?",
                                                             (body.reply_to, chat_id, mine["since_id"])).fetchone():
                raise Refused("The message you are answering is gone.")
            return {"id": write(con, chat_id, user["id"], text, body.reply_to)}

    @app.delete("/api/chats/{chat_id}/messages/{message_id}")
    def delete_message(chat_id: int, message_id: int, user=Depends(signed_in)):
        """Take back a message of your own, for everyone."""
        with db.write() as con:
            member(con, chat_id, user["id"])
            if not con.execute("DELETE FROM chat_messages WHERE id = ? AND chat_id = ? AND user_id = ?", (message_id, chat_id, user["id"])).rowcount:
                raise HTTPException(404, "That message was not found.")

    @app.post("/api/chats/{chat_id}/read")
    def read_messages(chat_id: int, body: ReadUpTo, user=Depends(signed_in)):
        with db.write() as con:
            member(con, chat_id, user["id"])
            con.execute("UPDATE chat_users SET read_id = max(read_id, min(?, ?)) WHERE chat_id = ? AND user_id = ?",
                        (body.id, newest(con), chat_id, user["id"]))
            return {"unread": unread(con, user["id"])}

    @app.patch("/api/chats/{chat_id}")
    def change_chat(chat_id: int, body: ChatChange, user=Depends(signed_in)):
        """Rename a group or add people to it, which everyone in it may do."""
        name = group_name(body.name) if body.name is not None else None
        with db.write() as con:
            if member(con, chat_id, user["id"])["pair"]:
                raise Refused("This is not a group. Start a new message to write to more people.")
            if name is not None:
                con.execute("UPDATE chats SET name = ? WHERE id = ?", (name, chat_id))
            join(con, chat_id, dict.fromkeys(body.add))

    @app.post("/api/chats/{chat_id}/leave")
    def leave_chat(chat_id: int, user=Depends(signed_in)):
        """Leave a group. When everyone has left, it is gone with all that was written in it."""
        with db.write() as con:
            if member(con, chat_id, user["id"])["pair"]:
                raise Refused("Only groups can be left.")
            con.execute("DELETE FROM chat_users WHERE chat_id = ? AND user_id = ?", (chat_id, user["id"]))
            con.execute("DELETE FROM chats WHERE id = ? AND id NOT IN (SELECT chat_id FROM chat_users)", (chat_id,))
