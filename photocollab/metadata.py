"""Reading and writing photo metadata with ExifTool."""
import json
import subprocess
from pathlib import Path

from . import dates

APPROXIMATE = "Approximate date: "  # keyword that keeps the wording of an inexact date
SIDECAR_ONLY = {".bmp"}  # ExifTool cannot write these, so their metadata goes beside them


class MetadataError(RuntimeError):
    pass


def _run(args: list[str], timeout=120) -> str:
    # Arguments are passed as a list and never through a shell or an argument
    # file, so text typed by relatives cannot become an ExifTool option.
    done = subprocess.run(["exiftool", "-charset", "filename=utf8", *args],
                          capture_output=True, text=True, timeout=timeout)
    if done.returncode and not done.stdout.strip():
        raise MetadataError(done.stderr.strip() or "ExifTool failed")
    return done.stdout


def read(paths: list[Path]) -> dict[str, dict]:
    """Read the tags the importer needs, keyed by path."""
    if not paths:
        return {}
    out = _run(["-json", "-fast", "-EXIF:DateTimeOriginal", "-XMP-dc:Description", "-EXIF:ImageDescription",
                "-XMP-iptcExt:PersonInImage", *map(str, paths)], timeout=600)
    return {row["SourceFile"]: row for row in json.loads(out or "[]")}


def sidecar(path: Path) -> Path:
    return path.with_name(path.name + ".xmp")


def write(path: Path, date: dict | None, people: list[str], description: str, source: str,
          clear_date: bool = False) -> None:
    """Write the approved details into the file at `path`, in place.

    Without a date the file keeps the one it has, often the day it was scanned,
    unless `clear_date` says that it is a date of ours being taken back.
    """
    target, beside = path, path.suffix.lower() in SIDECAR_ONLY
    if beside:
        target = sidecar(path)
        target.unlink(missing_ok=True)
    keywords = []
    if target.exists():
        found = json.loads(_run(["-json", "-XMP-dc:Subject", str(target)]))[0].get("Subject", [])
        found = found if isinstance(found, list) else [found]
        keywords = [str(k) for k in found if not str(k).startswith(APPROXIMATE)]
    if date and date["k"] != "day":
        keywords.append(APPROXIMATE + dates.label(date))

    args = [f"-XMP-photoshop:Source={source}", f"-XMP-dc:Description={description}"]
    args += [f"-XMP-iptcExt:PersonInImage={name}" for name in people] or ["-XMP-iptcExt:PersonInImage="]
    args += [f"-XMP-dc:Subject={word}" for word in keywords] or ["-XMP-dc:Subject="]
    exif = not beside and path.suffix.lower() != ".gif"
    if exif:
        args.append(f"-EXIF:ImageDescription={description}")
    if date or clear_date:
        when = f"{dates.moment(date):%Y:%m:%d %H:%M:%S}" if date else ""
        args.append(f"-XMP-photoshop:DateCreated={dates.partial(date) if date else ''}")
        args.append(f"-XMP-exif:DateTimeOriginal={when}")
        if exif:
            args.append(f"-EXIF:DateTimeOriginal={when}")
    options = [] if beside else ["-overwrite_original"]
    done = subprocess.run(["exiftool", "-m", "-charset", "filename=utf8", "-charset", "exif=utf8",
                           *options, *args, str(target)], capture_output=True, text=True, timeout=120)
    if done.returncode:
        raise MetadataError(done.stderr.strip() or "ExifTool could not write the photo")
