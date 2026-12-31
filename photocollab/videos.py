"""Videos: which files are, how long they take, and a still picture that stands for each one wherever a photo is shown.

Browsers play the file itself, except the kinds in `NEEDS_COPY`; see playing.py.
"""
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

NEEDS_COPY = {".mkv"}  # what Safari does not play, and other browsers only sometimes
FORMATS = {".mp4", ".m4v"} | NEEDS_COPY
AT = (1, .1, .3, .5)  # where to look for a still picture: after a second, and then at parts of the length
PLAIN = 12  # how much the brightness in a picture has to vary. Tapes often start black or in one color
THREADS = 4  # for reading one video, and videos read at once, as each thread keeps some large pictures in memory
reading = threading.BoundedSemaphore(4)


class BadVideo(ValueError):
    pass


def is_video(name: str | Path) -> bool:
    return Path(name).suffix.lower() in FORMATS


def needs_copy(name: str | Path) -> bool:
    return Path(name).suffix.lower() in NEEDS_COPY


def seconds(name: str | Path, tags: dict) -> float | None:
    """How long a video takes, 0 if its file does not say, and nothing for a photo. `tags` are from `metadata.read`."""
    if not is_video(name):
        return None
    try:
        *hours, last = str(tags.get("Duration") or 0).split(":")  # MKV files have it as 00:01:30.5
        return max(0., sum(float(part) * 60 ** (len(hours) - at) for at, part in enumerate(hours)) + float(last))
    except (TypeError, ValueError):
        return 0.


def recorded(tags: dict) -> datetime | None:
    """When a phone or camera recorded a video, in the time of that place. Files that no camera signed have the day that a
    tape was copied or a film was exported, so nothing is said about those."""
    if not tags.get("Make") and not tags.get("Model"):
        return None
    try:
        return datetime.strptime(str(tags.get("CreationDate", ""))[:19], "%Y:%m:%d %H:%M:%S")
    except ValueError:
        return None


@contextmanager
def _opened(path: Path):
    with path.open("rb") as file:  # so that a missing file, or one that may not be read, says so
        start = file.read(12)
    if start[:4] != b"\x1a\x45\xdf\xa3" and start[4:8] not in (b"ftyp", b"moov", b"mdat", b"free", b"skip", b"wide"):
        raise BadVideo("cannot identify video file")
    with reading:
        video = cv2.VideoCapture(str(path), cv2.CAP_FFMPEG, [cv2.CAP_PROP_N_THREADS, THREADS])
        try:
            if not video.isOpened():
                raise BadVideo("cannot read the pictures in this video")
            yield video
        finally:
            video.release()


def still(path: Path) -> Image.Image:
    """A picture from the video, upright and in the shape in which it is shown."""
    with _opened(path) as video:
        rate, count = video.get(cv2.CAP_PROP_FPS), video.get(cv2.CAP_PROP_FRAME_COUNT)
        length = count / rate if rate > 0 and count > 0 else 0
        best, varies = None, -1.
        for at in (min(AT[0], length / 2), *(part * length for part in AT[1:]), 0):
            video.set(cv2.CAP_PROP_POS_MSEC, at * 1000)
            good, frame = video.read()
            if good and (found := float(np.std(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)))) > varies:
                best, varies = frame, found
            if varies >= PLAIN:
                break
        if best is None:
            raise BadVideo("cannot read the pictures in this video")
        wide, high = video.get(cv2.CAP_PROP_SAR_NUM), video.get(cv2.CAP_PROP_SAR_DEN)
        turned = int(video.get(cv2.CAP_PROP_ORIENTATION_META)) % 180 != 0
    image = Image.fromarray(cv2.cvtColor(best, cv2.COLOR_BGR2RGB))
    if wide > 0 and high > 0 and wide != high:  # as on tapes, whose points are not square
        width, height = image.size
        image = image.resize((width, max(1, round(height * wide / high))) if turned else (max(1, round(width * wide / high)), height))
    return image
