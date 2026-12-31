"""Asks Claude about one photo, with the owner's own key. Used by locate.py and questions.py.

The photo goes to Anthropic as a picture without any of the file's details in it. Only the owner can ask, because it sends
the photo and costs money.
"""
import base64
import io
import json
import logging
import threading

from PIL import Image, ImageOps

from . import problems, videos
from .config import Config

log = logging.getLogger("photocollab")
SECONDS = 180  # to wait for an answer
# The longest side that Claude looks at; it makes larger pictures smaller itself. The other limit is what a picture may
# weigh, 10 MB as text. See https://platform.claude.com/docs/en/build-with-claude/vision
LONGEST, HEAVIEST = 2576, 7_000_000


def picture_of(path) -> bytes:
    """A JPEG made from the full photo, with as much detail as Claude can use."""
    with videos.still(path) if videos.is_video(path) else Image.open(path) as image:
        image = ImageOps.exif_transpose(image).convert("RGB")
    image.info = {}  # such as a comment in the file, which would be saved again
    image.thumbnail((LONGEST, LONGEST), Image.Resampling.LANCZOS)
    for quality in (92, 80, 60):
        data = io.BytesIO()
        image.save(data, "JPEG", quality=quality, subsampling=0)
        if data.tell() <= HEAVIEST:
            break
    return data.getvalue()


class Failed(Exception):
    """There is no answer; the message is shown to the owner."""


class Claude:
    def __init__(self, config: Config):
        self.key, self.model, self.library = config.anthropic_api_key, config.claude_model, config.library
        self.http_client = None  # only the tests set this

    def picture(self, photo: dict) -> dict:
        data = base64.b64encode(picture_of(self.library / photo["path"])).decode()
        return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}}

    def ask(self, task: str, schema: dict, messages: list) -> dict:
        """The answer to the last message, in the form of `schema`, or `Failed` with the reason."""
        try:
            import anthropic  # only here, because it takes a second to load and most never use it
        except ImportError:
            raise Failed("This copy of PhotoCollab was built without what it needs to ask Claude. See requirements-claude.txt.") from None
        client = anthropic.Anthropic(api_key=self.key, timeout=SECONDS, max_retries=1, http_client=self.http_client)
        try:
            response = client.beta.messages.create(
                model=self.model, max_tokens=16000, system=task,
                betas=["server-side-fallback-2026-07-01"], fallbacks="default",  # another model answers if this one declines
                output_config={"effort": "medium", "format": {"type": "json_schema", "schema": schema}}, messages=messages)
        except anthropic.AuthenticationError:
            raise Failed("Claude did not accept the key. Check ANTHROPIC_API_KEY in the settings of the app on your server.") from None
        except anthropic.RateLimitError:
            raise Failed("Claude gets too many requests now, or your spending limit is reached. Try again later.") from None
        except anthropic.APIStatusError as error:
            log.warning("Claude answered with an error: %s, request %s", error.status_code, error.request_id)
            if error.status_code >= 500:
                raise Failed("Claude is not available now. Try again later.") from None
            body = error.body if isinstance(error.body, dict) else {}
            said = (body.get("error") or {}).get("message") or error.message
            raise Failed(f"Claude could not be asked: {said}") from None
        except anthropic.APITimeoutError:
            raise Failed("Claude took too long to answer. Try again.") from None
        except anthropic.APIConnectionError:
            raise Failed("Claude could not be reached. Check the server's internet connection.") from None
        if response.stop_reason == "refusal":
            raise Failed("Claude declined to look at this photo.")
        try:
            if response.stop_reason != "end_turn":
                raise ValueError(response.stop_reason)
            return json.loads(next(block.text for block in reversed(response.content) if block.type == "text"))
        except (ValueError, StopIteration) as error:
            log.warning("Claude gave no usable answer: %s", error)
            raise Failed("Claude gave no usable answer. Try again.") from None


class InBackground:
    """Work for one photo at a time that goes on when the page is closed, so that the answer is kept."""

    def __init__(self):
        self._lock, self._running, self._problems = threading.Lock(), set(), {}

    def now(self, photo_id: int) -> dict:
        """Whether it is still working on this photo, and why the last try failed."""
        with self._lock:
            return {"running": photo_id in self._running, "problem": self._problems.get(photo_id)}

    def begin(self, photo_id: int, work) -> bool:
        """Start, unless it is already working on this photo."""
        with self._lock:
            if photo_id in self._running:
                return False
            self._running.add(photo_id)
            self._problems.pop(photo_id, None)
        threading.Thread(target=self._run, args=(photo_id, work), daemon=True).start()
        return True

    def _run(self, photo_id: int, work) -> None:
        problem = None
        try:
            work()
        except Failed as error:
            problem = str(error)
        except Exception as error:
            log.exception("Could not ask Claude about a photo")
            problem = f"Something went wrong. {problems.cause(error) or 'Try again.'}"
        with self._lock:
            self._running.discard(photo_id)
            if problem:
                self._problems[photo_id] = problem
