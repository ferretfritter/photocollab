"""Names, email addresses and pictures of the people who sign in."""
import io
import re
import time

from PIL import Image, ImageOps

from . import auth, history
from .library import Refused, clean_text

NAMES = {"first_name": "first name", "middle_name": "middle name", "last_name": "last name"}
PERMISSIONS = ("can_suggest", "can_comment", "can_make_albums", "all_photos", "can_family")
# What others see: the first and last name, or the username while those are empty.
SHOWN_NAME = "coalesce(nullif(trim(first_name || ' ' || last_name), ''), username)"
PICTURE_BYTES, PICTURE_PIXELS, PICTURE_SIZE = 20_000_000, 60_000_000, 256
PICTURE_FORMATS = ("JPEG", "PNG", "WEBP", "GIF", "HEIF")


def clean(changes: dict) -> dict:
    """The profile details out of `changes`, checked. An empty one clears that detail."""
    found = {key: re.sub(r"\s+", " ", clean_text(changes[key], 100, what))
             for key, what in NAMES.items() if changes.get(key) is not None}
    if changes.get("email") is not None:
        found["email"] = clean_text(changes["email"], 254, "email address")
        if found["email"] and not re.fullmatch(r"[^\s@<>,;]+@[^\s@<>,;]+\.[^\s@<>,;]+", found["email"]):
            raise Refused("That email address does not look right.")
    if changes.get("layout") is not None:
        found["layout"] = changes["layout"]
    return found


def details(user) -> dict:
    """Everything about a user that they and the owner may see, but no one else."""
    return {**{key: user[key] for key in ("id", "username", "role", *NAMES, "email", "picture", "layout")},
            **{key: bool(user[key]) for key in PERMISSIONS}}


def save(con, user_id: int, new: dict) -> None:
    for key, value in new.items():
        con.execute(f"UPDATE users SET {key} = ? WHERE id = ?", (value, user_id))


def delete(con, user_id: int, comments: bool = False, messages: bool = False) -> None:
    """Delete a user, except for their name. What they did, wrote and made stays under it, so the row stays too. Their
    username can be used again: two spaces after each other cannot be in one that somebody types. Their comments and their
    messages are only deleted when asked. What others answered to them stays."""
    if comments:
        con.execute("DELETE FROM comments WHERE user_id = ?", (user_id,))
        history.forget_comments(con, user_id)
    if messages:
        con.execute("DELETE FROM chat_messages WHERE user_id = ?", (user_id,))
    con.execute("UPDATE users SET first_name = username WHERE id = ? AND trim(first_name || last_name) = ''", (user_id,))
    con.execute("UPDATE users SET deleted = ?, active = 0, username = 'deleted  ' || id, password = ?, middle_name = '',"
                " email = '', picture = NULL WHERE id = ?", (time.time(), auth.NOBODY, user_id))
    for table in ("sessions", "user_pictures", "album_users", "reset_links", "reset_asked", "visits"):
        con.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))
    history.forget_user(con, user_id)


def small_picture(data: bytes) -> bytes:
    """A small square picture, drawn anew so that nothing else in the uploaded file is kept."""
    try:
        with Image.open(io.BytesIO(data), formats=PICTURE_FORMATS) as image:
            if image.width * image.height > PICTURE_PIXELS:
                raise Refused("That picture has too many pixels. Choose a smaller one.")
            image.draft("RGB", (PICTURE_SIZE * 2,) * 2)  # large JPEGs are read at a smaller size
            image = ImageOps.exif_transpose(image).convert("RGBA")
        square = ImageOps.fit(image, (PICTURE_SIZE,) * 2)
        flat = Image.new("RGB", square.size, "white")
        flat.paste(square, mask=square)
        out = io.BytesIO()
        flat.save(out, "WEBP", quality=85)
        return out.getvalue()
    except Refused:
        raise
    except Exception as error:  # a damaged file can fail in many ways
        raise Refused("That file could not be read as a picture. Try a JPEG or PNG.") from error
