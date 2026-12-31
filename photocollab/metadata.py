"""Reading and writing photo metadata with ExifTool."""
import json
import re
import subprocess
from pathlib import Path

from . import dates, maps, places, videos

APPROXIMATE = "Approximate date: "  # keyword that keeps the wording of an inexact date
SIDECAR_ONLY = {".bmp", ".mkv"}  # ExifTool cannot write these, so their metadata goes beside them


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
                "-XMP-iptcExt:PersonInImage", "-XMP-iptcExt:PersonInImageWDetails",
                "-XMP-mwg-rs:RegionInfo", "-GPSLatitude#", "-GPSLongitude#", "-Location", "-Sub-location", "-City",
                "-State", "-Province-State", "-Country", "-Country-PrimaryLocationName",
                # For videos, which can have these from a phone or camera.
                "-Duration#", "-Keys:Description", "-ItemList:Description", "-CreationDate", "-Keys:Make", "-Keys:Model", "-UserData:Make", "-UserData:Model",
                *map(str, paths)], timeout=600)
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
    # An address knows its own town, which is not always the closest one.
    town = place.get("area") or (maps.area(place["lat"], place["lon"]) if place["lat"] is not None else {})
    args += [f"-XMP-iptcCore:Location={places.title(place)}", f"-XMP-photoshop:City={town.get('town', '')}",
             f"-XMP-photoshop:State={town.get('region', '')}", f"-XMP-photoshop:Country={town.get('country', '')}"]
    created = {"LocationName": place["name"], "Sublocation": place.get("address"), "City": town.get("town"),
               "ProvinceState": town.get("region"), "CountryName": town.get("country")}
    args += [f"-XMP-iptcExt:LocationCreated{field}={text}" for field, text in created.items() if text]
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


def found_regions(tags: dict) -> dict:
    """RegionInfo in tags from `read`: the size of the photo and boxes in it, such as around faces."""
    found = tags.get("RegionInfo")
    if not isinstance(found, dict):
        return {}
    boxes = found.get("RegionList") or []
    boxes = [box for box in (boxes if isinstance(boxes, list) else [boxes]) if box and isinstance(box, dict)]
    return _plain({**found, "RegionList": boxes}) if boxes else {}


def is_face(box: dict) -> bool:
    return box.get("Type", "Face") == "Face"


def _in_file(face: dict, orientation: int) -> tuple[float, float, float, float]:
    """The middle and size of a face as fractions of the photo as it is stored. Programs turn boxes along with the
    photo, as its orientation says, and ours are measured in the photo after that."""
    x, y, w, h = face["x"] + face["w"] / 2, face["y"] + face["h"] / 2, face["w"], face["h"]
    x, y = {2: (1 - x, y), 3: (1 - x, 1 - y), 4: (x, 1 - y), 5: (y, x), 6: (y, 1 - x), 7: (1 - y, 1 - x),
            8: (1 - y, x)}.get(orientation, (x, y))
    return (x, y, h, w) if orientation >= 5 else (x, y, w, h)


def _overlap(box: dict, x: float, y: float, w: float, h: float) -> bool:
    """Whether a box in a file is around the same face: they share at least a third of what they cover together."""
    area = {key.lower(): part for key, part in box.get("Area", {}).items()}
    try:
        x2, y2, w2, h2 = (float(area[key]) for key in "xywh")
    except (KeyError, ValueError):
        return False
    across = min(x + w / 2, x2 + w2 / 2) - max(x - w / 2, x2 - w2 / 2)
    down = min(y + h / 2, y2 + h2 / 2) - max(y - h / 2, y2 - h2 / 2)
    return across > 0 and down > 0 and 3 * across * down >= w * h + w2 * h2 - across * down


def region_info(faces: list[dict], size: tuple[int, int], found: dict, orientation: int) -> dict:
    """What to write into RegionInfo: a box for each named face, and those the file had already around something else.

    `faces` are fractions of the photo as it is shown, from the top left, and `size` is its size as shown.
    """
    if not faces:
        return found
    left, boxes = list(found.get("RegionList", [])), []
    for face in faces:
        x, y, w, h = _in_file(face, orientation)
        same = [box for box in left if is_face(box) and (box.get("Name", "").lower() == face["name"].lower() or _overlap(box, x, y, w, h))]
        left = [box for box in left if box not in same]
        more = next((box for box in same if box.get("Name", "").lower() == face["name"].lower()), {})
        area = {"X": f"{x:.6f}", "Y": f"{y:.6f}", "W": f"{w:.6f}", "H": f"{h:.6f}", "Unit": "normalized"}
        boxes.append({**more, "Name": face["name"], "Type": "Face", "Area": area})
    width, height = size[::-1] if orientation >= 5 else size
    return {"AppliedToDimensions": {"W": str(width), "H": str(height), "Unit": "pixel"}, "RegionList": boxes + left}


def _struct(value) -> str:
    """A value the way ExifTool reads structures. See https://exiftool.org/struct.html."""
    if isinstance(value, dict):
        return "{" + ",".join(f"{key}={_struct(part)}" for key, part in value.items()
                              if part and re.fullmatch(r"[\w-]+(:[\w-]+)?", key)) + "}"
    if isinstance(value, list):
        return "[" + ",".join(map(_struct, value)) + "]"
    return re.sub(r"[|,}\]]|^[\s{\[]", r"|\g<0>", value)


def sidecar(path: Path) -> Path:
    return path.with_name(path.name + ".xmp")


def patience(path: Path) -> int:
    """The seconds that writing into a file may take. The whole file is made again, and videos can be very large."""
    return 120 + path.stat().st_size // 10_000_000


def differs(path: Path, contents: dict) -> dict:
    """What `write` has to know to bring a video up to date: whether its file has a date that is not there any more, and
    whether it has another place."""
    tags = read([path]).get(str(path), {})
    return {"clear_date": not contents["date"] and bool(json.loads(_run(["-json", "-XMP-exif:DateTimeOriginal", str(path)]))[0].get("DateTimeOriginal")),
            "moved": location(tags) != contents["place"]}


def without_notes(path: Path, timeout: int = 120) -> None:
    """Take what is known about people besides their names out of a file."""
    done = subprocess.run(["exiftool", "-m", "-api", "LargeFileSupport=1", "-charset", "filename=utf8", "-overwrite_original",
                           "-XMP-iptcExt:PersonInImageWDetails=", str(path)], capture_output=True, text=True, timeout=timeout)
    if done.returncode:
        raise MetadataError(done.stderr.strip() or "ExifTool could not write the photo")


def write(path: Path, date: dict | None, people: list[str], description: str, source: str,
          clear_date: bool = False, place: dict | None = None, moved: bool = False, details: list[dict] = (),
          faces: list[dict] = (), size: tuple[int, int] = (0, 0), regions: dict | None = None) -> None:
    """Write the approved details into the file at `path`, in place.

    Without a date the file keeps the one it has, often the day it was scanned,
    unless `clear_date` says that it is a date of ours being taken back. What the
    file says about its place is only replaced by `place` if it has `moved`.
    `details` comes from `person_entries` and replaces all that the file has.
    `faces` and `size` are as in `region_info`, and `regions` is what the file had by itself.
    """
    target, beside = path, path.suffix.lower() in SIDECAR_ONLY
    if beside:
        target = sidecar(path)
        target.unlink(missing_ok=True)
    keywords, orientation = [], 1
    if target.exists():
        tags = json.loads(_run(["-json", "-XMP-dc:Subject", "-Orientation#", str(target)]))[0]
        found, turned = tags.get("Subject", []), tags.get("Orientation")
        orientation = turned if turned in range(1, 9) else 1
        found = found if isinstance(found, list) else [found]
        keywords = [str(k) for k in found if not str(k).startswith(APPROXIMATE)]
    if date and date["k"] != "day":
        keywords.append(APPROXIMATE + dates.label(date))

    args = [f"-XMP-photoshop:Source={source}", f"-XMP-dc:Description={description}"]
    args += [f"-XMP-iptcExt:PersonInImage={name}" for name in people] or ["-XMP-iptcExt:PersonInImage="]
    args += [f"-XMP-iptcExt:PersonInImageWDetails={_struct(entry)}" for entry in details] or ["-XMP-iptcExt:PersonInImageWDetails="]
    boxes = region_info(faces, size, regions or {}, orientation)
    args.append(f"-XMP-mwg-rs:RegionInfo={_struct(boxes) if boxes else ''}")
    args += [f"-XMP-dc:Subject={word}" for word in keywords] or ["-XMP-dc:Subject="]
    video = not beside and videos.is_video(path)
    exif = not beside and not video and path.suffix.lower() != ".gif"
    if video:
        args.append(f"-Keys:Description={description}")
    if exif:
        args.append(f"-EXIF:ImageDescription={description}")
    if date or clear_date:
        when = f"{dates.moment(date):%Y:%m:%d %H:%M:%S}" if date else ""
        args.append(f"-XMP-photoshop:DateCreated={dates.partial(date) if date else ''}")
        args.append(f"-XMP-exif:DateTimeOriginal={when}")
        if exif:
            args.append(f"-EXIF:DateTimeOriginal={when}")
        if video:  # programs change this one to the time of their own place, and with noon it stays the same day
            args.append(f"-Keys:CreationDate={when if not when or date.get('t') else when[:11] + '12:00:00'}")
    if moved or beside:
        args += _location_args(place, exif, beside or video)
        if video:
            pin = f"{place['lat']}, {place['lon']}" if place and place["lat"] is not None else ""
            args += ["-ItemList:GPSCoordinates=", f"-Keys:GPSCoordinates={pin}", f"-UserData:GPSCoordinates={pin}"]
    options = [] if beside else ["-overwrite_original"]
    done = subprocess.run(["exiftool", "-m", "-api", "LargeFileSupport=1", "-charset", "filename=utf8", "-charset", "exif=utf8",
                           *options, *args, str(target)], capture_output=True, text=True, timeout=120 if beside else patience(path))
    if done.returncode:
        raise MetadataError(done.stderr.strip() or "ExifTool could not write the photo")
