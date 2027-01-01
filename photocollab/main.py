"""The web server: sign-in, the photo library, suggestions and review."""
import hashlib
import json
import logging
import re
import secrets
import smtplib
import sqlite3
import subprocess
import threading
import time
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Literal

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.middleware.gzip import GZipMiddleware
from starlette.datastructures import Headers, MutableHeaders
from pydantic import BaseModel, Field

from . import __version__, activity, addresses, auth, background, backup, bundle, chats, combine, comments, dates, gedcom, history, imports, locate, maps, metadata, places, problems, processor, profiles, questions, relatives, resets, review, storage, timeline, tree, undoing, videos
from .claude import Claude
from .config import Config
from .contents import ContentFinder
from .db import Database
from .events import LARGEST, EventFinder, box
from .faces import FaceFinder, guesses, named_looks
from .inbox import Inbox
from .library import SIZES, DetailsWriter, Library, PictureMaker, Refused, clean_name, clean_source, clean_text
from .playing import VideoPreparer
from .tasks import WAITING, Item, Tasks

log = logging.getLogger("photocollab")
COOKIE = "photocollab"
FOREVER = "public, max-age=31536000, immutable"
KEEP = "private, max-age=2592000, immutable"  # for pictures that never change, as no number is used twice
STATIC = Path(__file__).parent / "static"
# What Google says its map needs: https://developers.google.com/maps/documentation/javascript/content-security-policy
# Only the page with that map in it gets this.
GOOGLE_MAP = (
    "default-src 'self'; frame-ancestors 'self'; frame-src *.google.com; worker-src blob:; font-src https://fonts.gstatic.com; "
    "script-src 'self' 'unsafe-inline' 'unsafe-eval' https://*.googleapis.com https://*.gstatic.com *.google.com https://*.ggpht.com"
    " *.googleusercontent.com blob:; "
    "img-src 'self' https://*.googleapis.com https://*.gstatic.com *.google.com *.googleusercontent.com data: blob:; "
    "connect-src 'self' https://*.googleapis.com *.google.com https://*.gstatic.com data: blob:; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com")
CLEAR_FACE = 100  # what a face has to score to be clear enough to be shown large: about 110 pixels across and certain
SORTS = {"taken": "p.taken IS NULL, p.taken {0}, p.name {0}", "added": "p.added_at {0}, p.id {0}",
         "modified": "p.modified_at {0}, p.id {0}", "name": "p.name COLLATE NOCASE {0}, p.id {0}"}


class Credentials(BaseModel):
    username: str = Field(max_length=100)
    password: str = Field(max_length=200)


class SignIn(Credentials):
    new: str | None = Field(None, max_length=200)  # the password they choose, if the owner asked for a new one


class NewUser(Credentials):
    renew_password: bool = False


class PasswordChange(BaseModel):
    current: str = Field(max_length=200)
    new: str = Field(max_length=200)


class Profile(BaseModel):
    first_name: str | None = None
    middle_name: str | None = None
    last_name: str | None = None
    email: str | None = None


class OwnProfile(Profile):
    layout: Literal["right", "below"] | None = None


class Forgotten(BaseModel):
    name: str = Field(max_length=254)


class ResetToken(BaseModel):
    token: str = Field(max_length=100)


class NewPassword(ResetToken):
    password: str = Field(max_length=200)


class UserChange(Profile):
    password: str | None = Field(None, max_length=200)
    renew_password: bool | None = None
    active: bool | None = None
    can_suggest: bool | None = None
    can_comment: bool | None = None
    can_make_albums: bool | None = None
    all_photos: bool | None = None
    can_family: bool | None = None
    albums: list[int] | None = Field(None, max_length=10_000)


class Value(BaseModel):
    value: dict | str | None  # None as a place means that the photo should have none
    face: int | None = None
    everywhere: bool = False


class Address(BaseModel):
    text: str = Field(max_length=200)
    online: bool = True


class Hint(BaseModel):
    hint: str = Field("", max_length=1000)


class Question(BaseModel):
    question: str = Field(max_length=1000)


class Comment(BaseModel):
    text: str
    reply_to: int | None = None


class NewText(BaseModel):
    text: str


class Seen(BaseModel):
    last: int


class Here(BaseModel):
    photo: int | None = None  # the one that is open


class Decision(BaseModel):
    approve: bool
    value: dict | str | None = None


class PersonDecision(BaseModel):
    approve: bool
    value: dict | str | list[str] | None = None


class NewValues(BaseModel, extra="forbid"):  # so that a page from an older version hears that something is no longer possible
    date: dict | None = None
    clear_date: bool = False
    keep_time: bool = False  # a new day without a time leaves each photo the time it has
    source: str | None = None
    description: str | None = None
    remove_person: str | None = None
    location: dict | None = None
    clear_location: bool = False
    place_name: str | None = Field(None, max_length=1000)  # another name for the place, with the same pin


class PhotoChange(NewValues):
    ids: list[int] = Field(min_length=1, max_length=500)


class ChangeTask(NewValues):
    """A change of many photos, or of all photos of a place on the Places page."""
    ids: list[int] = Field([], max_length=100_000)
    place: str | None = None


class AlbumChange(BaseModel):
    name: str | None = None
    details: str | None = None
    users: list[int] | None = None
    add: list[int] = Field([], max_length=100_000)
    remove: list[int] = Field([], max_length=100_000)


class AlbumDecision(BaseModel):
    approve: list[int] = Field([], max_length=100_000)
    ignore: list[int] = Field([], max_length=100_000)
    name: str | None = None  # instead of the name that the user gave it
    details: str | None = None


class Name(BaseModel):
    name: str


class NewAlbum(Name):
    add: list[int] = Field([], max_length=100_000)


class EventChange(BaseModel):
    """What is new in an event. `date` is only used if it is given: None means that the photos say when it was."""
    name: str | None = None
    details: str | None = None
    date: dict | None = None
    add: list[int] = Field([], max_length=100_000)
    remove: list[int] = Field([], max_length=100_000)


class NewEvent(EventChange):
    name: str
    add: list[int] = Field(min_length=1, max_length=100_000)


class EventDecision(BaseModel):
    approve: bool
    name: str | None = None  # instead of what the user entered
    details: str | None = None
    date: dict | None = None
    skip: list[int] = Field([], max_length=100_000)  # photos not to add or take out


class Birth(BaseModel):
    born: dict | None


class Death(BaseModel):
    died: dict | None


class Combination(BaseModel):
    """Who stays, and which dates to take over from the one that goes, if both have one. None takes the more exact ones."""
    keep: int
    take: list[Literal["born", "died"]] | None = None


class TreeImport(BaseModel):
    """`same` says who people in the file are: the number of a person, 0 for someone new, or -1 to leave them out."""
    token: str = Field(max_length=100)
    same: dict[str, int] = Field({}, max_length=100_000)
    reach: int | None = Field(None, ge=0, le=5)


class Approval(BaseModel):
    approve: bool


class Relative(BaseModel):
    name: str
    kind: str


class Family(BaseModel):
    family: list[Relative] = Field(max_length=200)


class Details(BaseModel):
    description: str
    links: list[str] = Field(max_length=20)


class Person(BaseModel):
    born: dict | None = None
    died: dict | None = None
    family: list[Relative] | None = Field(None, max_length=200)
    description: str | None = None
    links: list[str] | None = Field(None, max_length=20)


class FaceName(BaseModel):
    name: str
    only: bool = False


class NotThem(BaseModel):
    name: str
    everyone: bool = False


class NotThemAfterAll(BaseModel):
    name: str
    ids: list[int] = Field(max_length=100_000)


class Box(BaseModel):
    """Part of a photo, as fractions of its width and height."""
    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    w: float = Field(gt=0, le=1)
    h: float = Field(gt=0, le=1)


class Hide(BaseModel):
    group: bool = False


class Faces(BaseModel):
    ids: list[int] = Field(max_length=100_000)


class Ids(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=500)


class EventIds(BaseModel):
    ids: list[int] = Field(min_length=2, max_length=2 * LARGEST)


class ManyIds(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=100_000)


def new_password(password: str) -> str:
    if len(password) < auth.MIN_PASSWORD:
        raise Refused(f"Use a password of at least {auth.MIN_PASSWORD} characters.")
    return auth.hash_password(password)


# A photo has one date and one place, so approving a suggestion for one sets the others for it aside.
ONE_ANSWER = {"date": ("date", "age"), "location": ("location",)}


def clean_value(kind: str, value):
    if kind == "date":
        return dates.clean(value)
    if kind == "location":
        return places.clean(value) if value is not None else None
    if kind == "age":
        if not isinstance(value, dict):
            raise Refused("That suggestion is not valid.")
        return {"person": clean_name(value.get("person")), "age": dates.clean_age(value.get("age"))}
    if not isinstance(value, str):
        raise Refused("That suggestion is not valid.")
    if kind == "person":
        return clean_name(value)
    text = clean_text(value, 5000, "description")
    if not text:
        raise Refused("Write something first.")
    return text


def age_text(value: dict) -> str:
    return f"{value['person']} is {value['age'] or 'under 1'} here"


async def recorded(request: Request) -> None:
    """Every request that can change something is an action of whoever is signed in; see history.py."""
    kind = request.scope["endpoint"].__name__
    asked = request.method not in ("GET", "HEAD") and kind not in history.QUESTIONS
    history.start(history.Action(kind, request.path_params) if asked else None)


def create_app(config: Config | None = None) -> FastAPI:
    config = config or Config()
    config.data.mkdir(parents=True, exist_ok=True)
    backup.check_whole(config)
    db = Database(config.database)
    library = Library(config, db)
    finder = FaceFinder(config, db, library)
    contents = ContentFinder(config, db, library)
    jobs = [job for job, wanted in ((contents, config.find_contents), (finder, config.find_faces)) if wanted]
    pictures, enlarged = PictureMaker(db, library, "medium"), PictureMaker(db, library, "large")
    jobs.insert(0, pictures)  # it is quick, and what everyone sees
    events = EventFinder(db, contents)
    if config.find_contents:
        jobs.append(events)  # after the others, because it compares what they found
    jobs.append(enlarged)  # last, since all photos together can take a while
    writer, playing = DetailsWriter(db, library), VideoPreparer(config, db, library)
    inbox = Inbox(config, db, library)
    copies = backup.Backup(config, db)
    sizes = storage.Storage(config)
    tiles = "" if config.map_tiles.lower() in ("off", "false", "no", "0") else config.map_tiles
    tile_site = re.match(r"https?://[\w.:-]+", tiles)  # the only other site that the pages may show pictures from
    if tiles and not tile_site:
        raise ValueError("MAP_TILES has to start with https://, or be off.")
    if not re.fullmatch(r"[\w-]*", config.google_maps_key):
        raise ValueError("GOOGLE_MAPS_KEY is not a key.")
    pin_map = {"google": config.google_maps_key} if tiles and config.google_maps_key else {"tiles": tiles} if tiles else None
    pictures_from = f"img-src 'self' blob: data:{' ' + tile_site[0] if pin_map and 'tiles' in pin_map else ''}"
    # The satellite map in the details is a page of Google in a frame.
    frames = "frame-src 'self' https://www.google.com; " if pin_map and "google" in pin_map else ""
    lookup = addresses.Lookup("" if config.address_lookup.lower() in ("off", "false", "no", "0") else config.address_lookup)
    claude = Claude(config)
    locator, asker = locate.Locator(claude, db, lookup), questions.Questions(claude, db)
    by_address, by_name = auth.Throttle(10), auth.Throttle(50)
    forgot_by_address, forgot_by_name = auth.Throttle(10), auth.Throttle(3)
    mail = resets.Mail(config)
    stopping = threading.Event()

    def keep_scanning():
        while not stopping.is_set():
            library.scan()
            if config.scan_minutes <= 0 or stopping.wait(config.scan_minutes * 60):
                return

    @asynccontextmanager
    async def lifespan(_):
        logging.basicConfig(level=logging.INFO)
        threading.Thread(target=maps.get_ready, daemon=True).start()
        threading.Thread(target=keep_scanning, daemon=True).start()
        threading.Thread(target=background.run, args=(jobs, stopping), daemon=True).start()
        threading.Thread(target=background.run, args=([writer], stopping), daemon=True).start()
        threading.Thread(target=background.run, args=([playing], stopping), daemon=True).start()
        threading.Thread(target=background.run, args=([tasks], stopping), daemon=True).start()
        threading.Thread(target=background.run, args=([copies], stopping), daemon=True).start()
        threading.Thread(target=background.run, args=([sizes], stopping), daemon=True).start()
        threading.Thread(target=background.run, args=([inbox], stopping), daemon=True).start()
        yield
        stopping.set()

    app = FastAPI(title="PhotoCollab", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None, dependencies=[Depends(recorded)])
    app.state.claude, app.state.locator, app.state.pictures, app.state.enlarged, app.state.mail = claude, locator, pictures, enlarged, mail
    app.state.storage, app.state.playing = sizes, playing
    app.state.db, app.state.library, app.state.finder, app.state.contents, app.state.events, app.state.writer, app.state.inbox = db, library, finder, contents, events, writer, inbox

    @app.exception_handler(Refused)
    @app.exception_handler(dates.BadDate)
    @app.exception_handler(places.BadPlace)
    @app.exception_handler(gedcom.NotATree)
    def refused(request: Request, error):
        """If a file is the reason, the owner can see exactly what went wrong with it."""
        with_file = error.__cause__ and asked_by_owner(request)
        return JSONResponse({"detail": str(error)} | ({"problem": problems.now(error, getattr(error, "photo", None))} if with_file else {}), 400)

    @app.exception_handler(OSError)
    @app.exception_handler(metadata.MetadataError)
    @app.exception_handler(subprocess.SubprocessError)
    @app.exception_handler(sqlite3.OperationalError)
    def went_wrong(request: Request, error):
        log.error("%s failed", request.url.path, exc_info=error)
        text = f"That did not work. {problems.cause(error)}".strip()
        return JSONResponse({"detail": text} | ({"problem": problems.now(error)} if asked_by_owner(request) else {}), 500)

    def asked_by_owner(request: Request) -> bool:
        try:
            with db.read() as con:
                user = auth.session_user(con, request.cookies.get(COOKIE))
        except sqlite3.OperationalError:
            return False
        return bool(user) and user["role"] == "owner"

    # The page asks for its files with what is in them as a version, so that a browser keeps them until an update.
    versions = {f"/{file}": "v=" + hashlib.sha256((STATIC / file).read_bytes()).hexdigest()[:12] for file in ("app.js", "theme.js", "style.css")}

    def protected(app):
        """What every request and answer goes through. It is plain ASGI, as the middleware of FastAPI takes as long as
        looking up a thumbnail does."""
        common = {"X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "same-origin",
                  "Content-Security-Policy": f"default-src 'self'; {pictures_from}; {frames}frame-ancestors 'none'"}

        async def protect(scope, receive, send):
            if scope["type"] != "http":
                return await app(scope, receive, send)

            async def answer(message):
                if message["type"] == "http.response.start":
                    headers = MutableHeaders(scope=message)
                    headers.update(common)
                    if scope["path"] == "/google-map.html" and pin_map and "google" in pin_map:
                        headers["X-Frame-Options"] = "SAMEORIGIN"
                        headers["Referrer-Policy"] = "strict-origin-when-cross-origin"  # Google checks which site uses the key
                        headers["Content-Security-Policy"] = GOOGLE_MAP
                    # The pages ask each time whether they changed, so that an update is seen at once.
                    headers.setdefault("Cache-Control", "no-store" if scope["path"].startswith("/api/")
                                       else FOREVER if scope["query_string"].decode("latin-1") == versions.get(scope["path"]) else "no-cache")
                await send(message)

            # Another site can make a browser send the cookie, but not this header.
            if scope["method"] not in ("GET", "HEAD") and Headers(scope=scope).get("x-photocollab") != "1":
                return await JSONResponse({"detail": "This request did not come from PhotoCollab."}, 403)(scope, receive, send)
            await app(scope, receive, answer)

        return protect

    app.add_middleware(protected)
    # Text gets three to ten times smaller. Pictures would not, and downloads have to be able to go on after a break.
    app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=5, exclude_content_types=("image/*", "video/*", "application/octet-stream", "application/zip"))

    # ---- who is asking ---------------------------------------------------

    def who(con, request: Request) -> dict:
        user = auth.session_user(con, request.cookies.get(COOKIE))
        if not user:
            raise HTTPException(401, "Please sign in.")
        history.by(user["id"])
        return dict(user)

    def signed_in(request: Request) -> dict:
        with db.read() as con:
            return who(con, request)

    def owner(user: dict = Depends(signed_in)) -> dict:
        if user["role"] != "owner":
            raise HTTPException(403, "Only the owner can do that.")
        return user

    def visible(user: dict, photo: str = "p.id") -> tuple[str, list]:
        """SQL that limits photos to those the user may see. Nobody sees deleted ones, except on the page for them."""
        kept = f"{photo} NOT IN (SELECT photo_id FROM deleted)"
        if user["role"] == "owner" or user["all_photos"]:
            return kept, []
        # Only the owner's albums share photos. Those that users make can get any photo they see, also after sharing.
        return (f"{kept} AND {photo} IN (SELECT photo_id FROM album_photos JOIN album_users USING (album_id)"
                " JOIN albums ON albums.id = album_id WHERE albums.user_id IS NULL AND album_users.user_id = ?)", [user["id"]])

    def sees_family(user: dict) -> bool:
        """Whether a user sees birth and death dates, relationships and notes of people."""
        return user["role"] == "owner" or bool(user["can_family"])

    def listed(user: dict) -> str:
        """SQL for the albums a user may open: their own and those shared with them. The owner sees all."""
        return "1" if user["role"] == "owner" else (
            f"(albums.user_id = {int(user['id'])} OR albums.id IN"
            f" (SELECT album_id FROM album_users WHERE user_id = {int(user['id'])}))")

    @contextmanager
    def seen_by(user: dict):
        """For reading. Users see their own changes as done, also while those still wait for the owner."""
        with db.read() as con:
            if user["role"] != "owner":
                review.show_own(con, user["id"], others_like)
            yield con

    def find(con, user: dict, photo_id: int, deleted: bool = False):
        """A photo the user may see. With `deleted` the owner also finds deleted ones."""
        where, args = ("1", []) if deleted and user["role"] == "owner" else visible(user)
        photo = con.execute(f"SELECT p.* FROM photos p WHERE p.id = ? AND {where}", (photo_id, *args)).fetchone()
        if not photo:
            raise HTTPException(404, "That photo was not found.")
        return photo

    def find_face(con, user: dict, face_id: int):
        face = con.execute("SELECT f.*, people.name FROM faces f LEFT JOIN people ON people.id = person_id WHERE f.id = ?",
                           (face_id,)).fetchone()
        if not face:
            raise HTTPException(404, "That face was not found.")
        find(con, user, face["photo_id"])
        return face

    def likely(con, user: dict, groups: list[int]) -> dict[int, list[str]]:
        """The people each unnamed group looks like, likeliest first, out of the people this user may know about."""
        where, args = visible(user, "photo_id")
        if not groups:
            return {}
        known = db.remember(con, ("known", user["id"]), lambda: {row[0] for row in con.execute(
            f"SELECT name FROM people JOIN photo_people ON person_id = people.id WHERE {where}", args)})
        people = db.remember(con, ("named looks",), lambda: named_looks(con))
        return {group: [name for name in names if name in known] for group, names in guesses(con, groups, people).items()}

    def sign_in(request: Request, response: Response, con, user_id: int) -> None:
        secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").startswith("https")
        response.set_cookie(COOKIE, auth.start_session(con, user_id), max_age=auth.SESSION_SECONDS, httponly=True,
                            samesite="lax", secure=secure)

    # ---- signing in ------------------------------------------------------

    @app.get("/api/me")
    def me(request: Request):
        with db.read() as con:
            user = auth.session_user(con, request.cookies.get(COOKIE))
            setup = not con.execute("SELECT 1 FROM users").fetchone()
        return {"setup": setup, "user": profiles.details(user) if user else None}

    @app.post("/api/setup")
    def setup(body: Credentials, request: Request, response: Response):
        name, password = clean_name(body.username), new_password(body.password)
        with db.write() as con:
            if con.execute("SELECT 1 FROM users").fetchone():
                raise HTTPException(403, "PhotoCollab is already set up.")
            user_id = con.execute("INSERT INTO users (username, role, password, created_at) VALUES (?, 'owner', ?, ?)",
                                  (name, password, time.time())).lastrowid
            history.by(user_id)
            sign_in(request, response, con, user_id)

    @app.post("/api/login")
    def login(body: SignIn, request: Request, response: Response):
        name = body.username.strip().lower()
        address = f"{request.client.host if request.client else ''} {name}"
        if by_address.blocked(address) or by_name.blocked(name):
            raise HTTPException(429, "Too many tries. Wait fifteen minutes and try again.")
        with db.read() as con:
            user = con.execute("SELECT * FROM users WHERE username = ? AND active", (name,)).fetchone()
        if not auth.check_password(body.password, user["password"] if user else None):
            by_address.failed(address)
            by_name.failed(name)
            raise HTTPException(401, "That username and password do not match.")
        by_address.clear(address)
        if body.new is None and user["renew_password"]:
            return {"choose_password": True}  # they are not signed in before they have
        if body.new is not None and body.new == body.password:
            raise Refused("Choose a password that is not the one you have now.")
        password = new_password(body.new) if body.new is not None else None
        history.by(user["id"])
        with db.write() as con:
            if password:
                if not con.execute("UPDATE users SET password = ?, renew_password = 0 WHERE id = ? AND active AND password = ?",
                                   (password, user["id"], user["password"])).rowcount:
                    raise HTTPException(401, "Your account was changed just now. Sign in again.")
                con.execute("DELETE FROM sessions WHERE user_id = ?", (user["id"],))
                resets.clear(con, user["id"])
            sign_in(request, response, con, user["id"])

    @app.post("/api/forgot")
    def forgot_password(body: Forgotten, request: Request, later: BackgroundTasks):
        """Start setting a new password. The answer does not tell whether there is such an account."""
        name, address = body.name.strip().lower(), request.client.host if request.client else ""
        if not name:
            raise Refused("Enter your username or email address.")
        if forgot_by_address.blocked(address) or forgot_by_name.blocked(name):
            raise HTTPException(429, "Too many tries. Wait fifteen minutes and try again.")
        forgot_by_address.failed(address)
        forgot_by_name.failed(name)
        later.add_task(resets.forgot, db, mail, name)

    def reset_user(con, token: str):
        user = resets.link_user(con, token)
        if not user:
            raise HTTPException(404, "This link does not work any more. Choose Forgot password to get a new one.")
        return user

    @app.post("/api/reset/look")
    def look_at_reset(body: ResetToken):
        with db.read() as con:
            return {"username": reset_user(con, body.token)["username"]}

    @app.post("/api/reset")
    def reset_password(body: NewPassword, request: Request, response: Response):
        with db.read() as con:
            reset_user(con, body.token)
        password = new_password(body.password)
        with db.write() as con:
            user = reset_user(con, body.token)  # again, because a link works once
            history.by(user["id"])
            con.execute("UPDATE users SET password = ?, renew_password = 0 WHERE id = ?", (password, user["id"]))
            con.execute("DELETE FROM sessions WHERE user_id = ?", (user["id"],))
            resets.clear(con, user["id"])
            sign_in(request, response, con, user["id"])

    @app.post("/api/mail/test")
    def test_mail(user=Depends(owner)):
        if missing := mail.missing():
            raise Refused(f"Email is not set up yet. Still needed: {', '.join(missing)}.")
        if not user["email"]:
            raise Refused("Enter your own email address under Your profile first.")
        try:
            mail.send(user["email"], "PhotoCollab can send email", "This is a test. Links to set a new password can now be sent by email.\n")
        except (OSError, ValueError, smtplib.SMTPException) as error:
            raise Refused(f"The email could not be sent: {error}") from error
        return {"to": user["email"]}

    @app.post("/api/logout")
    def logout(request: Request, response: Response):
        with db.write() as con:
            if user := auth.session_user(con, request.cookies.get(COOKIE)):
                history.by(user["id"])
            con.execute("DELETE FROM sessions WHERE token = ?", (auth.token_hash(request.cookies.get(COOKIE, "")),))
        response.delete_cookie(COOKIE)

    @app.post("/api/password")
    def change_password(body: PasswordChange, request: Request, response: Response, user=Depends(signed_in)):
        if not auth.check_password(body.current, user["password"]):
            raise Refused("The current password is not right.")
        password = new_password(body.new)
        with db.write() as con:
            con.execute("UPDATE users SET password = ?, renew_password = 0 WHERE id = ?", (password, user["id"]))
            con.execute("DELETE FROM sessions WHERE user_id = ?", (user["id"],))
            resets.clear(con, user["id"])
            sign_in(request, response, con, user["id"])

    # ---- profiles --------------------------------------------------------

    @app.patch("/api/me")
    def change_profile(body: OwnProfile, user=Depends(signed_in)):
        new = profiles.clean(body.model_dump())
        with db.write() as con:
            profiles.save(con, user["id"], new)

    @app.put("/api/me/picture")
    async def set_picture(request: Request, user=Depends(signed_in)):
        data = bytearray()
        async for part in request.stream():
            data += part
            if len(data) > profiles.PICTURE_BYTES:
                raise Refused(f"That picture is too large. Choose one under {profiles.PICTURE_BYTES // 1_000_000} MB.")

        def keep():
            image = profiles.small_picture(bytes(data))
            with db.write() as con:
                con.execute("INSERT OR REPLACE INTO user_pictures VALUES (?, ?)", (user["id"], image))
                con.execute("UPDATE users SET picture = ? WHERE id = ?", (secrets.token_hex(8), user["id"]))

        await run_in_threadpool(keep)

    @app.delete("/api/me/picture")
    def remove_picture(user=Depends(signed_in)):
        with db.write() as con:
            con.execute("DELETE FROM user_pictures WHERE user_id = ?", (user["id"],))
            con.execute("UPDATE users SET picture = NULL WHERE id = ?", (user["id"],))

    @app.get("/api/users/{user_id}/picture")
    def user_picture(user_id: int, user=Depends(signed_in)):
        with db.read() as con:
            row = con.execute("SELECT image FROM user_pictures WHERE user_id = ?", (user_id,)).fetchone()
        if not row or (user["role"] != "owner" and user["id"] != user_id):
            raise HTTPException(404, "That picture was not found.")
        return Response(row["image"], media_type="image/webp", headers={"Cache-Control": "private, max-age=86400"})

    # ---- relatives -------------------------------------------------------

    @app.get("/api/users")
    def users(_=Depends(owner)):
        with db.read() as con:
            return [{**profiles.details(row), "active": bool(row["active"]), "name": row["name"], "asked": row["asked"], "renew_password": bool(row["renew_password"])} for row in con.execute(
                f"SELECT *, {profiles.SHOWN_NAME} AS name, (SELECT at FROM reset_asked WHERE user_id = users.id) AS asked FROM users WHERE role = 'relative'"
                " AND deleted IS NULL ORDER BY name COLLATE NOCASE")]

    @app.post("/api/users")
    def add_user(body: NewUser, _=Depends(owner)):
        name, password = clean_name(body.username), new_password(body.password)
        with db.write() as con:
            if con.execute("SELECT 1 FROM users WHERE username = ?", (name,)).fetchone():
                raise Refused("That username is already in use.")
            return {"id": con.execute("INSERT INTO users (username, role, password, created_at, renew_password)"
                                      " VALUES (?, 'relative', ?, ?, ?)", (name, password, time.time(), body.renew_password)).lastrowid}

    def find_user(con, user_id: int) -> None:
        if not con.execute("SELECT 1 FROM users WHERE id = ? AND role = 'relative' AND deleted IS NULL", (user_id,)).fetchone():
            raise HTTPException(404, "That person was not found.")

    @app.delete("/api/users/{user_id}")
    def delete_user(user_id: int, comments: bool = False, messages: bool = False, _=Depends(owner)):
        with db.write() as con:
            find_user(con, user_id)
            profiles.delete(con, user_id, comments, messages)

    @app.post("/api/users/{user_id}/reset")
    def make_reset_link(user_id: int, _=Depends(owner)):
        """A link for the owner to pass on. The page puts its own address in front if the settings have none."""
        with db.write() as con:
            find_user(con, user_id)
            if not con.execute("SELECT active FROM users WHERE id = ?", (user_id,)).fetchone()["active"]:
                raise Refused("Give them access back first.")
            con.execute("DELETE FROM reset_asked WHERE user_id = ?", (user_id,))
            return {"address": mail.address.rstrip("/"), "link": resets.make_link(con, user_id, resets.GIVEN_SECONDS)}

    @app.delete("/api/users/{user_id}/reset")
    def ignore_reset(user_id: int, _=Depends(owner)):
        with db.write() as con:
            find_user(con, user_id)
            con.execute("DELETE FROM reset_asked WHERE user_id = ?", (user_id,))

    @app.patch("/api/users/{user_id}")
    def change_user(user_id: int, body: UserChange, _=Depends(owner)):
        password = new_password(body.password) if body.password is not None else None
        new = profiles.clean(body.model_dump())
        new |= {key: value for key in profiles.PERMISSIONS if (value := getattr(body, key)) is not None}
        with db.write() as con:
            find_user(con, user_id)
            if password:
                con.execute("UPDATE users SET password = ? WHERE id = ?", (password, user_id))
            if body.renew_password is not None:
                con.execute("UPDATE users SET renew_password = ? WHERE id = ?", (body.renew_password, user_id))
            if body.active is not None:
                con.execute("UPDATE users SET active = ? WHERE id = ?", (body.active, user_id))
            if password or body.active is not None:
                con.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
                resets.clear(con, user_id)
            profiles.save(con, user_id, new)
            if body.albums is not None:
                con.execute("DELETE FROM album_users WHERE user_id = ? AND album_id NOT IN (SELECT value FROM json_each(?))",
                            (user_id, json.dumps(body.albums)))
                con.executemany("INSERT OR IGNORE INTO album_users SELECT id, ? FROM albums WHERE id = ? AND user_id IS NOT ?",
                                [(user_id, album_id, user_id) for album_id in set(body.albums)])

    # ---- who visits --------------------------------------------------------

    @app.post("/api/here")
    def still_here(body: Here, user=Depends(signed_in)):
        """The page says every half minute that somebody is using it, and once when they open a photo."""
        where, args = visible(user)
        with db.note() as con:
            seen = body.photo and con.execute(f"SELECT p.id FROM photos p WHERE p.id = ? AND {where}", (body.photo, *args)).fetchone()
            activity.here(con, user["id"], seen and seen["id"])

    @app.get("/api/activity")
    def user_activity(since: float = 0, user: int | None = None, me: bool = False, _=Depends(owner)):
        with db.read() as con:
            return activity.summary(con, since, user, me)

    # ---- browsing --------------------------------------------------------

    @app.get("/api/library")
    def overview(details: bool = False, user=Depends(signed_in)):
        """Everything the left pane shows. With `details` the owner is looking at what PhotoCollab is doing."""
        where, args = visible(user)
        is_owner = user["role"] == "owner"
        with seen_by(user) as con:
            def count(extra="1"):
                return con.execute(f"SELECT count(*) FROM photos p WHERE {where} AND {extra}", args).fetchone()[0]

            albums = [dict(row) for row in con.execute(
                "SELECT id, name, user_id AS maker, (SELECT count(*) FROM album_photos a WHERE a.album_id = albums.id"
                f" AND {visible(user, 'a.photo_id')[0]}) AS count, (SELECT count(*) FROM comments c WHERE c.album_id = albums.id"
                f" AND {comments.new('album', user['id'])}) AS new,"
                f" (SELECT {profiles.SHOWN_NAME} FROM users WHERE users.id = albums.user_id) AS by"
                f" FROM albums WHERE {listed(user)} ORDER BY albums.name, albums.id", args)]
            for album in albums:
                album["mine"] = album["maker"] == (None if is_owner else user["id"])
                if not is_owner:
                    del album["maker"]
                    album["waiting"], album["answer"] = (review.said(con, album["id"]), review.answer(con, album)) if album["mine"] else ("", "")
                else:
                    album["users"] = [row[0] for row in con.execute(
                        "SELECT user_id FROM album_users WHERE album_id = ?", (album["id"],))]
            people = [dict(row) for row in con.execute(
                "SELECT people.id, people.name, count(*) AS count, (SELECT f.id FROM faces f WHERE f.person_id = people.id"
                f" AND {visible(user, 'f.photo_id')[0]} ORDER BY f.score DESC LIMIT 1) AS face FROM people JOIN photo_people ON person_id = people.id"
                f" JOIN photos p ON p.id = photo_id WHERE {where} GROUP BY people.id ORDER BY people.name COLLATE NOCASE",
                args + args)]
            if sees_family(user):
                waits, said = review.people(con, user["id"]), [] if is_owner else review.people_answers(con, user["id"])
                # A family tree can have thousands of people who are in no photo.
                about = {row["id"]: row for row in con.execute("SELECT * FROM people WHERE id IN (SELECT person_id FROM photo_people)")}
                family = relatives.family_of(con, "person_id IN (SELECT person_id FROM photo_people)")
                for person in people:
                    own = about[person["id"]]
                    for day in ("born", "died"):
                        person[day] = json.loads(own[day]) if own[day] else None
                        person[day + "_label"] = dates.label(person[day])
                    person["family"] = family.get(person["id"], [])
                    person.update(description=own["description"], links=json.loads(own["links"]))
                    about_them = lambda changes: [c for c in changes if person["name"].lower() in (c["person"].lower(), (c["other"] or "").lower())]
                    person["waiting"], person["answers"] = about_them(waits), about_them(said)
            # Who can also be named: relatives in no photo that this user sees. For the owner also anyone else who is known.
            known = "1" if is_owner else "id IN (SELECT person_id FROM family)" if sees_family(user) else "0"
            shown_people = {person["id"] for person in people}
            others = [row["name"] for row in con.execute(f"SELECT id, name FROM people WHERE {known} ORDER BY name COLLATE NOCASE") if row["id"] not in shown_people]
            years = [dict(row) for row in con.execute(
                f"SELECT p.year, count(*) AS count FROM photos p WHERE {where} AND p.year IS NOT NULL"
                " GROUP BY p.year ORDER BY p.year", args)]
            spots = [{key: part for key, part in spot.items() if key != "stored"}
                     | {"pin": places.pin_label(spot), "central": bool(places.town_at(spot))} for spot in used_places(con, user)]
            result = {"albums": albums, "people": people, "relatives": others, "years": years, "places": spots, "all": count(),
                      "lookup": bool(lookup.service), "map": pin_map,
                      "undated": count("p.date IS NULL"), "videos": count("p.seconds IS NOT NULL"), "similar": config.find_contents,
                      "unnamed": count(f"p.id IN (SELECT photo_id FROM faces WHERE {to_name(user)})"), "review": count(PENDING) + (len(review.albums(con)) + len(waits) + len(imports.waiting(con, user["id"])) + len(timeline.to_review(con)) if is_owner else 0),
                      "timeline": con.execute(f"SELECT count(*) FROM events WHERE {timeline.shown_to(user, visible(user, 'photo_id')[0])}",
                                              [] if is_owner else args).fetchone()[0],
                      "comments": count(TALKED), "new": new_comments(con, user),
                      "faces": con.execute(f"SELECT count(DISTINCT group_id) FROM faces WHERE {UNNAMED} AND "
                                           + visible(user, "photo_id")[0], args).fetchone()[0]}
            if sees_family(user):
                result["family"] = con.execute("SELECT count(DISTINCT person_id) FROM family").fetchone()[0]
            if is_owner:
                result["deleted"] = con.execute("SELECT count(*) FROM deleted").fetchone()[0]
                result["quiet"] = con.execute(f"SELECT count(*) FROM faces WHERE quiet AND {UNNAMED}").fetchone()[0]
                coming, until = 0, 0  # photos that are still being copied, and the seconds until they are here
                for name, one in (("scan", library), ("inbox", inbox)):
                    status = result[name] = dict(one.status)
                    left = max(0, status["total"] - status["done"]) if status["running"] else 0
                    status["seconds"] = one.pace.left(left) if left else None
                    if left:
                        coming, until = coming + left, None if None in (until, status["seconds"]) else max(until, status["seconds"])
                result["only_copies"] = [row[0] for row in con.execute("SELECT id FROM photos JOIN deleted ON photo_id = id WHERE moved")]
                result["resets"] = con.execute("SELECT count(*) FROM reset_asked").fetchone()[0]
                result["mail_missing"] = mail.missing()
                result["backup"] = {**copies.status, "last": copies.last()}
                result["storage"] = sizes.shown(details)
                result["claude"] = bool(claude.key)
                result["failed"], result["version"] = library.failed(con), __version__
                result["gpu_image"] = processor.made_for_gpu()
                result["tasks"], result["tasks_error"] = tasks.shown(con), tasks.status if tasks.status["error"] else None
                result["writer"] = {**writer.status, "left": (left := writer.left(con)), "seconds": writer.pace.left(left)}
                result["playing"] = {**playing.status, "left": (left := playing.left(con)), "seconds": playing.pace.left(left)}
                result["events"] = len(events.waiting(con)) if events in jobs else None
                shown = {"pictures": pictures, "enlarged": enlarged, "finder": finder, "contents": contents}
                left = {job: job.left(con) for job in shown.values() if job in jobs}
                seconds = background.times_left(jobs, left, coming, until)
                for name, job in shown.items():
                    result[name] = {**job.status, "left": left[job], "seconds": seconds.get(job)} if job in left else None
        return result

    UNNAMED = "person_id IS NULL AND NOT hidden"
    TALKED = "p.id IN (SELECT photo_id FROM comments)"
    PENDING = "p.id IN (SELECT photo_id FROM suggestions WHERE status = 'pending')"

    def shown(user: dict, q: str, where: str, args: list) -> dict[int, float]:
        """Photos that show what is searched for. A search for a person's name is only about that person."""
        wanted = q.strip().lower()
        with seen_by(user) as con:
            names = [row[0].lower() for row in con.execute(
                "SELECT DISTINCT people.name FROM people JOIN photo_people ON person_id = people.id"
                f" JOIN photos p ON p.id = photo_id WHERE {where}", args)]
            if any(wanted in (name, *name.split()) for name in names):
                return {}
            among = [row[0] for row in con.execute(f"SELECT p.id FROM photos p WHERE {where}", args)]
        return contents.search(q[:200], among)

    @app.get("/api/photos")
    def photos(view: str = "all", value: str = "", q: str = "", sort: str = "", down: bool = False,
               offset: int = 0, limit: int = 200, user=Depends(signed_in)):
        where, args = visible(user)
        looks, ranked, sure = {}, None, set()  # `ranked` has the photos to show with a number to sort them by
        number = int(value) if value.isdecimal() and len(value) < 10 else 0
        if q.strip():
            like = "%" + q.strip()[:100].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            columns = ["p.name", "p.description", "p.date_label", "p.location_label", "ifnull(json_extract(p.location, '$.address'), '')"] + (["p.original"] if user["role"] == "owner" else [])
            tests = [f"{column} LIKE ? ESCAPE '\\'" for column in columns]
            tests.append("p.id IN (SELECT photo_id FROM photo_people JOIN people ON person_id = people.id"
                         " WHERE name LIKE ? ESCAPE '\\')")
            tests.append("p.id IN (SELECT photo_id FROM comments WHERE text LIKE ? ESCAPE '\\')")
            tests.append("p.id IN (SELECT photo_id FROM event_photos JOIN events ON event_id = events.id WHERE events.name LIKE ? ESCAPE '\\')")
            texts, words = f"({' OR '.join(tests)})", [like] * len(tests)
            looks = shown(user, q, where, args) if config.find_contents else {}
        elif view == "place":
            with seen_by(user) as con:
                extra, more = at_place(con, user, value)
            where, args = f"{where} AND {extra}", args + more
        elif view == "unplaced":
            where, args = f"{where} AND p.location IS NULL AND CAST({unplaced(user)} AS TEXT) = ?", args + [value]
        elif view == "similar" and config.find_contents:  # the photo itself first, then those most like it
            source, _, which = value.partition("-")
            source = int(source) if source.isdecimal() and len(source) < 10 else 0
            with seen_by(user) as con:
                find(con, user, source)
                among = [row[0] for row in con.execute(f"SELECT p.id FROM photos p WHERE {where}", args)]
            ranked, sure = events.similar(source, among, user["role"] == "owner" and which != "all")
            ranked[source] = 9
        elif view == "event" and user["role"] == "owner":
            ids = [int(part) for part in value.split(",")[:2 * LARGEST] if part.isdecimal() and len(part) < 10]
            with seen_by(user) as con:
                rows = con.execute(f"SELECT p.id, p.original FROM photos p WHERE {where} AND p.id IN (SELECT value FROM json_each(?))"
                                   f" ORDER BY {SORTS['taken'].format('ASC')}", (json.dumps(ids),)).fetchall()
            rows.sort(key=lambda row: box(row["original"]))
            ranked = {row["id"]: -at for at, row in enumerate(rows)}
        elif view == "moment":  # an event that people put together; see timeline.py
            with db.read() as con:
                where, args = f"{where} AND p.id IN (SELECT photo_id FROM event_photos WHERE event_id = ?)", args + [timeline.real(con, number)]
        elif view == "deleted" and user["role"] == "owner":
            where = "p.id IN (SELECT photo_id FROM deleted)"
        elif view == "unnamed":  # photos with faces to name, or with `guesses` only those with a suggested name
            where = f"{where} AND p.id IN (SELECT photo_id FROM faces WHERE {to_name(user)})"
        else:
            extra = {"all": "1", "review": PENDING, "comments": TALKED, "undated": "p.date IS NULL", "videos": "p.seconds IS NOT NULL", "placeless": "p.location IS NULL",
                     "album": f"p.id IN (SELECT photo_id FROM album_photos JOIN albums ON albums.id = album_id WHERE album_id = ? AND {listed(user)})",
                     "year": "p.year = ?",
                     "decade": "p.year / 10 = ? / 10",  # 1960 for the 1960s
                     "person": "p.id IN (SELECT photo_id FROM photo_people WHERE person_id = ?)",
                     "face": "p.id IN (SELECT photo_id FROM faces WHERE NOT hidden AND group_id ="
                             " (SELECT group_id FROM faces WHERE id = ?))"}.get(view)
            if not extra:
                raise HTTPException(404, "That view was not found.")
            where, args = f"{where} AND {extra}", args + ([number] if "?" in extra else [])
        order, order_args, guessed = SORTS.get(sort, SORTS["taken"]).format("DESC" if down else "ASC"), [], 0
        with seen_by(user) as con:
            if q.strip():  # photos with the words in their details, and photos that show what the words say
                con.execute("CREATE TEMP TABLE shown (photo_id INTEGER PRIMARY KEY, fit REAL NOT NULL)")
                con.executemany("INSERT INTO shown VALUES (?, ?)", looks.items())
                if sort == "match":
                    order = f"{texts} DESC, (SELECT fit FROM shown WHERE photo_id = p.id) DESC, {SORTS['taken'].format('ASC')}"
                    order_args = words
                guessed = con.execute(f"SELECT count(*) FROM photos p WHERE {where} AND p.id IN (SELECT photo_id FROM shown)"
                                      f" AND NOT {texts}", args + words).fetchone()[0]
                where, args = f"{where} AND ({texts} OR p.id IN (SELECT photo_id FROM shown))", args + words
            if ranked is not None:
                con.execute("CREATE TEMP TABLE ranked (photo_id INTEGER PRIMARY KEY, fit REAL NOT NULL)")
                con.executemany("INSERT INTO ranked VALUES (?, ?)", ranked.items())
                where, order = f"{where} AND p.id IN (SELECT photo_id FROM ranked)", "(SELECT fit FROM ranked WHERE photo_id = p.id) DESC, p.id"
            if view == "comments" and not q.strip():  # the newest comment first
                order = "(SELECT max(id) FROM comments WHERE photo_id = p.id) DESC"
            hinted = set()
            if view == "unnamed" and not q.strip():
                hinted = with_guess(con, user)
                con.execute("CREATE TEMP TABLE hinted (photo_id INTEGER PRIMARY KEY)")
                con.executemany("INSERT INTO hinted VALUES (?)", [(i,) for i in hinted])
                order = f"p.id IN (SELECT photo_id FROM hinted) DESC, {SORTS['taken'].format('ASC')}, p.id"
                if value == "guesses":
                    where += " AND p.id IN (SELECT photo_id FROM hinted)"
            total = con.execute(f"SELECT count(*) FROM photos p WHERE {where}", args).fetchone()[0]
            rows = con.execute(
                "SELECT p.id, p.name, p.original, p.width, p.height, p.seconds, p.date, p.date_label, p.year, (SELECT count(*) FROM suggestions s"
                f" WHERE s.photo_id = p.id AND s.status = 'pending') AS pending, (SELECT count(*) FROM comments c WHERE c.photo_id = p.id AND {comments.new('photo', user['id'])})"
                f" AS new FROM photos p WHERE {where}"
                f" ORDER BY {order} LIMIT ? OFFSET ?", [*args, *order_args, max(1, min(limit, 500)), max(0, offset)])
            found = [dict(row) for row in rows]
            born = None
            if view == "person" and not q.strip() and sees_family(user):
                born = con.execute("SELECT born, died FROM people WHERE id = ?", (number,)).fetchone()
            for item in found:
                date, original = item.pop("date"), item.pop("original")
                if ranked is not None and user["role"] == "owner":
                    item["box"], item["date"] = box(original), json.loads(date) if date else None
                if view == "similar" and ranked is not None:
                    item["likely"] = item["id"] in sure
                    item["seen"] = bool(con.execute("SELECT 1 FROM contents WHERE photo_id = ? AND look IS NOT NULL", (item["id"],)).fetchone())
                if view == "unnamed":
                    item["guess"] = item["id"] in hinted
                if born and born["born"] and date:
                    item["age"] = dates.age_label(json.loads(born["born"]), json.loads(date), json.loads(born["died"] or "null"))
            if view == "face" and not q.strip():  # say which face in each photo it is
                where_is = {row["photo_id"]: dict(row) for row in con.execute(
                    "SELECT id, photo_id, x, y, w, h FROM faces WHERE NOT hidden AND group_id ="
                    " (SELECT group_id FROM faces WHERE id = ?) ORDER BY score", (number,))}
                for item in found:
                    item["face"] = where_is.get(item["id"])
            return {"total": total, "guessed": guessed, "photos": found}

    @app.get("/api/events")
    def found_events(_=Depends(owner)):
        """Groups of photos from different boxes that are probably of the same event, the surest first. See timeline.py for
        the events that people make themselves."""
        with db.read() as con:
            groups = events.waiting(con) if events in jobs else []
            photos = {row["id"]: row for row in con.execute(
                "SELECT id, original, date_label FROM photos WHERE id IN (SELECT value FROM json_each(?))",
                (json.dumps([i for group in groups for i in group.ids]),))}
        return [{"ids": group.ids, "best": group.pairs[0], "boxes": len({box(photos[i]["original"]) for i in group.ids}),
                 "dates": list(dict.fromkeys(photos[i]["date_label"] for i in group.ids if photos[i]["date_label"])),
                 "undated": sum(not photos[i]["date_label"] for i in group.ids)} for group in groups]

    @app.post("/api/events/done")
    def event_done(body: EventIds, _=Depends(owner)):
        with db.write() as con:
            events.answer(con, body.ids)

    @app.post("/api/events/again")
    def event_again(body: EventIds, _=Depends(owner)):
        with db.write() as con:
            events.ask_again(con, body.ids)

    def used_places(con, user: dict) -> list[dict]:
        """The places of the photos this person may see, for the Places page."""
        where, args = visible(user)
        rows = con.execute(f"SELECT p.location, p.location_label, count(*) AS count FROM photos p WHERE {where}"
                           " AND p.location IS NOT NULL GROUP BY p.location ORDER BY p.location", args)
        return places.together([tuple(row) for row in rows])

    def at_place(con, user: dict, name: str) -> tuple[str, list]:
        """SQL for the photos of a place on the Places page, by any of its names."""
        spots = used_places(con, user)
        spot = next((s for s in spots if s["name"] == name), None) or next((s for s in spots if name in s["also"]), None)
        return "p.location IN (SELECT value FROM json_each(?))", [json.dumps(spot["stored"] if spot else [])]

    def describe(place: dict) -> dict:
        """A place with the words that the screens show for it and for its pin."""
        return {**place, "label": places.label(place), "pin": places.pin_label(place),
                "central": bool(places.title(place) and places.town_at(place))}

    @app.get("/api/places")
    def find_places(q: str = "", user=Depends(signed_in)):
        """Places already used in photos this person may see, the latest first, then towns. Without a query, only the first."""
        where, args = visible(user)
        words = places.plain(q[:100]).replace(",", " ").split()
        with seen_by(user) as con:
            rows = con.execute(f"SELECT p.location, count(*) AS count FROM photos p WHERE {where} AND p.location IS NOT NULL"
                               " GROUP BY p.location ORDER BY max(p.modified_at) DESC", args).fetchall()
        used = {}  # pins with the same words, such as "Near Dayton, Ohio", are offered once
        for row in rows:
            place = describe(json.loads(row["location"]))
            text = " " + places.plain(f"{place['name']} {place.get('address', '')} {place['pin']}")
            if all(f" {word}" in text for word in words):
                same = used.setdefault((place["label"], place["pin"]), {**place, "used": 0})
                same["used"] += row["count"]
        found = list(used.values())[:8]
        pins = {(place["lat"], place["lon"]) for place in found if place["label"] == place["pin"]}
        return found + [describe({"name": "", "lat": town["lat"], "lon": town["lon"]}) for town in places.search(q)
                        if (town["lat"], town["lon"]) not in pins]

    @app.post("/api/places/address")
    def find_address(body: Address, user=Depends(signed_in)):
        """The pins that a typed address can have. Only the address is sent to the services that look it up."""
        if user["role"] != "owner" and not user["can_suggest"]:
            raise HTTPException(403, "The owner has turned off suggestions for you.")
        text = places.clean({"name": body.text})["name"]
        if not body.online:
            return {"choices": addresses.in_town(text, places.towns_in(text)), "problem": None}
        return lookup.find(text)

    def connected() -> None:
        if not claude.key:
            raise Refused("Claude is not connected yet. Set ANTHROPIC_API_KEY for the app on your server.")

    @app.get("/api/photos/{photo_id}/questions")
    def questions_asked(photo_id: int, user=Depends(owner)):
        """What the owner asked Claude about this photo, with the answers, and whether it is looking now."""
        with db.read() as con:
            find(con, user, photo_id)
        return asker.state(photo_id)

    @app.post("/api/photos/{photo_id}/questions")
    def ask_claude(photo_id: int, body: Question, user=Depends(owner)):
        """Ask Claude about this photo. Only the owner can, because it sends the photo and costs money."""
        connected()
        with db.read() as con:
            photo = find(con, user, photo_id)
        question = clean_text(body.question, 1000, "question")
        if not question:
            raise Refused("Type a question first.")
        with db.write():  # only for the history
            pass
        if not asker.start(photo, question):
            raise Refused("Claude is still answering your last question about this photo.")
        return asker.state(photo_id)

    @app.get("/api/photos/{photo_id}/find-location")
    def location_found(photo_id: int, user=Depends(owner)):
        """What Claude said about where this photo was taken, and whether it is looking now."""
        with db.read() as con:
            find(con, user, photo_id)
        return locator.state(photo_id)

    @app.post("/api/photos/{photo_id}/find-location")
    def find_location(photo_id: int, body: Hint, user=Depends(owner)):
        """Ask Claude where this photo was taken. Only the owner can, because it sends the photo and costs money."""
        connected()
        with db.read() as con:
            photo = find(con, user, photo_id)
        hint = clean_text(body.hint, 1000, "hint")
        with db.write():  # only for the history
            pass
        locator.start(photo, hint)
        return locator.state(photo_id)

    @app.get("/api/places/photos")
    def photos_of_a_place(name: str, user=Depends(signed_in)) -> list[int]:
        """The photos of a place, the oldest first, to flip through on its tile."""
        where, args = visible(user)
        with seen_by(user) as con:
            extra, more = at_place(con, user, name)
            return [row[0] for row in con.execute(
                f"SELECT p.id FROM photos p WHERE {where} AND {extra} ORDER BY {SORTS['taken'].format('ASC')}", args + more)]

    def unplaced(user: dict) -> str:
        """SQL for what photos without a place are grouped by: their original folder, which only the owner may see, or their year."""
        # rtrim takes away everything after the last slash.
        return "rtrim(p.original, replace(p.original, '/', ''))" if user["role"] == "owner" else "ifnull(p.year, '')"

    @app.get("/api/places/missing")
    def photos_without_a_place(user=Depends(signed_in)):
        """Groups of photos without a place that were probably taken together, with one photo of each."""
        where, args = visible(user)
        order = "count DESC, key COLLATE NOCASE" if user["role"] == "owner" else "key = '', key"
        with seen_by(user) as con:
            return [dict(row) for row in con.execute(
                f"SELECT CAST({unplaced(user)} AS TEXT) AS key, count(*) AS count, min(p.id) AS photo FROM photos p"
                f" WHERE {where} AND p.location IS NULL GROUP BY key ORDER BY {order}", args)]

    @app.get("/api/places/map")
    def place_map(response: Response, lat: float, lon: float, _=Depends(signed_in)):
        """What to draw on the little map of a place."""
        pin = places.clean({"lat": lat, "lon": lon})
        response.headers["Cache-Control"] = "private, max-age=86400"
        return maps.draw(pin["lat"], pin["lon"])

    @app.get("/api/photos/{photo_id}")
    def photo(photo_id: int, user=Depends(signed_in)):
        is_owner = user["role"] == "owner"
        with seen_by(user) as con:
            row = find(con, user, photo_id, deleted=True)
            result = {key: row[key] for key in ("id", "name", "width", "height", "seconds", "date_label", "source", "description",
                                                "added_at", "modified_at")}
            result["date"] = json.loads(row["date"]) if row["date"] else None
            if result["date"] and not is_owner:  # these days would give away a birthday
                result["date"] = {key: part for key, part in result["date"].items() if key not in ("first", "last")}
            result["location"] = describe(json.loads(row["location"])) if row["location"] else None
            result["people"] = library.people_of(con, photo_id)
            result["folder"] = row["path"].rsplit("/", 1)[0]
            if videos.needs_copy(row["path"]):
                result["playing"] = playing.state(con, photo_id)
            try:
                result["bytes"] = (config.library / row["path"]).stat().st_size
            except OSError:  # it is missing, which is listed as a problem
                result["bytes"] = None
            result["deleted"] = bool(con.execute("SELECT 1 FROM deleted WHERE photo_id = ?", (photo_id,)).fetchone())
            result["faces"] = [] if result["deleted"] else faces_in(con, user, photo_id, result["people"])
            result["comments"] = comments.listed(con, "photo", photo_id, user["id"])
            result["events"] = timeline.of_photo(con, photo_id)
            result["suggestions"] = []
            for s in con.execute(f"SELECT s.*, {profiles.SHOWN_NAME} AS name FROM suggestions s JOIN users ON users.id = user_id"
                                 " WHERE photo_id = ? ORDER BY s.id", (photo_id,)):
                value = json.loads(s["value"])
                shown = {"date": dates.label, "location": places.label, "age": age_text}.get(s["kind"], str)
                item = {"id": s["id"], "by": s["name"], "mine": s["user_id"] == user["id"], "kind": s["kind"],
                        "value": value, "status": s["status"], "at": s["created_at"], "face": s["face_id"], "everywhere": bool(s["everywhere"]),
                        "label": shown(value)}
                if s["kind"] == "location" and value:
                    item["value"] = describe(value)
                if is_owner and s["kind"] == "date" and s["status"] == "pending":
                    item["path"] = library.choose_path(con, value, row["source"], row["original"], photo_id)
                if is_owner and s["kind"] == "age" and s["status"] == "pending":
                    try:
                        item.update(from_age(con, row, value))
                    except (Refused, dates.BadDate) as error:
                        item["problem"] = str(error)
                result["suggestions"].append(item)
            if sees_family(user):
                result["ages"] = library.ages_in(con, photo_id, result["date"])
            if not is_owner:
                result["answers"] = answers(con, user, row, result["people"])
            if is_owner:
                result["problems"] = problems.listed(con, photo_id)
                result["original"], result["moved"] = row["original"], bool(row["moved"])
                result["albums"] = [r[0] for r in con.execute(
                    "SELECT album_id FROM album_photos WHERE photo_id = ?", (photo_id,))]
        return result

    def answers(con, user: dict, photo, people: list[str]) -> list[dict]:
        """What the user changed in a photo and the owner then decided otherwise, for a short note to them."""
        rows, found = {}, []
        for row in con.execute("SELECT * FROM suggestions WHERE photo_id = ? AND user_id = ? AND asked IS NOT NULL ORDER BY id",
                               (photo["id"], user["id"])):
            rows[row["kind"], row["asked"] if row["kind"] in ("person", "age") else None] = row  # only the latest answer counts
        for (kind, _), row in rows.items():
            if row["status"] not in ("approved", "declined") or (row["answered_at"] or 0) < time.time() - review.ANSWER_SHOWN:
                continue
            asked = json.loads(row["asked"])
            if kind in ("date", "location"):
                entered, kept = (dates if kind == "date" else places).label(asked), photo[f"{kind}_label"]
                if entered != kept:
                    found.append({"kind": kind, "asked": entered, "kept": kept})
            elif kind == "description":
                if asked != photo["description"]:
                    found.append({"kind": kind, "asked": asked, "kept": photo["description"]})
            elif kind == "person":
                kept = json.loads(row["value"]) if row["status"] == "approved" else ""
                if asked.lower() != kept.lower() and asked.lower() not in (name.lower() for name in people):
                    found.append({"kind": kind, "asked": asked, "kept": kept})
            elif row["status"] == "declined" and not photo["date"]:
                found.append({"kind": kind, "asked": age_text(asked), "kept": ""})
        return found

    def from_age(con, photo, value: dict) -> dict:
        """The date a photo gets from someone's age in it, and what follows from that."""
        if photo["date"]:
            raise Refused("This photo already has a date.")
        person = con.execute("SELECT name, born FROM people WHERE name = ?", (value["person"],)).fetchone()
        if not person or not person["born"]:
            raise Refused(f"Add a birth date for {value['person']} to work out the year.")
        date = dates.from_age(json.loads(person["born"]), value["age"])
        ages = library.ages_in(con, photo["id"], date)
        ages.pop(person["name"], None)
        return {"date": date, "date_label": dates.label(date), "ages": ages,
                "path": library.choose_path(con, date, photo["source"], photo["original"], photo["id"])}

    @app.get("/api/photos/{photo_id}/from-age")
    def date_from_age(photo_id: int, person: str, age: str, user=Depends(owner)):
        with db.read() as con:
            return from_age(con, find(con, user, photo_id), clean_value("age", {"person": person, "age": age}))

    @app.post("/api/photos/{photo_id}/path")
    def would_be(photo_id: int, body: Value, user=Depends(owner)):
        """Where a photo would be filed with this date."""
        with db.read() as con:
            row = find(con, user, photo_id)
            return {"path": library.choose_path(con, dates.clean(body.value), row["source"], row["original"], photo_id)}

    @app.get("/api/photos/{photo_id}/image")
    def image(photo_id: int, request: Request, size: str = "thumb"):
        """Pages ask for hundreds of these, so this does everything in one go."""
        with db.read() as con:
            user = who(con, request)
            if size not in SIZES:
                raise HTTPException(404)
            row = find(con, user, photo_id, deleted=True)
        try:
            picture, headers = library.picture(photo_id, row["path"], size, waiting=True), {"Cache-Control": KEEP}
        except Exception as error:
            library.not_shown(photo_id, error)
            raise HTTPException(500, problems.cause(error) or "The photo's file could not be shown.") from error
        if size == "full":  # these can be very large
            return FileResponse(picture, media_type="image/webp", headers=headers)
        return Response(picture.read_bytes(), media_type="image/webp", headers=headers)

    @app.get("/api/photos/{photo_id}/file")
    @app.get("/api/photos/{photo_id}/file/{name}")  # some browsers name a dragged photo after its address
    def download(request: Request, photo_id: int, name: str = "", v: str = "", user=Depends(signed_in)):
        """The photo's own file, for everyone who may see the photo. It is never made smaller, and a download that was
        broken off can go on. With `v`, which is new each time, a browser may use what it loaded a moment ago."""
        with db.read() as con:
            row = find(con, user, photo_id)
        if row["unwritten"] == 1:  # someone was named a moment ago
            library.write_file(photo_id)
        file = config.library / row["path"] if user["role"] == "owner" else library.file_to_give(photo_id, row["path"])
        if not v and request.headers.get("range", "bytes=0-").startswith("bytes=0-"):  # not to get ready for a drag, nor to go on
            history.start(history.Action("download", {"photo_id": photo_id}))
            history.by(user["id"])
            with db.write():  # only for the history
                pass
        return FileResponse(file, filename=row["name"], headers={"Cache-Control": "private, max-age=600" if v else "private, no-cache"})

    bundles: dict[str, tuple[int, list[int], float]] = {}  # who may download which photos together, and since when

    @app.post("/api/photos/download")
    def prepare_download(body: ManyIds, user=Depends(signed_in)):
        """An address to download several files from as one zip file. A browser only saves large files well from an
        address, which has no room for the numbers of thousands of photos."""
        ids = list(dict.fromkeys(body.ids))
        where, args = visible(user)
        with db.read() as con:
            paths = [row[0] for row in con.execute(
                f"SELECT p.path FROM photos p WHERE p.id IN (SELECT value FROM json_each(?)) AND {where}", (json.dumps(ids), *args))]
        if len(paths) < len(ids):
            raise HTTPException(404, "Some of these photos are not there any more. Reload the page and select them again.")
        size = 0
        for path in paths:
            try:
                size += (config.library / path).stat().st_size
            except OSError:  # it is named in the zip file
                pass
        now = time.time()
        for old in [key for key, (_, _, since) in bundles.copy().items() if since < now - 3600]:
            bundles.pop(old, None)
        key = secrets.token_urlsafe(16)
        bundles[key] = user["id"], ids, now
        return {"key": key, "size": size}

    @app.get("/api/downloads/{key}")
    def download_many(key: str, user=Depends(signed_in)):
        """The files of several photos as one zip file. Each is the same as in `download`."""
        user_id, ids, _ = bundles.get(key, (None, [], 0))
        if user_id != user["id"]:
            raise HTTPException(404, "This download is not there any more. Select the photos again.")
        history.start(history.Action("download_many", {"photo_ids": ids}))
        history.by(user["id"])
        with db.write():  # only for the history
            pass

        def files():
            for photo_id in ids:
                name = f"Photo {photo_id}"
                for last in (False, True):
                    try:
                        with db.read() as con:
                            row = find(con, user, photo_id)  # again, because a large download takes a while
                        name = row["name"]
                        if row["unwritten"] == 1:
                            library.write_file(photo_id)
                            with db.read() as con:
                                row = find(con, user, photo_id)
                        file = library.open_to_give(photo_id, row["path"], notes=user["role"] == "owner")
                    except Exception as error:
                        if isinstance(error, FileNotFoundError) and not last:  # it was filed under another date just now
                            continue
                        if not isinstance(error, HTTPException):
                            log.warning("Photo %s could not be put in a download: %s", photo_id, error)
                        file = None
                    yield name, file
                    break

        note = "These files could not be read, or are not shared with you any more:"
        return StreamingResponse(bundle.zipped(files(), note), media_type="application/zip", headers={
            "Content-Disposition": f'attachment; filename="PhotoCollab, {len(ids)} files.zip"', "Cache-Control": "private, no-store",
            "X-Accel-Buffering": "no"})

    @app.get("/api/photos/{photo_id}/video")
    def play(photo_id: int, user=Depends(signed_in)):
        """A video to watch in the page, which asks for it in parts. The same file as in `download`."""
        with db.read() as con:
            row = find(con, user, photo_id, deleted=True)
        if row["seconds"] is None:
            raise HTTPException(404, "That is not a video.")
        if videos.needs_copy(row["path"]):
            copy = library.copy_to_play(photo_id)
            if not copy.exists():
                raise HTTPException(404, "This video is not ready to play yet.")
            return FileResponse(copy, media_type="video/mp4", headers={"Cache-Control": "private, no-cache"}, stat_result=copy.stat())
        for path in (row["path"], None):
            try:
                if not path:  # it was filed under another date just now
                    with db.read() as con:
                        path = find(con, user, photo_id, deleted=True)["path"]
                file = config.library / path if user["role"] == "owner" else library.file_to_give(photo_id, path)
                # Browsers know both kinds by this name.
                return FileResponse(file, media_type="video/mp4", headers={"Cache-Control": "private, no-cache"}, stat_result=file.stat())
            except FileNotFoundError:
                pass
        raise HTTPException(404, "The video's file is missing.")

    @app.get("/api/photos/{photo_id}/video/state")
    def play_state(photo_id: int, user=Depends(signed_in)):
        """Whether a video that someone has open is ready to play. If it is not, it is the next one to be made ready."""
        with db.read() as con:
            row = find(con, user, photo_id, deleted=True)
            state = playing.state(con, photo_id) if row["seconds"] is not None and videos.needs_copy(row["path"]) else "ready"
        if state == "waiting" and playing.wanted != photo_id:
            playing.wanted = photo_id
            playing.hurry.set()
        return {"playing": state}

    def without_faces(photo) -> None:
        if photo["seconds"] is not None:
            raise Refused("Faces can only be marked in photos, not in videos.")

    # ---- faces -----------------------------------------------------------

    def faces_in(con, user: dict, photo_id: int, people: list[str]) -> list[dict]:
        where, args = visible(user, "o.photo_id")
        faces = [dict(row) for row in con.execute(
            "SELECT f.id, f.photo_id AS photo, f.group_id, x, y, w, h, name, (SELECT count(DISTINCT o.photo_id) FROM faces o"
            f" WHERE o.group_id = f.group_id AND NOT o.hidden AND {where}) AS photos FROM faces f"
            " LEFT JOIN people ON people.id = person_id WHERE f.photo_id = ? AND NOT hidden ORDER BY x", (*args, photo_id))]
        maybe = likely(con, user, [face["group_id"] for face in faces if not face["name"]])
        silent = {row[0] for row in con.execute(
            "SELECT id FROM faces WHERE photo_id = ? AND (quiet OR id IN (SELECT face_id FROM face_rejects))", (photo_id,))}
        add_guesses(faces, people, maybe, silent)
        return [{key: value for key, value in face.items() if key != "group_id"} for face in faces]

    def add_guesses(faces: list[dict], people: list[str], maybe: dict[int, list[str]], silent: set[int]) -> None:
        """Say who each unnamed face of one photo may be: someone it looks like and who is not in the photo already."""
        unnamed = [face for face in faces if not face["name"]]
        taken = {face["name"] for face in faces}
        loose = [name for name in people if name not in taken]  # from the photo's file, or typed before 0.9.55
        for face in faces:
            if face["name"] or face["id"] in silent:  # after one wrong name, or after clearing all, no more are suggested
                face["guess"] = None
                continue
            names = maybe.get(face["group_id"], [])
            if len(unnamed) == len(loose) == 1:
                names = [*names, loose[0]]
            face["guess"] = next((n for n in names if n not in taken), None)

    def to_name(user: dict) -> str:
        """SQL for the faces that still need an answer. A relative who suggested a name has given theirs."""
        return UNNAMED if user["role"] == "owner" else (
            f"{UNNAMED} AND faces.id NOT IN (SELECT face_id FROM suggestions WHERE face_id IS NOT NULL AND kind = 'person'"
            f" AND status = 'pending' AND user_id = {int(user['id'])})")

    def with_guess(con, user: dict) -> set[int]:
        """The photos in which a face that needs an answer has a suggested name."""
        return db.remember(con, ("with guess", user["id"]), lambda: find_guessed(con, user))

    def find_guessed(con, user: dict) -> set[int]:
        where, args = visible(user, "photo_id")
        waiting = {row["id"]: row["photo_id"] for row in con.execute(
            f"SELECT faces.id, photo_id FROM faces WHERE {to_name(user)} AND {where}", args)}
        photos, people = {}, {}
        for row in con.execute("SELECT f.id, f.photo_id, group_id, name FROM faces f LEFT JOIN people ON people.id = person_id"
                               " WHERE NOT hidden"):
            photos.setdefault(row["photo_id"], []).append(dict(row))
        for row in con.execute("SELECT photo_id, name FROM photo_people JOIN people ON people.id = person_id"):
            people.setdefault(row["photo_id"], []).append(row["name"])
        photos = {photo: photos[photo] for photo in set(waiting.values())}
        maybe = likely(con, user, list({face["group_id"] for faces in photos.values() for face in faces if not face["name"]}))
        silent = {row[0] for row in con.execute("SELECT face_id FROM face_rejects UNION SELECT id FROM faces WHERE quiet")}
        for photo, faces in photos.items():
            add_guesses(faces, people.get(photo, []), maybe, silent)
        return {photo for photo, faces in photos.items() if any(face["guess"] and face["id"] in waiting for face in faces)}

    @app.get("/api/faces/photos")
    def photos_to_name(guesses: bool = False, user=Depends(signed_in)):
        """The ids of all photos with faces that need an answer, those with a suggested name first."""
        where, args = visible(user)
        with seen_by(user) as con:
            first = with_guess(con, user)
            ids = [row[0] for row in con.execute(
                f"SELECT p.id FROM photos p WHERE {where} AND p.id IN (SELECT photo_id FROM faces WHERE {to_name(user)})"
                f" ORDER BY {SORTS['taken'].format('ASC')}, p.id", args)]
        return {"ids": [i for i in ids if i in first] + ([] if guesses else [i for i in ids if i not in first]),
                "all": len(ids), "guesses": len(first)}

    @app.get("/api/faces")
    def unnamed_faces(offset: int = 0, limit: int = 60, user=Depends(signed_in)):
        """One face of each person without a name, those in the most photos first."""
        where, args = visible(user, "photo_id")
        with seen_by(user) as con:
            total = con.execute(f"SELECT count(DISTINCT group_id) FROM faces WHERE {UNNAMED} AND {where}", args).fetchone()[0]
            # SQLite takes the other columns from the row that has the highest score.
            rows = [dict(row) for row in con.execute(
                f"SELECT id, photo_id, group_id, count(DISTINCT photo_id) AS photos, max(score) FROM faces WHERE {UNNAMED} AND {where}"
                " GROUP BY group_id ORDER BY photos DESC, group_id LIMIT ? OFFSET ?",
                [*args, max(1, min(limit, 500)), max(0, offset)])]
            maybe = likely(con, user, [row["group_id"] for row in rows])
        return {"total": total, "faces": [{"id": row["id"], "photos": row["photos"], "photo": row["photo_id"],
                                           "guess": next(iter(maybe.get(row["group_id"], [])), None)}
                                          for row in rows]}

    @app.get("/api/faces/{face_id}")
    def one_face(face_id: int, user=Depends(signed_in)):
        with seen_by(user) as con:
            face = find_face(con, user, face_id)
            photo = find(con, user, face["photo_id"])
            return next((f for f in faces_in(con, user, photo["id"], library.people_of(con, photo["id"])) if f["id"] == face_id),
                        None)

    @app.get("/api/faces/{face_id}/image")
    def face_image(face_id: int, user=Depends(signed_in)):
        with db.read() as con:
            face = find_face(con, user, face_id)
            path = find(con, user, face["photo_id"])["path"]
        return FileResponse(library.face_picture(face, path), media_type="image/webp",
                            headers={"Cache-Control": KEEP})

    def others_like(con, face, name: str) -> list[Item]:
        """The unnamed faces in other photos that get this name when a face is named everywhere."""
        rows = con.execute(f"SELECT id, photo_id FROM faces WHERE group_id = ? AND id != ? AND {MAY_BE_NAMED} ORDER BY photo_id",
                           (face["group_id"], face["id"], name, name))
        return [Item(row["photo_id"], row["id"], name) for row in rows]

    # Not the faces that were said in their own photo to be someone else, nor those in a photo where another face is
    # this person.
    MAY_BE_NAMED = (f"{UNNAMED} AND photo_id NOT IN (SELECT photo_id FROM deleted)"
                    " AND id NOT IN (SELECT face_id FROM face_rejects WHERE name = ? AND NOT everyone)"
                    " AND photo_id NOT IN (SELECT photo_id FROM faces JOIN people ON people.id = person_id WHERE name = ?)")

    def name_step(con, _, item: Item) -> tuple[bool, int | None]:
        """Name one more face of a group, unless something else was said about it meanwhile."""
        face = con.execute(f"SELECT * FROM faces WHERE id = ? AND NOT fixed AND {MAY_BE_NAMED}",
                           (item.ref, item.value, item.value)).fetchone()
        return (True, library.name_face(con, face, item.value)) if face else (False, None)

    @app.post("/api/faces/{face_id}/name")
    def name_face(face_id: int, body: FaceName, user=Depends(owner)):
        """Name a face in every photo that has it, or with `only` name or correct it in its own photo. The face itself
        is named at once, and the other photos follow as a task."""
        name, task = clean_name(body.name), None
        with library.change() as con:
            face = find_face(con, user, face_id)
            same = (face["name"] or "").lower() == name.lower()
            if body.only:
                return {"changes": [] if same else [library.name_one_face(con, face, name)], "task": None}
            if face["name"] and not same:
                raise Refused(f"This is {face['name']}. Take that name off the photo first.")
            changes, others = [], others_like(con, face, name)
            if not same:
                changes.append(library.name_face(con, face, name))
                con.execute("UPDATE faces SET fixed = 0 WHERE id = ?", (face_id,))  # it may be recognized elsewhere
            if others:
                task = tasks.add(con, "name", {"names": [name]}, others,
                                 (Item(face["photo_id"], face_id, name), changes[0]) if changes else None)
        tasks.hurry.set()
        return {"changes": changes, "task": task}

    @app.post("/api/faces/{face_id}/reject")
    def reject_name(face_id: int, body: NotThem, user=Depends(owner)):
        """Say that a face, or with `everyone` its whole group, is not this person, so that no more names are suggested for it."""
        name = clean_name(body.name)
        with db.write() as con:
            face = find_face(con, user, face_id)
            if face["name"]:
                raise Refused("That face already has a name.")
            ids = [row[0] for row in con.execute(
                f"SELECT id FROM faces WHERE {UNNAMED} AND " + ("group_id = ?" if body.everyone else "id = ?")
                + " AND id NOT IN (SELECT face_id FROM face_rejects WHERE name = ?)",
                (face["group_id"] if body.everyone else face_id, name))]
            con.executemany("INSERT INTO face_rejects VALUES (?, ?, ?)", [(i, name, body.everyone) for i in ids])
            return {"ids": ids}

    @app.post("/api/faces/unreject")
    def unreject_name(body: NotThemAfterAll, _=Depends(owner)):
        with db.write() as con:
            con.executemany("DELETE FROM face_rejects WHERE face_id = ? AND name = ?", [(i, body.name) for i in body.ids])

    @app.post("/api/faces/quiet")
    def clear_guesses(_=Depends(owner)):
        """Clear all suggested names. They are worked out when they are shown, so this keeps them from being suggested
        again for the faces without a name that are there now. Names that faces have do not change."""
        with db.write() as con:
            con.execute("UPDATE faces SET quiet = 1 WHERE person_id IS NULL AND NOT quiet")

    @app.delete("/api/faces/quiet")
    def suggest_again(_=Depends(owner)):
        with db.write() as con:
            con.execute("UPDATE faces SET quiet = 0 WHERE quiet")

    @app.post("/api/faces/{face_id}/hide")
    def hide_face(face_id: int, body: Hide, user=Depends(owner)):
        """Stop asking about a face, or about everyone who looks like it."""
        with db.write() as con:
            face = find_face(con, user, face_id)
            ids = [row[0] for row in con.execute(
                f"SELECT id FROM faces WHERE {UNNAMED} AND " + ("group_id = ?" if body.group else "id = ?"),
                (face["group_id"] if body.group else face_id,))]
            con.executemany("UPDATE faces SET hidden = 1 WHERE id = ?", [(i,) for i in ids])
            return {"ids": ids}

    @app.post("/api/faces/{face_id}/remove")
    def remove_face(face_id: int, user=Depends(owner)):
        """Take a face off its photo, such as a pattern that was taken for one."""
        with library.change() as con:
            change = library.remove_face(con, find_face(con, user, face_id))
        return {"changes": [change] if change else []}

    @app.post("/api/faces/{face_id}/unname")
    def unname_face(face_id: int, user=Depends(owner)):
        """Take the name off a face when it is not known yet who it is."""
        with library.change() as con:
            face = find_face(con, user, face_id)
            return {"changes": [library.unname_face(con, face)] if face["name"] else []}

    @app.delete("/api/faces/{face_id}")
    def forget_face(face_id: int, user=Depends(owner)):
        """Take back a face that the owner drew, before giving it a name."""
        with library.change() as con:
            library.forget_face(con, find_face(con, user, face_id))

    @app.post("/api/photos/{photo_id}/faces")
    def add_face(photo_id: int, box: Box, user=Depends(owner)):
        """Add a face that was not found, in a box that the owner drew. It is not recognized yet, so that this is quick."""
        with db.read() as con:
            photo = find(con, user, photo_id)
        without_faces(photo)
        w, h = min(box.w, 1 - box.x), min(box.h, 1 - box.y)
        if min(w * photo["width"], h * photo["height"]) < 10:
            raise Refused("That frame is too small.")
        return {"id": finder.add_drawn(photo_id, (box.x, box.y, w, h))}

    @app.post("/api/faces/{face_id}/recognize")
    def recognize_face(face_id: int, user=Depends(owner)):
        """Look at a face that the owner drew, and say who it could be."""
        with db.read() as con:
            find_face(con, user, face_id)
        clear = finder.recognize(face_id)
        face = one_face(face_id, user)
        return {"clear": clear, "name": face and face["name"], "guess": face and face["guess"]}

    @app.post("/api/photos/{photo_id}/faces/search")
    def find_more_faces(photo_id: int, user=Depends(owner)):
        """Look for faces in one photo again, harder than before."""
        shown = "SELECT id FROM faces WHERE photo_id = ? AND NOT hidden"
        with db.read() as con:
            without_faces(find(con, user, photo_id))
            before = {row[0] for row in con.execute(shown, (photo_id,))}
        finder.find_more(photo_id)
        with db.read() as con:
            return {"ids": [row[0] for row in con.execute(shown, (photo_id,)) if row[0] not in before]}

    @app.post("/api/faces/show")
    def show_faces(body: Faces, _=Depends(owner)):
        with db.write() as con:
            con.executemany("UPDATE faces SET hidden = 0 WHERE id = ?", [(i,) for i in body.ids])
            con.executemany("UPDATE photos SET unwritten = 1 WHERE id = (SELECT photo_id FROM faces WHERE id = ?"
                            " AND person_id IS NOT NULL)", [(i,) for i in body.ids])  # its box goes back into the file

    # ---- suggestions -----------------------------------------------------

    @app.post("/api/photos/{photo_id}/suggestions/{kind}")
    def suggest(photo_id: int, kind: str, body: Value, user=Depends(signed_in)):
        if kind not in ("date", "age", "location", "person", "description") or user["role"] == "owner":
            raise HTTPException(404)
        if not user["can_suggest"]:
            raise HTTPException(403, "The owner has turned off suggestions for you.")
        value = clean_value(kind, body.value)
        with db.write() as con:
            photo = find(con, user, photo_id)
            if kind == "person" and not body.face:
                raise Refused("Click a face in the photo to say who it is.")
            face = find_face(con, user, body.face) if kind == "person" else None
            if face and (face["photo_id"] != photo_id or face["name"]):
                raise Refused("That face already has a name.")
            if kind in (*ONE_ANSWER, "description"):  # a new one replaces this person's earlier one
                now = photo["description"] if kind == "description" else json.loads(photo[kind] or "null")
                earlier = con.execute("DELETE FROM suggestions WHERE photo_id = ? AND user_id = ? AND kind = ?"
                                      " AND status = 'pending'", (photo_id, user["id"], kind)).rowcount
                if value == now and earlier:  # back to what it really is
                    return
                if value == now and kind == "description":
                    raise Refused("That is already the description.")
            if kind == "location" and not value and not photo["location"]:
                raise Refused("This photo has no place to remove.")
            if kind == "age":
                if photo["date"]:
                    raise Refused("This photo already has a date.")
                if value["person"].lower() not in (name.lower() for name in library.people_of(con, photo_id)):
                    raise Refused(f"{value['person']} is not in this photo.")
                con.execute("DELETE FROM suggestions WHERE photo_id = ? AND user_id = ? AND kind = 'age' AND status = 'pending'"
                            " AND json_extract(value, '$.person') = ? COLLATE NOCASE", (photo_id, user["id"], value["person"]))
            if kind == "person":
                if con.execute("SELECT 1 FROM suggestions WHERE photo_id = ? AND kind = 'person' AND status = 'pending'"
                               " AND value = ? COLLATE NOCASE AND user_id = ? AND face_id IS ?",
                               (photo_id, json.dumps(value, ensure_ascii=False), user["id"], face["id"])).fetchone():
                    raise Refused(f"You already said that this is {value}.")
                # Another name for the same face replaces the one before.
                con.execute("DELETE FROM suggestions WHERE face_id = ? AND user_id = ? AND kind = 'person' AND status = 'pending'",
                            (face["id"], user["id"]))
            con.execute("INSERT INTO suggestions (photo_id, user_id, kind, value, status, created_at, face_id, everywhere, asked)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (photo_id, user["id"], kind, json.dumps(value, ensure_ascii=False),
                         "pending", time.time(), face["id"] if face else None,
                         bool(face and body.everywhere), json.dumps(value, ensure_ascii=False)))

    @app.delete("/api/suggestions/{suggestion_id}")
    def withdraw(suggestion_id: int, user=Depends(signed_in)):
        with db.write() as con:
            done = con.execute("DELETE FROM suggestions WHERE id = ? AND user_id = ? AND status = 'pending'",
                               (suggestion_id, user["id"]))
            if not done.rowcount:
                raise HTTPException(404, "That suggestion can no longer be withdrawn.")

    def set_aside(con, photo_id: int, answer: str) -> None:
        con.executemany("UPDATE suggestions SET status = 'declined', answered_at = ? WHERE photo_id = ? AND kind = ? AND status = 'pending'",
                        [(time.time(), photo_id, kind) for kind in ONE_ANSWER[answer]])

    def suggested(con, row):
        """What approving a suggestion as it is would save. For an age, that is a date."""
        value = json.loads(row["value"])
        if row["kind"] == "age":
            return from_age(con, con.execute("SELECT * FROM photos WHERE id = ?", (row["photo_id"],)).fetchone(), value)["date"]
        return value

    def approve(con, photo_id: int, chosen: list) -> dict:
        """Accept (suggestion, value) pairs for one photo and write them into its file."""
        change, new = library.snapshot(con, photo_id), {}
        people = library.people_of(con, photo_id)
        others, names = [], []  # the faces in other photos that get a name too
        for suggestion, value in chosen:
            answer = next((answer for answer, kinds in ONE_ANSWER.items() if suggestion["kind"] in kinds), None)
            if answer:
                new[answer] = value
                set_aside(con, photo_id, answer)
            elif suggestion["kind"] == "person":
                people.append(value)
                new["people"] = people
                if suggestion["face_id"] and con.execute(f"SELECT 1 FROM faces WHERE id = ? AND {UNNAMED}",
                                                         (suggestion["face_id"],)).fetchone():
                    library.set_face(con, suggestion["face_id"], value)
                    if suggestion["everywhere"]:
                        names.append(value)
                        others += others_like(con, con.execute("SELECT * FROM faces WHERE id = ?", (suggestion["face_id"],)).fetchone(), value)
                    else:
                        library.keep_apart(con, suggestion["face_id"])
            else:
                new["description"] = value
            kept = suggestion["value"] if suggestion["kind"] == "age" else json.dumps(value, ensure_ascii=False)
            con.execute("UPDATE suggestions SET status = 'approved', value = ?, answered_at = ? WHERE id = ?", (kept, time.time(), suggestion["id"]))
            if suggestion["kind"] == "person":  # others who said the same are answered too, unless about another face
                con.execute("UPDATE suggestions SET status = 'approved', answered_at = ? WHERE photo_id = ? AND kind = 'person' AND status = 'pending'"
                            " AND value = ? COLLATE NOCASE AND (face_id IS NULL OR face_id IS ?)", (time.time(), photo_id, kept, suggestion["face_id"]))
        path = library.update(con, photo_id, **new)
        task = tasks.add(con, "name", {"names": names}, others, (Item(photo_id), change)) if others else None
        tasks.hurry.set()
        return {"change": change, "path": path, "task": task}

    @app.post("/api/suggestions/{suggestion_id}/decide")
    def decide(suggestion_id: int, body: Decision, _=Depends(owner)):
        with library.change() as con:
            row = con.execute("SELECT * FROM suggestions WHERE id = ? AND status = 'pending'", (suggestion_id,)).fetchone()
            if not row:
                raise HTTPException(404, "That suggestion was already handled or withdrawn.")
            if body.approve:
                value = suggested(con, row) if body.value is None else body.value
                return approve(con, row["photo_id"], [(row, clean_value("date" if row["kind"] == "age" else row["kind"], value))])
            change = library.snapshot(con, row["photo_id"])
            con.execute("UPDATE suggestions SET status = 'declined', answered_at = ? WHERE id = ?", (time.time(), suggestion_id))
            return {"change": change}

    @app.post("/api/photos/{photo_id}/approve")
    def approve_all(photo_id: int, body: Ids, user=Depends(owner)):
        """Approve the listed suggestions, so none that arrived meanwhile slips through unseen."""
        with library.change() as con:
            find(con, user, photo_id)
            rows = con.execute("SELECT * FROM suggestions WHERE photo_id = ? AND status = 'pending' ORDER BY id",
                               (photo_id,)).fetchall()
            rows = [row for row in rows if row["id"] in body.ids]
            if len(rows) != len(set(body.ids)):
                raise Refused("The suggestions changed. Look at them again.")
            for kinds, name in ((ONE_ANSWER["date"], "dates"), (ONE_ANSWER["location"], "places"), (("description",), "descriptions")):
                if sum(row["kind"] in kinds for row in rows) > 1:
                    raise Refused(f"Choose one of the {name} first.")
            return approve(con, photo_id, [(row, suggested(con, row)) for row in rows])

    # ---- comments --------------------------------------------------------

    def talk_about(con, user: dict, place: str, place_id: int) -> None:
        """Checks that the user may see the photo or album that a conversation is about."""
        if place not in comments.PLACES:
            raise HTTPException(404)
        (find if place == "photo" else find_album)(con, user, place_id)

    def may_comment(user: dict) -> None:
        if user["role"] != "owner" and not user["can_comment"]:
            raise HTTPException(403, "The owner has turned off comments for you.")

    def new_comments(con, user: dict) -> int:
        """How many comments this user has not seen, on all photos and albums they can see."""
        photo, args = visible(user, "c.photo_id")
        return con.execute(f"SELECT (SELECT count(*) FROM comments c WHERE c.photo_id IS NOT NULL AND {photo} AND"
                           f" {comments.new('photo', user['id'])}) + (SELECT count(*) FROM comments c WHERE c.album_id IN"
                           f" (SELECT id FROM albums WHERE {listed(user)}) AND {comments.new('album', user['id'])})",
                           args).fetchone()[0]

    @app.get("/api/alerts")
    def alerts(user=Depends(signed_in)):
        """What is new for this user. The page asks for it every few seconds, so it has to be quick."""
        with db.read() as con:
            new = {"comments": new_comments(con, user), "messages": chats.unread(con, user["id"])}
            if user["role"] == "owner":
                new["resets"] = con.execute("SELECT count(*) FROM reset_asked").fetchone()[0]
            return new

    @app.get("/api/{place}s/{place_id}/comments")
    def conversation(place: str, place_id: int, user=Depends(signed_in)):
        with db.read() as con:
            talk_about(con, user, place, place_id)
            return comments.listed(con, place, place_id, user["id"])

    @app.post("/api/{place}s/{place_id}/comments")
    def add_comment(place: str, place_id: int, body: Comment, user=Depends(signed_in)):
        may_comment(user)
        with db.write() as con:
            talk_about(con, user, place, place_id)
            return {"id": comments.add(con, place, place_id, user["id"], body.text, body.reply_to)}

    @app.post("/api/{place}s/{place_id}/comments/seen")
    def comments_seen(place: str, place_id: int, body: Seen, user=Depends(signed_in)):
        with db.write() as con:
            talk_about(con, user, place, place_id)
            comments.seen(con, place, place_id, user["id"], body.last)

    @app.patch("/api/comments/{comment_id}")
    def edit_comment(comment_id: int, body: NewText, user=Depends(signed_in)):
        """Only the person who wrote it can change what it says. The owner can only remove it."""
        may_comment(user)
        with db.write() as con:
            said = con.execute("SELECT photo_id, album_id FROM comments WHERE id = ? AND user_id = ?", (comment_id, user["id"])).fetchone()
            if not said:
                raise HTTPException(404, "That comment was deleted.")
            talk_about(con, user, "photo" if said["photo_id"] else "album", said["photo_id"] or said["album_id"])
            comments.edit(con, comment_id, body.text)

    @app.delete("/api/comments/{comment_id}")
    def delete_comment(comment_id: int, user=Depends(signed_in)):
        """People can take back what they said themselves, and the owner can remove what anyone said."""
        with db.write() as con:
            if not con.execute("DELETE FROM comments WHERE id = ? AND (user_id = ? OR ?)", (comment_id, user["id"], user["role"] == "owner")).rowcount:
                raise HTTPException(404, "That comment was already deleted.")

    # ---- the owner's own changes -----------------------------------------

    def new_values(body: NewValues) -> dict:
        """What to change, checked. It is also kept for tasks, so it only has what JSON can hold."""
        new = {}
        if body.clear_date or body.date is not None:
            new["date"] = None if body.clear_date else dates.clean(body.date)
            if body.keep_time:
                new["keep_time"] = True
        if body.clear_location or body.location is not None:
            new["location"] = None if body.clear_location else places.clean(body.location)
        elif body.place_name is not None:
            new["place_name"] = places.clean({"lat": 0, "lon": 0, "name": body.place_name})["name"]
        if body.source is not None:
            new["source"] = clean_source(body.source)
        if body.description is not None:
            new["description"] = clean_text(body.description, 5000, "description")
        if body.remove_person:
            new["remove"] = body.remove_person
        return new

    def change_photo(con, photo, new: dict) -> tuple[int, str] | None:
        """Make a change from `new_values` to one photo. Returns the change and the path, or None if there is nothing to do."""
        photo_id, people = photo["id"], library.people_of(con, photo["id"])
        each = {key: new[key] for key in ("date", "location", "source", "description") if key in new}
        if new.get("keep_time"):
            each["date"] = dates.with_time_of(each["date"], json.loads(photo["date"]) if photo["date"] else None)
        if "place_name" in new:
            if not photo["location"]:
                return None
            each["location"] = places.clean({**json.loads(photo["location"]), "name": new["place_name"]})
        if "add" in new or "remove" in new:  # only tasks from before 0.9.55 add a name, as people are now named by their faces
            gone = new.get("remove", "").lower()
            each["people"] = [n for n in people if n.lower() != gone] + ([new["add"]] if "add" in new else [])
        if each == {"location": None} and photo["location_checked"] and not photo["location"]:
            return None  # there is no place to remove
        change = library.snapshot(con, photo_id)
        for answer in ONE_ANSWER:
            if new.get(answer):
                set_aside(con, photo_id, answer)
        if "location" in new and not new["location"]:  # nobody has to ask for that any more
            con.execute("UPDATE suggestions SET status = 'declined', answered_at = ? WHERE photo_id = ? AND kind = 'location'"
                        " AND value = 'null' AND status = 'pending'", (time.time(), photo_id))
        return change, library.update(con, photo_id, **each)

    @app.post("/api/photos/change")
    def change_photos(body: PhotoChange, user=Depends(owner)):
        """Change a few photos while the caller waits. For more there is /api/tasks/change."""
        new, changes, path = new_values(body), [], None
        for photo_id in dict.fromkeys(body.ids):
            with library.change() as con:  # one photo at a time, as each may move its file
                done = change_photo(con, find(con, user, photo_id), new)
            if done:
                changes.append(done[0])
                path = done[1]
        return {"changes": changes, "path": path}

    # ---- tasks: work on many photos, which goes on without the page ------

    KEPT_PHOTO = "SELECT * FROM photos WHERE id = ? AND id NOT IN (SELECT photo_id FROM deleted)"

    def change_step(con, what: dict, item: Item) -> tuple[bool, int | None]:
        photo = con.execute(KEPT_PHOTO, (item.photo_id,)).fetchone()
        done = change_photo(con, photo, what) if photo else None  # it may have been deleted meanwhile
        return (True, done[0]) if done else (False, None)

    def erase_step(con, _, item: Item) -> tuple[bool, None]:
        there = con.execute("SELECT 1 FROM deleted WHERE photo_id = ?", (item.photo_id,)).fetchone()  # or it was restored
        if there:
            library.erase(con, item.photo_id)
        return bool(there), None

    def undo_step(con, _, item: Item) -> tuple[bool, None]:
        there = con.execute("SELECT 1 FROM changes WHERE id = ?", (item.ref,)).fetchone()
        if there:
            library.undo(con, item.ref)
        return bool(there), None

    def back_step(con, what: dict, item: Item) -> tuple[bool, None]:
        """Undo what an earlier action changed in the file of one photo, unless it was changed again since."""
        return undoing.put_back_fields(con, library, what["action"], item.photo_id), None

    def rename_step(con, what: dict, item: Item) -> tuple[bool, None]:
        """Give a person their new name in one photo."""
        old, name, people = what["old"], what["name"], library.people_of(con, item.photo_id)
        if old.lower() not in (n.lower() for n in people):  # it was deleted for good, or they were taken off meanwhile
            return False, None
        con.execute("INSERT OR IGNORE INTO people (name) VALUES (?)", (name,))
        con.execute("UPDATE faces SET person_id = (SELECT id FROM people WHERE name = ?) WHERE photo_id = ?"
                    " AND person_id = ?", (name, item.photo_id, what["person"]))
        library.update(con, item.photo_id, renamed=(old, name), later=what.get("later", False), people=[name if n.lower() == old.lower() else n for n in people])
        return True, None

    def rename_last(con, what: dict, task_id: int | None) -> list[Item]:
        """What is left after a person has a new name in all photos, or the photos they were found in meanwhile."""
        old, name, person_id = what["old"], what["name"], what["person"]
        if old.lower() != name.lower():
            more = [Item(row[0]) for row in con.execute(
                "SELECT photo_id FROM photo_people WHERE person_id = ? AND photo_id NOT IN (SELECT photo_id FROM task_items"
                " WHERE task_id = ?)", (person_id, task_id))]
            if more:
                return more
            con.execute("DELETE FROM people WHERE id = ? AND id NOT IN (SELECT person_id FROM photo_people)", (person_id,))
        con.execute("UPDATE OR REPLACE face_rejects SET name = ? WHERE name = ?", (name, old))
        # Of two people who are one now, a face of the one may have been said not to be the other.
        con.execute("DELETE FROM face_rejects WHERE name = ? AND face_id IN (SELECT id FROM faces WHERE person_id ="
                    " (SELECT id FROM people WHERE name = ?))", (name, name))
        con.execute("UPDATE suggestions SET value = json_set(value, '$.person', ?) WHERE kind = 'age'"
                    " AND json_extract(value, '$.person') = ? COLLATE NOCASE", (name, old))
        return []

    tasks = Tasks(db, library, {"change": change_step, "name": name_step, "erase": erase_step, "undo": undo_step, "back": back_step,
                                "rename": rename_step}, {"rename": rename_last})
    app.state.tasks = tasks

    def at_place_later(con, ids: set[int], stored: list[str]) -> set[int]:
        """The photos of a place, once the tasks that are still saving places are done. `ids` are those that are there
        now and `stored` is how the place is stored in them. The next edit of the place then waits its turn for these."""
        for task_id, what in tasks.unfinished(con, "change"):
            if "location" not in what and "place_name" not in what:
                continue
            new = library._location_columns(what.get("location"))[0]
            waiting, there = set(), set()
            for row in con.execute("SELECT photo_id, state, location FROM task_items JOIN photos ON photos.id = photo_id WHERE task_id = ?", (task_id,)):
                if row["state"] == WAITING:
                    waiting.add(row["photo_id"])
                elif row["location"] and (row["location"] == new if "location" in what else json.loads(row["location"]).get("name") == what["place_name"]):
                    there.add(row["photo_id"])
            if what.get("place"):  # an edit of a whole place: its photos stay together, also those that are not done
                if ids & (waiting | there):
                    ids = ids | waiting | there
            elif "location" in what:
                ids = ids | waiting if new in stored else ids - waiting
        return ids

    @app.post("/api/tasks/change")
    def change_many(body: ChangeTask, user=Depends(owner)):
        new = new_values(body)
        if not new:
            raise Refused("There is nothing to change.")
        with db.write() as con:
            ids = dict.fromkeys(body.ids)
            if body.place is not None:
                where, args = at_place(con, user, body.place)
                ids = [row[0] for row in con.execute(f"SELECT p.id FROM photos p WHERE {visible(user)[0]} AND {where} ORDER BY p.id", args)]
                ids = sorted(at_place_later(con, set(ids), json.loads(args[-1])))
                new["place"] = True
            items = [Item(i) for i in ids if con.execute(KEPT_PHOTO, (i,)).fetchone()]
            if not items:
                raise HTTPException(404, "Those photos were not found.")
            task = tasks.add(con, "change", new, items)
        tasks.hurry.set()
        return {"task": task}

    @app.post("/api/tasks/erase")
    def erase_photos(body: ManyIds, _=Depends(owner)):
        """Delete photos for good, only those that were deleted before. The originals stay in the photo folder, but are not copied in again."""
        with db.write() as con:
            items = [Item(i) for i in dict.fromkeys(body.ids) if con.execute("SELECT 1 FROM deleted WHERE photo_id = ?", (i,)).fetchone()]
            if not items:
                raise HTTPException(404, "Those photos were not found in Recently deleted.")
            task = tasks.add(con, "erase", {}, items)
        tasks.hurry.set()
        return {"task": task}

    @app.post("/api/tasks/{task_id}/{action}")
    def tend_task(task_id: int, action: str, _=Depends(owner)):
        act = {"undo": tasks.undo, "stop": tasks.stop, "retry": tasks.retry, "close": tasks.close}.get(action)
        if not act:
            raise HTTPException(404)
        with db.write() as con:
            about = con.execute("SELECT action_id FROM tasks WHERE id = ?", (task_id,)).fetchone()
            history.about(about and about["action_id"])
            task = act(con, task_id) or task_id
        tasks.hurry.set()
        return {"task": task}

    @app.post("/api/photos/delete")
    def delete_photos(body: ManyIds, _=Depends(owner)):
        """Put photos aside, with everything known about them, until they are restored or deleted for good."""
        with db.write() as con:
            ids = [i for i in dict.fromkeys(body.ids) if con.execute(
                "INSERT OR IGNORE INTO deleted SELECT id, ? FROM photos WHERE id = ?", (time.time(), i)).rowcount]
        return {"ids": ids}

    @app.post("/api/photos/restore")
    def restore_photos(body: ManyIds, _=Depends(owner)):
        with db.write() as con:
            con.executemany("DELETE FROM deleted WHERE photo_id = ?", [(i,) for i in body.ids])
        finder.caught_up = False  # someone in them may have been named meanwhile

    @app.post("/api/undo")
    def undo(body: Ids, _=Depends(owner)):
        for change_id in reversed(body.ids):
            with library.change() as con:
                library.undo(con, change_id)

    @app.get("/api/history")
    def what_was_done(before: int | None = None, by: int | None = None, user=Depends(signed_in)):
        with db.read() as con:
            return undoing.listed(con, user, *(("1", []) if user["role"] == "owner" else visible(user, "photo_id")), before, by)

    @app.post("/api/history/{action_id}/undo")
    def undo_action(action_id: int, user=Depends(signed_in)):
        """Undo anything in the history. Users can only take back what still waits for the owner."""
        with library.change() as con:
            done = undoing.undo(con, library, tasks, action_id, user)
        tasks.hurry.set()
        if user["role"] == "owner":
            finder.caught_up = False  # someone in photos that are back may have been named meanwhile
        return done

    @app.patch("/api/people/{person_id}")
    def rename_person(person_id: int, body: Name, _=Depends(owner)):
        """Rename a person everywhere. Using another person's name joins the two."""
        name = clean_name(body.name)
        with library.change() as con:
            done = give_name(con, person_id, name)
        tasks.hurry.set()
        return done

    def name_now(con, person_id: int) -> str:
        """The name of a person, which is the new one if it is still being saved in their photos."""
        for _, what in tasks.unfinished(con, "rename"):
            if what["person"] == person_id:
                return what["name"]
        person = con.execute("SELECT name FROM people WHERE id = ?", (person_id,)).fetchone()
        if not person:
            raise HTTPException(404, "That person was not found.")
        return person["name"]

    def give_name(con, person_id: int, name: str, take: list[str] | None = None) -> dict:
        """Give a person a name in all their photos. If it is the name of someone else, the two become one, who also gets
        the dates, relationships and notes; see combine.py. Call it once inside `library.change()`, and then `hurry.set()`.

        Other names may still be being saved. Tasks about someone else do not matter, and names that are still to be given
        to faces become the new name. If this person, or the name, is part of another new name that is not in all photos
        yet, that one is finished first. Its files are then written afterwards."""
        task, joined = None, False
        called = name_now(con, person_id)
        there = con.execute("SELECT id FROM people WHERE name = ?", (name,)).fetchone()
        for task_id, what in tasks.unfinished(con, "rename"):
            if what["person"] == person_id and what["name"] == name and there:  # the same was asked twice
                return {"id": there["id"], "task": task_id}
            if called.lower() in (what["old"].lower(), what["name"].lower()) or name.lower() == what["old"].lower():
                tasks.settle(con, task_id)
        old = con.execute("SELECT * FROM people WHERE name = ?", (called,)).fetchone()
        if not old:
            raise HTTPException(404, "That person was not found.")
        person_id = old["id"]
        if name.lower() == old["name"].lower():
            con.execute("UPDATE people SET name = ? WHERE id = ?", (name, person_id))
        else:
            joined = not con.execute("INSERT OR IGNORE INTO people (name) VALUES (?)", (name,)).rowcount
            other = con.execute("SELECT * FROM people WHERE name = ?", (name,)).fetchone()
            new = combine.facts(old, other, combine.more_exact(old, other) if take is None else take)
            con.execute("UPDATE people SET born = ?, died = ? WHERE id = ? AND (born IS NOT ? OR died IS NOT ?)",
                        (new["born"], new["died"], other["id"], new["born"], new["died"]))
            relatives.join_family(con, person_id, other["id"])
            library.set_details(con, other["id"], new["description"], new["links"])
            name = other["name"]
        review.renamed(con, old["name"], name)
        tasks.renamed(con, old["name"], name)
        what = {"old": old["name"], "name": name, "person": person_id, "joined": joined}
        items = [Item(row[0]) for row in con.execute("SELECT photo_id FROM photo_people WHERE person_id = ? ORDER BY photo_id", (person_id,))]
        if items:  # the first photo at once, so that the person with the new name is there, and the others as a task
            rename_step(con, what, items[0])
        if items[1:]:
            task = tasks.add(con, "rename", what, items[1:], (items[0], None))
        else:
            rename_last(con, what, None)
        return {"id": con.execute("SELECT id FROM people WHERE name = ?", (name,)).fetchone()["id"], "task": task}

    def family_reader(user=Depends(signed_in)) -> dict:
        if not sees_family(user):
            raise HTTPException(403, "The owner has turned off family details for you.")
        return user

    def family_editor(user=Depends(family_reader)) -> dict:
        if user["role"] != "owner" and not user["can_suggest"]:
            raise HTTPException(403, "The owner has turned off making changes for you.")
        return user

    def as_seen(user: dict, person_id: int) -> tuple[dict, dict[str, str]]:
        """A person and their family as this user sees them, with what the user changed before."""
        with seen_by(user) as con:
            person = con.execute("SELECT * FROM people WHERE id = ?", (person_id,)).fetchone()
            if not person:
                raise HTTPException(404, "That person was not found.")
            return dict(person), {one["name"]: one["kind"] for one in relatives.family_of(con).get(person_id, [])}

    @app.put("/api/people/{person_id}")
    def edit_person(person_id: int, body: Person, user=Depends(family_editor)):
        """Set any of what is known about a person besides the name, all together or not at all. What is left out stays."""
        given, new = body.model_fields_set, {}
        for which, what in (("born", "birth date"), ("died", "death date")):
            if which in given:
                day = getattr(body, which)
                new[which] = dates.clean_life(day, what) if day is not None else None
        if body.family is not None:
            new["family"] = clean_family(body.family)
        if body.description is not None:
            new["description"] = clean_text(body.description, 2000, "description")
        if body.links is not None:
            new["links"] = clean_links(body.links)
        save_person(user, person_id, new)

    @app.put("/api/people/{person_id}/born")
    def set_birth_date(person_id: int, body: Birth, user=Depends(family_editor)):
        """Set or clear a birth date. It is kept here and never written into photos."""
        save_person(user, person_id, {"born": dates.clean_life(body.born) if body.born is not None else None})

    @app.put("/api/people/{person_id}/died")
    def set_death_date(person_id: int, body: Death, user=Depends(family_editor)):
        """Set or clear a death date, which is not written into photos either."""
        save_person(user, person_id, {"died": dates.clean_life(body.died, "death date") if body.died is not None else None})

    @app.put("/api/people/{person_id}/family")
    def set_family(person_id: int, body: Family, user=Depends(family_editor)):
        """Say who someone's relatives are, instead of those given before. This is not written into photos."""
        save_person(user, person_id, {"family": clean_family(body.family)})

    @app.put("/api/people/{person_id}/details")
    def set_details(person_id: int, body: Details, user=Depends(family_editor)):
        """Set the description and links of a person, which are then written into all their photos."""
        save_person(user, person_id, {"description": clean_text(body.description, 2000, "description"), "links": clean_links(body.links)})

    def clean_family(given: list[Relative]) -> dict[str, str]:
        family = {}
        for relative in given:
            name = clean_name(relative.name)
            if relative.kind not in relatives.BACK:
                raise Refused("Choose how they are related.")
            if name.lower() in (other.lower() for other in family):
                raise Refused(f"{name} is in the list twice.")
            family[name] = relative.kind
        return family

    @app.get("/api/people/same")
    def possible_duplicates(user=Depends(family_editor)):
        """Everyone whom the user knows about, and which of them may be the same person."""
        with seen_by(user) as con:
            known, family = people_known(con, user), relatives.family_of(con)
            pairs = [pair for pair in imports.duplicates(known, family) if not con.execute(  # nobody is twice in a photo
                "SELECT 1 FROM photo_people one JOIN photo_people other USING (photo_id) WHERE one.person_id = ? AND other.person_id = ?", pair).fetchone()]
            where, args = visible(user, "photo_id")
            faces = {}
            for row in con.execute(f"SELECT id, person_id FROM faces WHERE person_id IS NOT NULL AND NOT hidden AND {where} ORDER BY score DESC", args):
                faces.setdefault(row["person_id"], row["id"])
            return {"pairs": pairs, "people": [{"id": row["id"], "name": row["name"], "count": row["count"], "face": faces.get(row["id"]),
                                                "life": dates.life_label(*(json.loads(row[key] or "null") for key in combine.LIFE))} for row in known]}

    @app.get("/api/people/{person_id}/compare/{other_id}")
    def compare_people(person_id: int, other_id: int, user=Depends(family_editor)):
        """Two people beside each other, to see if they are the same and choose who stays."""
        with seen_by(user) as con:
            both = {person_id, other_id} & {row["id"] for row in people_known(con, user)}
            found = combine.compare(con, (person_id, other_id), *visible(user, "photo_id")) if len(both) == 2 else None
        if not found:
            raise HTTPException(404, "That person was not found.")
        return found

    @app.post("/api/people/{person_id}/combine")
    def combine_people(person_id: int, body: Combination, user=Depends(family_editor)):
        """Say that a person is the same as another one, who stays and gets everything of this one."""
        if person_id == body.keep:
            raise Refused("Choose two different people.")
        if user["role"] != "owner":
            with seen_by(user) as con:
                known = {row["id"]: row for row in people_known(con, user)}
            if not {person_id, body.keep} <= set(known):
                raise HTTPException(404, "That person was not found.")
            gone, keep = known[person_id], known[body.keep]
            take = combine.more_exact(gone, keep) if body.take is None else body.take
            combine.facts(gone, keep, take)
            with db.write() as con:
                review.change_person(con, user["id"], gone["name"], "combine", take, keep["name"])
            return {"id": body.keep, "task": None}
        with library.change() as con:
            name = name_now(con, body.keep)
            if name_now(con, person_id).lower() == name.lower():  # they are being made one already
                return {"id": con.execute("SELECT id FROM people WHERE name = ?", (name,)).fetchone()["id"], "task": None}
            done = give_name(con, person_id, name, body.take)
        tasks.hurry.set()
        return done

    def clean_links(links: list[str]) -> list[str]:
        links = list(dict.fromkeys(link.strip() for link in links if link.strip()))
        for link in links:
            if len(link) > 500 or not re.fullmatch(r"[A-Za-z][A-Za-z0-9+.-]*:[^\s\x00-\x1f\x7f]+", link):
                raise Refused(f"Enter whole links, starting with https://. This one is not: {link[:80]}")
        return links

    def save_person(user: dict, person_id: int, new: dict) -> None:
        """Save what is in `new` about a person, or let it wait for the owner. The rest stays as it is."""
        with db.read() as con:  # someone whose new name is still being saved has everything under that name already
            new_name = next((what["name"] for _, what in tasks.unfinished(con, "rename") if what["person"] == person_id), None)
            now = new_name and con.execute("SELECT id FROM people WHERE name = ?", (new_name,)).fetchone()
        moved = now and now["id"] != person_id
        person_id = now["id"] if now else person_id
        seen, before = as_seen(user, person_id)
        if moved and "family" in new:  # that page did not show the relatives they have now, so those stay
            new["family"] = {**before, **new["family"]}
        with db.write() as con:
            if user["role"] == "owner":
                seen = con.execute("SELECT * FROM people WHERE id = ?", (person_id,)).fetchone()
                if not seen:
                    raise HTTPException(404, "That person was not found.")
            life = {key: new[key] for key in ("born", "died") if key in new}
            if life:
                dates.check_life(**{key: json.loads(seen[key] or "null") for key in ("born", "died")} | life)
            if seen["name"].lower() in (name.lower() for name in new.get("family", {})):
                raise Refused(f"{seen['name']} cannot be their own relative.")
            if user["role"] != "owner":  # only what they changed, so that the owner can answer each thing by itself
                for which, day in life.items():
                    review.change_person(con, user["id"], seen["name"], which, day)
                if "family" in new:
                    old, now = ({name.lower(): (name, kind) for name, kind in them.items()} for them in (before, new["family"]))
                    for key in old | now:
                        if old.get(key, (None, None))[1] != now.get(key, (None, None))[1]:
                            name, kind = now.get(key, (old.get(key, ("",))[0], None))
                            review.change_person(con, user["id"], seen["name"], "family", kind, name)
                for kind, old in (("description", seen["description"]), ("links", json.loads(seen["links"]))):
                    if kind in new and new[kind] != old:
                        review.change_person(con, user["id"], seen["name"], kind, new[kind])
                return
            for which, day in life.items():
                con.execute(f"UPDATE people SET {which} = ? WHERE id = ?", (json.dumps(day) if day else None, person_id))
            if "description" in new or "links" in new:
                library.set_details(con, person_id, new.get("description", seen["description"]), new.get("links", json.loads(seen["links"])))
            if "family" in new:
                relatives.set_family(con, person_id, new["family"])
                library._drop_unused_people(con)

    drawn = [None]  # the last drawing with what it was made of, because a large tree takes seconds

    def drawing(links: list, order: list) -> dict:
        key = tuple(sorted(links)), tuple(order)
        last = drawn[0]
        if not last or last[0] != key:
            last = drawn[0] = key, tree.layout(links, order)
        return last[1]

    @app.get("/api/family-tree")
    def family_tree(user=Depends(family_reader)):
        """Everyone with a relationship, where they go in the drawing, and what waits for the owner."""
        with seen_by(user) as con:
            links = [tuple(row) for row in con.execute("SELECT person_id, kind, other_id FROM family")]
            family, people = relatives.family_of(con), {}
            where, args = visible(user, "f.photo_id")
            faces = {}
            # The newest photo in which the face is clear. Without a clear one, the clearest there is.
            for row in con.execute("SELECT f.person_id, f.id FROM faces f JOIN photos p ON p.id = f.photo_id WHERE NOT f.hidden"
                                   f" AND f.person_id IN (SELECT person_id FROM family) AND {where} ORDER BY f.score >= {CLEAR_FACE} DESC,"
                                   f" CASE WHEN f.score >= {CLEAR_FACE} THEN p.taken END DESC, f.score DESC, f.id", args):
                faces.setdefault(row["person_id"], row["id"])
            where, args = visible(user, "photo_id")
            counts = dict(tuple(row) for row in con.execute(f"SELECT person_id, count(*) FROM photo_people WHERE {where} GROUP BY person_id", args))
            for row in con.execute("SELECT id, name, born, died FROM people WHERE id IN (SELECT person_id FROM family)"):
                born, died = (json.loads(row[key] or "null") for key in ("born", "died"))
                people[row["id"]] = {"id": row["id"], "name": row["name"], "life": dates.life_label(born, died), "face": faces.get(row["id"]),
                                     "count": counts.get(row["id"], 0), "family": family.get(row["id"], []), "sort": born["y"] if born else 9999}
            order = sorted(people, key=lambda i: (people[i].pop("sort"), people[i]["name"].lower(), i))
            return drawing(links, order) | {"people": list(people.values()), "waiting": review.people(con, user["id"]),
                                                "answers": [] if user["role"] == "owner" else review.people_answers(con, user["id"]),
                                                "imports": imports.waiting(con, user["id"]), "refused": imports.refused(con, user["id"]),
                                                "undoable": imports.undoable(con) if user["role"] == "owner" else []}

    # ---- family trees from files -----------------------------------------

    trees = imports.Files()

    def people_known(con, user: dict) -> list[dict]:
        """The people whom this user knows about, with how many photos and from which years. Those who are only in photos that
        the user cannot see are not given away."""
        where, args = visible(user)
        rows = [dict(row) for row in con.execute(
            "SELECT people.*, count(p.id) AS count, min(p.year) AS first, max(p.year) AS last FROM people LEFT JOIN photo_people ON person_id = people.id"
            f" LEFT JOIN photos p ON p.id = photo_id AND {where} GROUP BY people.id ORDER BY people.name COLLATE NOCASE", args)]
        family = {row[0] for row in con.execute("SELECT person_id FROM family")}
        return [row for row in rows if user["role"] == "owner" or row["count"] or row["id"] in family]

    def planned(con, user: dict, body: TreeImport) -> tuple[imports.Opened, imports.Plan, list]:
        """What an import would do, for what this user sees now."""
        opened = trees.get(user["id"], body.token)
        known, family = people_known(con, user), relatives.family_of(con)
        taken = {row["name"].lower() for row in con.execute("SELECT name FROM people")}  # also of those who are not given away
        if user["role"] != "owner":
            # What another user entered is not here yet, but would become the same person with the same name.
            taken |= {name.lower() for row in con.execute("SELECT person, other FROM main.person_changes WHERE status = 'pending'") for name in row if name}
        return opened, imports.make_plan(opened.tree, known, taken, family, body.same, body.reach), known

    @app.post("/api/family-tree/file")
    async def open_tree(request: Request, name: str = "", user=Depends(family_editor)):
        """Read a GEDCOM file and say what importing it would do. Nothing is changed yet."""
        data = bytearray()
        async for part in request.stream():
            data += part
            if len(data) > gedcom.FILE_BYTES:
                raise Refused(f"That file is too large. Choose one under {gedcom.FILE_BYTES // 1_000_000} MB.")

        def look():
            tree = gedcom.read(bytes(data))
            token = trees.add(user["id"], clean_text(name, 200, "file name") or "family tree", tree)
            with seen_by(user) as con:
                opened, plan, known = planned(con, user, TreeImport(token=token))
            return {"token": token, "file": opened.name, "everyone": imports.everyone(tree), **imports.shown(tree, plan, known)}

        return await run_in_threadpool(look)

    @app.post("/api/family-tree/plan")
    def plan_import(body: TreeImport, user=Depends(family_editor)):
        with seen_by(user) as con:
            opened, plan, known = planned(con, user, body)
        return imports.shown(opened.tree, plan, known)

    @app.post("/api/family-tree/import")
    def import_tree(body: TreeImport, user=Depends(family_editor)):
        """Save the people, dates and relationships of a file, or for a user, let them wait for the owner."""
        if user["role"] == "owner":
            with db.write() as con:
                opened, plan, _ = planned(con, user, body)
                return {"id": imports.save(con, user["id"], opened.name, plan)}
        with seen_by(user) as con:
            opened, plan, _ = planned(con, user, body)
        with db.write() as con:
            return {"id": imports.suggest(con, user["id"], opened.name, plan)}

    @app.post("/api/family-tree/imports/{import_id}/decide")
    def decide_import(import_id: int, body: Approval, _=Depends(owner)):
        with db.write() as con:
            return {"skipped": imports.decide(con, import_id, body.approve)}

    @app.post("/api/family-tree/imports/{import_id}/undo")
    def undo_import(import_id: int, _=Depends(owner)):
        with db.write() as con:
            history.about(imports.undo(con, import_id))

    @app.get("/api/review/imports")
    def imports_to_review(user=Depends(owner)):
        with db.read() as con:
            return imports.waiting(con, user["id"])

    @app.get("/api/review/people")
    def people_to_review(import_id: int | None = None, user=Depends(owner)):
        with db.read() as con:
            return review.people(con, user["id"], import_id)

    def waiting_change(con, change_id: int):
        row = con.execute("SELECT * FROM person_changes WHERE id = ? AND status = 'pending'", (change_id,)).fetchone()
        if not row:
            raise HTTPException(404, "That change no longer waits.")
        return row

    @app.post("/api/people/changes/{change_id}/decide")
    def decide_person(change_id: int, body: PersonDecision, _=Depends(owner)):
        """Approve what a user changed about a person, as it is or with another value, or ignore it."""
        done = None
        with library.change() as con:
            row = waiting_change(con, change_id)
            value, kind = json.loads(row["value"]), row["kind"]
            if body.approve and kind == "combine":
                gone, keep = (con.execute("SELECT * FROM people WHERE name = ?", (row[key],)).fetchone() for key in ("person", "other"))
                if not gone or not keep:
                    raise Refused(f"{row['person'] if not gone else row['other']} is not known yet. First approve who they are related to.")
                review.decide_person(con, row, True, value)
                done = give_name(con, gone["id"], keep["name"], value)
            elif body.approve and body.value is not None:
                if kind in ("born", "died"):
                    value = dates.clean_life(body.value, "birth date" if kind == "born" else "death date")
                elif kind == "family" and (not isinstance(body.value, str) or body.value not in relatives.BACK):
                    raise Refused("Choose how they are related.")
                elif kind == "links" and not (isinstance(body.value, list) and len(body.value) <= 20):
                    raise Refused("Enter up to 20 links.")
                elif kind == "description" and not isinstance(body.value, str):
                    raise Refused("Enter a description.")
                else:
                    value = clean_links(body.value) if kind == "links" else clean_text(body.value, 2000, "description") if kind == "description" else body.value
            if not done:
                review.decide_person(con, row, body.approve, value)
        tasks.hurry.set()
        return done

    @app.delete("/api/people/changes/{change_id}")
    def withdraw_person(change_id: int, whole: bool = False, user=Depends(signed_in)):
        """Take back what still waits for the owner. With `whole`, the number is that of an import, and all of it is taken back."""
        with db.write() as con:
            if whole:
                if not con.execute("DELETE FROM person_changes WHERE import_id = ? AND user_id = ? AND status = 'pending'", (change_id, user["id"])).rowcount:
                    raise HTTPException(404, "That import no longer waits.")
                con.execute("UPDATE tree_imports SET status = 'undone' WHERE id = ?", (change_id,))
                return
            if waiting_change(con, change_id)["user_id"] != user["id"]:
                raise HTTPException(404, "That change no longer waits.")
            con.execute("DELETE FROM person_changes WHERE id = ?", (change_id,))

    # ---- albums ----------------------------------------------------------

    def album_name(con, name: str, maker: int | None, album_id: int = 0) -> str:
        """A name that no other album of the same maker has. Other people's albums are not given away."""
        name = clean_name(name)
        if con.execute("SELECT 1 FROM albums WHERE name = ? AND user_id IS ? AND id != ?", (name, maker, album_id)).fetchone():
            raise Refused("There is already an album with that name.")
        return name

    def fill_album(con, user: dict, album_id: int, photos: list[int]) -> None:
        """Add photos, of which a user can only add those they may see."""
        where, args = ("1", []) if user["role"] == "owner" else visible(user)
        con.executemany(f"INSERT OR IGNORE INTO album_photos SELECT ?, p.id FROM photos p WHERE p.id = ? AND {where}",
                        [(album_id, photo_id, *args) for photo_id in photos])

    def album_maker(user=Depends(signed_in)) -> dict:
        if user["role"] != "owner" and not user["can_make_albums"]:
            raise HTTPException(403, "The owner has turned off making albums for you.")
        return user

    def own_album(con, user: dict, album_id: int):
        """An album this user may change: any for the owner, and for others those they made."""
        album = con.execute("SELECT * FROM albums WHERE id = ?", (album_id,)).fetchone()
        if user["role"] != "owner" and (not album or album["user_id"] != user["id"]):
            raise HTTPException(403, "You can only change albums that you made.")
        if not album:
            raise HTTPException(404, "That album was not found.")
        return album

    @app.post("/api/albums")
    def add_album(body: NewAlbum, user=Depends(album_maker)):
        maker = None if user["role"] == "owner" else user["id"]
        with db.write() as con:
            album_id = con.execute("INSERT INTO albums (name, created_at, user_id) VALUES (?, ?, ?)",
                                   (album_name(con, body.name, maker), time.time(), maker)).lastrowid
            fill_album(con, user, album_id, body.add)
        return {"id": album_id}

    def find_album(con, user: dict, album_id: int):
        """An album the user may see."""
        album = con.execute(f"SELECT * FROM albums WHERE id = ? AND {listed(user)}", (album_id,)).fetchone()
        if not album:
            raise HTTPException(404, "That album was not found.")
        return album

    @app.get("/api/albums/{album_id}")
    def album(album_id: int, user=Depends(signed_in)):
        with seen_by(user) as con:
            row = find_album(con, user, album_id)
            return {"id": album_id, "name": row["name"], "details": row["details"],
                    "comments": comments.listed(con, "album", album_id, user["id"])}

    @app.patch("/api/albums/{album_id}")
    def change_album(album_id: int, body: AlbumChange, user=Depends(album_maker)):
        if body.users is not None and user["role"] != "owner":
            raise HTTPException(403, "Only the owner can choose who sees an album.")
        with db.write() as con:
            album = own_album(con, user, album_id)
            if user["role"] != "owner":  # the maker sees it at once, and everyone else after the owner approved it
                name = None if body.name is None else album_name(con, body.name, user["id"], album_id)
                where, args = visible(user)
                seen = [i for i in dict.fromkeys(body.add) if con.execute(f"SELECT 1 FROM photos p WHERE p.id = ? AND {where}", (i, *args)).fetchone()]
                details = None if body.details is None else clean_text(body.details, 5000, "details")
                return review.change_album(con, album, user["id"], {"name": name, "details": details}, seen, body.remove)
            if body.name is not None:
                con.execute("UPDATE albums SET name = ? WHERE id = ?",
                            (album_name(con, body.name, album["user_id"], album_id), album_id))
            if body.details is not None:
                con.execute("UPDATE albums SET details = ? WHERE id = ?", (clean_text(body.details, 5000, "details"), album_id))
            if body.users is not None:
                con.execute("DELETE FROM album_users WHERE album_id = ? AND user_id NOT IN (SELECT value FROM json_each(?))",
                            (album_id, json.dumps(body.users)))
                con.executemany("INSERT OR IGNORE INTO album_users SELECT ?, id FROM users WHERE id = ? AND role = 'relative' AND id IS NOT ?",
                                [(album_id, user_id, album["user_id"]) for user_id in set(body.users)])
            fill_album(con, user, album_id, body.add)
            con.executemany("DELETE FROM album_photos WHERE album_id = ? AND photo_id = ?",
                            [(album_id, photo_id) for photo_id in body.remove])

    @app.delete("/api/albums/{album_id}")
    def delete_album(album_id: int, user=Depends(album_maker)):
        with db.write() as con:
            album = own_album(con, user, album_id)
            if user["role"] != "owner":
                return review.delete_album(con, album, user["id"])
            con.execute("DELETE FROM albums WHERE id = ?", (album_id,))

    @app.delete("/api/albums/{album_id}/changes")
    def withdraw_album(album_id: int, user=Depends(album_maker)):
        """Take back what still waits for the owner."""
        with db.write() as con:
            own_album(con, user, album_id)
            con.execute("DELETE FROM album_changes WHERE album_id = ? AND user_id = ? AND status = 'pending'", (album_id, user["id"]))

    @app.get("/api/review/albums")
    def albums_to_review(_=Depends(owner)):
        with db.read() as con:
            return review.albums(con)

    @app.post("/api/albums/{album_id}/decide")
    def decide_album(album_id: int, body: AlbumDecision, user=Depends(owner)):
        """Approve some of the changes that wait for an album, and ignore others. Changes that arrived meanwhile keep waiting."""
        with db.write() as con:
            album = own_album(con, user, album_id)
            review.decide_album(con, album, body.approve, body.ignore,
                                {"name": None if body.name is None else album_name(con, body.name, album["user_id"], album_id),
                                 "details": None if body.details is None else clean_text(body.details, 5000, "details")})

    # ---- events that people put together; see timeline.py -------------------

    def event_maker(user=Depends(signed_in)) -> dict:
        if user["role"] != "owner" and not user["can_suggest"]:
            raise HTTPException(403, "The owner has turned off suggestions for you.")
        return user

    def find_event(con, user: dict, event_id: int):
        """An event the user knows about, as they see it."""
        event_id = timeline.real(con, event_id)
        where, args = visible(user, "photo_id")
        event = con.execute(f"SELECT * FROM events WHERE id = ? AND {timeline.shown_to(user, where)}",
                            [event_id] + ([] if user["role"] == "owner" else args)).fetchone()
        if not event:
            raise HTTPException(404, "That event was not found.")
        return event

    def event_value(con, user: dict, body: EventChange) -> dict:
        """What is new in an event, checked, and only with photos that the user may see."""
        value, given = {}, body.model_fields_set
        if body.name is not None:
            value["name"] = clean_text(body.name, 100, "name")
            if not value["name"]:
                raise Refused("Give the event a name.")
        if body.details is not None:
            value["details"] = clean_text(body.details, 5000, "details")
        if "date" in given:
            value["date"] = dates.clean(body.date) if body.date else None
        where, args = visible(user)
        for key in ("add", "remove"):
            if asked := getattr(body, key):
                value[key] = [row[0] for row in con.execute(f"SELECT p.id FROM photos p WHERE {where} AND p.id IN (SELECT value FROM json_each(?))"
                                                            " ORDER BY p.id", [*args, json.dumps(asked)])]
        return value

    @app.get("/api/timeline")
    def all_events(user=Depends(signed_in)):
        with seen_by(user) as con:
            return {"events": timeline.listed(con, user, *visible(user)), "answers": [] if user["role"] == "owner" else timeline.answers(con, user["id"])}

    @app.post("/api/timeline")
    def add_event(body: NewEvent, user=Depends(event_maker)):
        with db.write() as con:
            value = event_value(con, user, body)
            if not value["add"]:
                raise Refused("Choose the photos of this event first.")
            return {"id": timeline.add(con, None, value) if user["role"] == "owner" else timeline.ask_new(con, user["id"], value)}

    @app.patch("/api/timeline/{event_id}")
    def change_event(event_id: int, body: EventChange, user=Depends(event_maker)):
        """Gives the photos that were not in the event yet, so that adding them can be undone."""
        with seen_by(user) as con:
            event_id = find_event(con, user, event_id)["id"]
        with db.write() as con:
            value = event_value(con, user, body)
            if user["role"] == "owner":
                return {"added": timeline.change(con, event_id, value)}
            still_there(con, user, event_id)
            return {"added": timeline.ask_change(con, user["id"], event_id, value)}

    def still_there(con, user: dict, event_id: int) -> None:
        """Between reading and writing, the owner may have answered or deleted it."""
        if not (timeline.waits(con, user["id"], event_id) or con.execute("SELECT 1 FROM events WHERE id = ?", (event_id,)).fetchone()):
            raise HTTPException(404, "That event was not found.")

    @app.delete("/api/timeline/{event_id}")
    def delete_event(event_id: int, user=Depends(event_maker)):
        """The photos stay. Users can only delete events that they made."""
        with seen_by(user) as con:
            event = find_event(con, user, event_id)
            if user["role"] != "owner" and event["user_id"] != user["id"]:
                raise HTTPException(403, "You can only delete events that you made.")
        with db.write() as con:
            if user["role"] == "owner":
                return timeline.change(con, event["id"], {"delete": True})
            still_there(con, user, event["id"])
            timeline.ask_delete(con, user["id"], event["id"])

    @app.delete("/api/timeline/{event_id}/changes")
    def withdraw_event(event_id: int, user=Depends(event_maker)):
        """Take back all that waits for the owner in one event. That can be the whole event."""
        with db.write() as con:
            if row := timeline.waits(con, user["id"], event_id):
                con.execute("DELETE FROM event_changes WHERE id = ?", (row["id"],))

    @app.get("/api/review/events")
    def events_to_review(_=Depends(owner)):
        with db.read() as con:
            return timeline.to_review(con)

    @app.post("/api/timeline/changes/{change_id}/decide")
    def decide_event(change_id: int, body: EventDecision, user=Depends(owner)):
        with db.write() as con:
            row = con.execute("SELECT * FROM event_changes WHERE id = ? AND status = 'pending'", (change_id,)).fetchone()
            if not row:
                raise Refused("That change does not wait any more.")
            other = event_value(con, user, EventChange(**body.model_dump(include=body.model_fields_set & set(timeline.FIELDS))))
            return {"id": timeline.decide(con, row, body.approve, other, body.skip)}

    # ---- messages between users -------------------------------------------

    chats.add_routes(app, db, signed_in)

    @app.post("/api/scan")
    def scan(_=Depends(owner)):
        with db.write():  # only for the history
            pass
        threading.Thread(target=library.scan, daemon=True).start()

    @app.post("/api/retry")
    def retry(_=Depends(owner)):
        """Try the files again that something went wrong with. The other jobs look for work by themselves."""
        library.retry_failed()
        pictures.upto = enlarged.upto = 0
        inbox.again()
        for job in (*jobs, playing):
            job.hurry.set()
        threading.Thread(target=library.scan, daemon=True).start()

    @app.get("/api/problems")
    def all_problems(task: int | None = None, _=Depends(owner)):
        """All files that something went wrong with, or all photos of a task."""
        with db.read() as con:
            return {"files": problems.listed(con) if task is None else tasks.failed(con, task)}

    @app.get("/api/problem")
    def one_problem(kind: str, ref: str, _=Depends(owner)):
        """Exactly what went wrong with one file."""
        with db.read() as con:
            found = problems.details(con, kind, ref)
        if not found:
            raise HTTPException(404, "This problem is not there any more.")
        return found

    @app.get("/healthz")
    def health():
        return {"ok": True}

    @app.get("/")
    def page():
        text = (STATIC / "index.html").read_text()
        for file, version in versions.items():
            text = text.replace(f'"{file[1:]}"', f'"{file[1:]}?{version}"')
        return HTMLResponse(text)

    app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
    return app
