"""Reading and writing photo metadata with ExifTool."""
import json
import re
import subprocess
from pathlib import Path

from . import dates, places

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
    out = _run(["-json", "-struct", "-fast", "-EXIF:DateTimeOriginal", "-XMP-dc:Description", "-EXIF:ImageDescription",
                "-XMP-iptcExt:PersonInImage", "-XMP-iptcExt:PersonInImageWDetails", "-GPSLatitude#", "-GPSLongitude#", "-Location", "-Sub-location", "-City",
                "-State", "-Province-State", "-Country", "-Country-PrimaryLocationName", *map(str, paths)], timeout=600)
    return {row["SourceFile"]: row for row in json.loads(out or "[]")}


def location(tags: dict) -> dict | None:
    """The place in tags from `read`, or None if there is none that makes sense."""
    lat, lon = tags.get("GPSLatitude"), tags.get("GPSLongitude")
    if lat in (None, "") or lon in (None, "") or (lat, lon) == (0, 0):  # some cameras write zeros when they do not know
        lat = lon = None
    name = tags.get("Location") or tags.get("Sub-location")
    town = [tags.get("City"), tags.get("State") or tags.get("Province-State"),
            tags.get("Country") or tags.get("Country-PrimaryLocationName")]
    if not name or lat is None:
        name = places.join(name, *town)
    for pin in ((lat, lon), (None, None)):
        try:
            return places.clean({"name": str(name)[:200], "lat": pin[0], "lon": pin[1]})
        except places.BadPlace:
            pass
    return None


def _location_args(place: dict | None, exif: bool, beside: bool) -> list[str]:
    """Replace everything the file says about its place, so that no two tags disagree."""
    args = ["-XMP-exif:GPS*=", "-XMP-iptcCore:Location=", "-XMP-iptcCore:CountryCode=", "-XMP-photoshop:City=",
            "-XMP-photoshop:State=", "-XMP-photoshop:Country=", "-XMP-iptcExt:LocationCreated="]
    if not beside:
        args += [f"-IPTC:{tag}=" for tag in ("Sub-location", "City", "Province-State", "Country-PrimaryLocationName",
                                             "Country-PrimaryLocationCode")]
    if exif:
        args.append("-GPS:all=")
    if not place:
        return args
    town = places.town_at(place) or {}
    args += [f"-XMP-iptcCore:Location={place['name']}", f"-XMP-photoshop:City={town.get('town', '')}",
             f"-XMP-photoshop:State={town.get('region', '')}", f"-XMP-photoshop:Country={town.get('country', '')}"]
    if place["lat"] is not None:
        args += [f"-XMP-exif:GPSLatitude={place['lat']}", f"-XMP-exif:GPSLongitude={place['lon']}"]
        if exif:
            args += [f"-EXIF:GPSLatitude={abs(place['lat'])}", f"-EXIF:GPSLatitudeRef={'S' if place['lat'] < 0 else 'N'}",
                     f"-EXIF:GPSLongitude={abs(place['lon'])}", f"-EXIF:GPSLongitudeRef={'W' if place['lon'] < 0 else 'E'}"]
    return args


def _plain(value):
    """A value from ExifTool's JSON, where text that looks like a number or a yes or no lost its quotes."""
    if isinstance(value, dict):
        return {key: _plain(part) for key, part in value.items()}
    if isinstance(value, list):
        return [_plain(part) for part in value]
    return str(value).lower() if isinstance(value, bool) else str(value)


def found_people(tags: dict) -> list[dict]:
    """The entries of PersonInImageWDetails in tags from `read`."""
    found = tags.get("PersonInImageWDetails") or []
    return [_plain(entry) for entry in (found if isinstance(found, list) else [found]) if entry and isinstance(entry, dict)]


def names_in(entry: dict) -> set[str]:
    """A person's name in an entry of PersonInImageWDetails, in every language it has, in lower case."""
    return {text.strip().lower() for key, text in entry.items() if key.split("-")[0] == "PersonName"}


def person_entries(people: list[dict], found: list[dict]) -> list[dict]:
    """What to write into PersonInImageWDetails: one entry for each tagged person, and those that the file had already.

    A tagged person's entry also keeps what the file itself said about them.
    """
    found, entries = list(found), []
    for person in people:
        entry = next((e for e in found if person["name"].lower() in names_in(e)), {})
        if entry:
            found.remove(entry)
        ids = entry.get("PersonId", [])
        ids = person["links"] + (ids if isinstance(ids, list) else [ids])
        texts = [person["description"], entry.get("PersonDescription", "")]
        entries.append({**entry, "PersonName": person["name"], "PersonId": list(dict.fromkeys(ids)),
                        "PersonDescription": "\n".join(dict.fromkeys(text for text in texts if text))})
    return entries + found


def _struct(value) -> str:
    """A value the way ExifTool reads structures. See https://exiftool.org/struct.html."""
    if isinstance(value, dict):
        return "{" + ",".join(f"{key}={_struct(part)}" for key, part in value.items()
                              if part and re.fullmatch(r"[\w-]+", key)) + "}"
    if isinstance(value, list):
        return "[" + ",".join(map(_struct, value)) + "]"
    return re.sub(r"[|,}\]]|^[\s{\[]", r"|\g<0>", value)


def sidecar(path: Path) -> Path:
    return path.with_name(path.name + ".xmp")


def write(path: Path, date: dict | None, people: list[str], description: str, source: str,
          clear_date: bool = False, place: dict | None = None, moved: bool = False, details: list[dict] = ()) -> None:
    """Write the approved details into the file at `path`, in place.

    Without a date the file keeps the one it has, often the day it was scanned,
    unless `clear_date` says that it is a date of ours being taken back. What the
    file says about its place is only replaced by `place` if it has `moved`.
    `details` comes from `person_entries` and replaces all that the file has.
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
    args += [f"-XMP-iptcExt:PersonInImageWDetails={_struct(entry)}" for entry in details] or ["-XMP-iptcExt:PersonInImageWDetails="]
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
    if moved or beside:
        args += _location_args(place, exif, beside)
    options = [] if beside else ["-overwrite_original"]
    done = subprocess.run(["exiftool", "-m", "-charset", "filename=utf8", "-charset", "exif=utf8",
                           *options, *args, str(target)], capture_output=True, text=True, timeout=120)
    if done.returncode:
        raise MetadataError(done.stderr.strip() or "ExifTool could not write the photo")
