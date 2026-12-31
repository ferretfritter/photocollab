"""Copies of videos that browsers can play, for kinds that they cannot: MKV files.

The video itself stays as it is, and is what people download. The copy is an MP4 in the cache. If browsers know how the
pictures and the sound were recorded, these go into it unchanged, which is quick. Anything else, such as from a DVD, is
converted.
"""
import logging
import os
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from . import problems
from .background import Job
from .config import Config
from .db import Database
from .library import Library
from .videos import NEEDS_COPY

log = logging.getLogger("photocollab")

KNOWN_SOUND = {"aac", "mp3"}
SILENT = 600  # seconds without any progress after which FFmpeg is stopped


class NotConverted(RuntimeError):
    pass


class Stopped(Exception):
    pass


def program() -> str:
    from imageio_ffmpeg import get_ffmpeg_exe  # only here, because most libraries have no such videos
    return get_ffmpeg_exe()


def _plan(said: str) -> tuple[list[str], list[str], list[str], list[str]]:
    """Which pictures and sound to take, what to do with both, and how to convert the pictures if that does not work. All of
    it comes from what FFmpeg says about the file."""
    convert = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
               "-vf", "bwdif=mode=send_frame:deint=interlaced,scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p"]
    streams = [re.search(r"Stream #0:(?P<number>\d+).*?: (?P<type>Video|Audio): (?P<codec>\w+)(?P<rest>.*)", line) for line in said.splitlines()]
    pictures = next((s for s in streams if s and s["type"] == "Video" and "attached pic" not in s["rest"]), None)
    sound = next((s for s in streams if s and s["type"] == "Audio"), None)
    if not pictures:
        raise NotConverted("cannot read the pictures in this video")
    if pictures["codec"] == "h264" and re.search(r"\byuvj?420p\b", pictures["rest"]):
        video = ["-c:v", "copy"]
    elif pictures["codec"] == "hevc":  # as in MP4 files, which are not converted either. Safari only knows it by this name
        video = ["-c:v", "copy", "-tag:v", "hvc1"]
    else:
        video = convert
    audio = ["-c:a", "copy"] if sound and sound["codec"] in KNOWN_SOUND else ["-c:a", "aac", "-b:a", "192k", "-ac", "2"]
    shown = ["-map", f"0:{pictures['number']}"] + (["-map", f"0:{sound['number']}"] if sound else [])
    return shown, video, audio, convert


def make(source: Path, target: Path, stopping: threading.Event | None = None) -> None:
    """Write a copy of a video that browsers play to `target`, without what the file says about people and places."""
    ffmpeg = program()
    source.stat()  # says so if it is missing
    # Only this file is read, whatever is written in it.
    reading = [ffmpeg, "-hide_banner", "-nostdin", "-y", "-protocol_whitelist", "file", "-f", "matroska", "-i", str(source)]
    said = subprocess.run(reading, capture_output=True, timeout=300).stderr.decode("utf-8", "replace")
    shown, video, audio, convert = _plan(said)
    for pictures in (video, convert) if video != convert else (convert,):
        command = [*reading, *shown, "-map_metadata", "-1", "-map_chapters", "-1", *pictures, *audio,
                   "-movflags", "+faststart", "-nostats", "-progress", "pipe:1", "-loglevel", "error", "-f", "mp4", str(target)]
        problem = _run(command, stopping)
        if not problem:
            return
        log.warning("Could not make a copy of %s to play: %s", source, problem)
    raise NotConverted(problem)


def _run(command: list[str], stopping: threading.Event | None) -> str | None:
    """Run FFmpeg until it is done, or stop it. Returns what went wrong, if anything did."""
    with tempfile.TemporaryFile() as progress, tempfile.TemporaryFile() as errors:
        running = subprocess.Popen(command, stdout=progress, stderr=errors, preexec_fn=lambda: os.nice(10))
        try:
            size, since = 0, time.monotonic()
            while True:
                try:
                    code = running.wait(.5)
                    break
                except subprocess.TimeoutExpired:
                    pass
                if stopping and stopping.is_set():
                    raise Stopped
                now = os.fstat(progress.fileno()).st_size
                if now != size:
                    size, since = now, time.monotonic()
                elif time.monotonic() - since > SILENT:
                    return f"FFmpeg timed out after {SILENT} seconds without progress"
        finally:
            if running.poll() is None:
                running.kill()
                running.wait()
        if not code:
            return None
        errors.seek(0)
        return errors.read()[-2000:].decode("utf-8", "replace").strip() or f"FFmpeg stopped with code {code}"


class VideoPreparer(Job):
    """Makes the copies to play, one after another. Which videos have one shows in the cache itself."""

    problem = "Preparing videos for playing stopped and will be tried again."

    def __init__(self, config: Config, db: Database, library: Library):
        super().__init__()
        self.config, self.db, self.library = config, db, library
        self.wanted = None  # the video that someone has open, which goes first

    def waiting(self, con) -> list:
        """Those without a copy, the newest first, except the ones that failed or are in Recently deleted."""
        rows = con.execute(f"SELECT id, path FROM photos WHERE seconds IS NOT NULL AND ({' OR '.join(['path LIKE ?'] * len(NEEDS_COPY))})"
                           " AND (id = ? OR id NOT IN (SELECT photo_id FROM deleted))"
                           " AND id NOT IN (SELECT photo_id FROM errors WHERE kind = 'play' AND photo_id IS NOT NULL) ORDER BY id = ? DESC, id DESC",
                           [*(f"%{ending}" for ending in sorted(NEEDS_COPY)), self.wanted, self.wanted]).fetchall()
        return [row for row in rows if not self.library.copy_to_play(row["id"]).exists()]

    def state(self, con, photo_id: int) -> str:
        if self.library.copy_to_play(photo_id).exists():
            return "ready"
        failed = con.execute("SELECT 1 FROM errors WHERE kind = 'play' AND photo_id = ?", (photo_id,)).fetchone()
        return "failed" if failed else "waiting"

    def left(self, con) -> int:
        return len(self.waiting(con))

    def look(self, stopping: threading.Event | None = None) -> None:
        self.status.update(done=0)
        while not (stopping and stopping.is_set()):
            with self.db.read() as con:
                left = self.waiting(con)
            if not left:
                return
            self.status.update(running=True, total=self.status["done"] + len(left), file=left[0]["path"])
            self.pace.begin()
            try:
                self._prepare(left[0]["id"], left[0]["path"], stopping)
            except Stopped:
                return
            self.pace.tick()
            self.status["done"] += 1

    def _prepare(self, photo_id: int, path: str, stopping: threading.Event | None) -> None:
        target = self.library.copy_to_play(photo_id)
        partial = target.with_suffix(".tmp")
        failed = None
        try:
            make(self.config.library / path, partial, stopping)
        except (NotConverted, OSError, ImportError, subprocess.SubprocessError) as error:
            failed = error
        except BaseException:
            partial.unlink(missing_ok=True)
            raise
        with self.db.lock:  # nothing may stay of a video that was deleted for good meanwhile
            with self.db.read() as con:
                now = con.execute("SELECT path FROM photos WHERE id = ?", (photo_id,)).fetchone()
            if now and not failed:
                os.replace(partial, target)
            partial.unlink(missing_ok=True)
            if now and failed and now["path"] == path:  # and otherwise it was moved meanwhile, and is tried again
                log.warning("Could not make %s ready to play: %s", path, failed)
                with self.db.write() as con:
                    problems.keep(con, "play", photo_id, failed, photo_id)
