"""Where photos were taken: a pin on the map, which can come from an address, and a name for the people who look at them.

Towns are looked up in a list that comes with the app, so nothing about the photos is sent anywhere.
"""
import gzip
import json
import math
import re
import unicodedata
from bisect import bisect_right
from collections import defaultdict
from functools import cache, lru_cache
from pathlib import Path
from threading import Lock

TOWNS = Path(__file__).parent / "places.tsv.gz"  # made by tools/build_places.py, largest towns first
NEAR_KM = 50
SAME_KM = .1  # pins closer than this are the same place
# What addresses say, and the words that the list has for it.
SHORT = {"usa": "us", "uk": "gb", "ab": "alberta", "bc": "columbia", "mb": "manitoba", "nb": "brunswick", "nl": "newfoundland",
         "ns": "scotia", "on": "ontario", "pe": "prince", "qc": "quebec", "sk": "saskatchewan"}


class BadPlace(ValueError):
    """The place cannot be used; the message is shown to the user."""


def clean(value) -> dict:
    """A place as it is stored: {"name", "lat", "lon"} and "address" if it has one.
    An address that was looked up also has its "area", as {"town", "region", "country"}.

    The address says where the pin is, and the name is what people call it. Without a pin both numbers are None.
    """
    if not isinstance(value, dict):
        raise BadPlace("That place is not valid.")
    name, address = (re.sub(r"[\x00-\x20\x7f]+", " ", str(value.get(key) or "")).strip() for key in ("name", "address"))
    if max(len(name), len(address)) > 200:
        raise BadPlace("That place name or address is too long.")
    more = {"address": address} if address else {}
    area = value.get("area")
    if address and isinstance(area, dict):
        more["area"] = {key: re.sub(r"[\x00-\x20\x7f]+", " ", str(area.get(key) or "")).strip()[:100] for key in ("town", "region", "country")}
    lat, lon = value.get("lat"), value.get("lon")
    if lat is None and lon is None:
        if not name and not address:
            raise BadPlace("Choose a town or enter a name.")
        return {"name": name, "lat": None, "lon": None, **more}
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        raise BadPlace("Those coordinates are not valid.") from None
    if not (abs(lat) <= 90 and abs(lon) <= 180):  # also refuses "nan"
        raise BadPlace("Those coordinates are not on the map.")
    return {"name": name, "lat": round(lat, 6), "lon": round(lon, 6), **more}


def join(*parts) -> str:
    """The parts of an address on one line, without gaps or repeats."""
    return ", ".join(dict.fromkeys(str(part).strip() for part in parts if str(part or "").strip()))


def title(place: dict) -> str:
    """What the place is called: its name, or else its address, or nothing if it is only a pin."""
    return place["name"] or place.get("address", "")


def label(place: dict | None) -> str:
    return "" if not place else title(place) or pin_label(place)


def pin_label(place: dict) -> str:
    """The pin in words, such as "Dayton, Ohio, United States" or "Near Dayton, Ohio, United States"."""
    if place["lat"] is None:
        return ""
    town, km = nearest(place["lat"], place["lon"])
    if not town:
        return f"{place['lat']}, {place['lon']}"
    return ("" if km < .05 else "Near ") + join(town["town"], town["region"], town["country"])


def together(used: list[tuple[str, str, int]]) -> list[dict]:
    """The places in (place as it is stored, its label, number of photos), where pins at the same spot are one place.

    That place has the name of most of its photos, and the other names in `also`. A name goes before an address. Pins without a name go with a named
    place there, or else with the other pins near the same town. A pin on the middle of a town says little, as every
    address that was not found in that town has it, so those are only one place if they have the same name.
    """
    named, loose = {}, []
    for stored, label_, count in sorted(used, key=lambda one: -one[2]):
        place = json.loads(stored)
        exact = (place["lat"], place["lon"]) if place["lat"] is not None and not town_at(place) else None
        one = {"stored": stored, "count": count, "place": place, "exact": exact}
        if title(place) or not exact:
            named.setdefault(label_, []).append(one)
        else:
            loose.append((label_, one))
    groups = []
    for label_, members in sorted(named.items(), key=lambda one: (not any(member["place"]["name"] for member in one[1]),
                                                                  -sum(member["count"] for member in one[1]))):
        spots = [member["exact"] for member in members if member["exact"]]
        home = spots and next((group for group in groups if group["spots"] and distance(*spots[0], *group["spots"][0]) <= SAME_KM), None)
        if home:  # only the spot that most photos have counts, so that places do not join in a chain
            home["also"].append(label_)
            home["members"] += members
        else:
            groups.append({"name": label_, "also": [], "members": members, "spots": spots})
    towns = {}
    for label_, one in loose:
        near = [(distance(*one["exact"], *spot), number) for number, group in enumerate(groups) for spot in group["spots"]
                if abs(spot[0] - one["exact"][0]) < .01]
        if near and min(near)[0] <= SAME_KM:
            groups[min(near)[1]]["members"].append(one)
        else:
            towns.setdefault(label_, {"name": label_, "also": [], "members": []})["members"].append(one)
    found = []
    for group in groups + list(towns.values()):
        members = group["members"]
        # The place that its photos get when they are given this one: its own pin and address go together.
        own = [one for one in members if label(one["place"]) == group["name"]]
        pinned = max((one for one in own or members if one["place"]["lat"] is not None),
                     key=lambda one: (one["exact"] is not None, one["count"]), default=members[0])["place"]
        found.append({"name": group["name"], "also": group["also"], "count": sum(one["count"] for one in members),
                      "title": next((one["place"]["name"] for one in own), ""), "address": pinned.get("address", ""), "area": pinned.get("area"),
                      "lat": pinned["lat"], "lon": pinned["lon"], "stored": [one["stored"] for one in members]})
    return sorted(found, key=lambda one: one["name"].lower())


def town_at(place: dict | None) -> dict | None:
    """The town a pin was put on by choosing its name. A pin that is only nearby does not count."""
    if not place or place["lat"] is None:
        return None
    town, km = nearest(place["lat"], place["lon"])
    return town if town and km < .05 else None


def plain(text: str) -> str:
    """Text as it is compared, so that "Zürich" is found by "zurich" and "St. Louis" by "st louis"."""
    letters = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return re.sub(r"[.'\u2019]", "", letters).lower()


def once(work):
    """Remembers the only result, and lets others wait for it. With `cache` alone, everyone who asks meanwhile starts over."""
    lock, remembered = Lock(), cache(work)

    def result():
        with lock:
            return remembered()

    return result


@once
def _towns() -> tuple[bytes, list[int], dict]:
    """The list as text, where each line starts, and the lines and pins in each square degree."""
    text = b"\n" + gzip.decompress(TOWNS.read_bytes())
    starts, squares, at = [], defaultdict(list), 1
    for line in text[1:].splitlines(keepends=True):
        lat, lon = map(float, line.rsplit(b"\t", 2)[1:])
        squares[math.floor(lat), math.floor(lon)].append((lat, lon, at))
        starts.append(at)
        at += len(line)
    return text, starts, dict(squares)


def _town(at: int) -> dict:
    text = _towns()[0]
    _, _, town, region, country, lat, lon = text[at:text.index(b"\n", at)].decode().split("\t")
    return {"town": town, "region": region, "country": country, "lat": float(lat), "lon": float(lon)}


@lru_cache(maxsize=10_000)
def nearest(lat: float, lon: float) -> tuple[dict | None, float]:
    """The closest town within NEAR_KM, and how many kilometres away it is."""
    squares, best, closest = _towns()[2], NEAR_KM / 111.2, None
    narrow = math.cos(math.radians(lat))
    for row in range(math.floor(lat) - 1, math.floor(lat) + 2):
        for column in range(math.floor(lon) - 1, math.floor(lon) + 2):
            for there, east, at in squares.get((row, (column + 180) % 360 - 180), ()):
                away = math.hypot(there - lat, ((east - lon + 180) % 360 - 180) * narrow)
                if away < best:
                    best, closest = away, at
    return (_town(closest) if closest else None), best * 111.2


def around(lat: float, lon: float) -> list[tuple[float, dict]]:
    """The 50 closest towns within NEAR_KM and how many kilometres away each is, the closest first."""
    found = []
    for row in range(math.floor(lat) - 1, math.floor(lat) + 2):
        for column in range(math.floor(lon) - 1, math.floor(lon) + 2):
            for there, east, at in _towns()[2].get((row, (column + 180) % 360 - 180), ()):
                if (km := distance(lat, lon, there, east)) <= NEAR_KM:
                    found.append((km, at))
    return [(km, _town(at)) for km, at in sorted(found)[:50]]


def distance(lat: float, lon: float, to_lat: float, to_lon: float) -> float:
    """Kilometres between two places that are not far apart."""
    return 111.2 * math.hypot(lat - to_lat, ((lon - to_lon + 180) % 360 - 180) * math.cos(math.radians(lat)))


def towns_in(address: str) -> list[dict]:
    """The towns that an address can be in, such as Dayton for "412 Maple St, Dayton, OH 45402".

    There are several when the address does not say which of the towns with that name it is, and none if none is known.
    """
    text, _, _ = _towns()
    words = []  # each with the part between commas that it is in
    for number, part in enumerate(plain(address[:200]).split(",")):
        if not part.strip().endswith(" county"):
            words += [(word, number) for word in part.split()]
    numbered = bool(words) and any(c.isdigit() for c in words[0][0])
    words = [(word, part) for word, part in words if not any(c.isdigit() for c in word)]  # house numbers and postcodes
    names = {}  # possible names, with the words after them
    for start in range(len(words)):
        for end in range(start + 1, min(start + 5, len(words)) + 1):
            after = [word for word, _ in words[end:]]
            if numbered and not after and words[start][1] == 0:
                continue  # "412 Maple" is not in the town of Maple
            if words[start][1] == words[end - 1][1]:
                name = " ".join(word for word, _ in words[start:end])
                names["new york city" if name == "new york" else name] = after
    if not names:
        return []
    found = []
    for match in re.finditer(rb"\n(" + b"|".join(re.escape(name.encode()) for name in names) + rb")\t([^\t\n]*)", text):
        name, where = match[1].decode(), match[2].decode()
        if name in _countries() and name not in where:
            continue  # there are towns with the name of another country, such as Canada
        if all(word in where.split() or SHORT.get(word) in where.split() for word in names[name]):
            found.append((len(names[name]), len(name), match.start() + 1))
    best = max((one[:2] for one in found), default=None)
    return [_town(at) for *fit, at in found if tuple(fit) == best]


@cache
def _countries() -> set[str]:
    names = set(re.findall(rb"\t([^\t\n]*)\t[^\t\n]*\t[^\t\n]*(?=\n)", _towns()[0]))
    return {plain(name.decode()) for name in names}


def largest(south: float, west: float, north: float, east: float, limit: int) -> list[dict]:
    """The largest towns in an area, largest first. East may be past 180 and west before -180."""
    squares, inside = _towns()[2], []
    for row in range(math.floor(south), math.floor(north) + 1):
        for column in range(math.floor(west), math.floor(east) + 1):
            around = 360 * ((column + 180) // 360)
            inside += [at for lat, lon, at in squares.get((row, column - around), ())
                       if south <= lat <= north and west <= lon + around <= east]
    return [_town(at) for at in sorted(inside)[:limit]]  # the list has the largest towns first


def search(query: str, limit: int = 8) -> list[dict]:
    """Towns whose name starts with the query, such as "dayton", "dayton oh" or "Dayton, Ohio", largest first."""
    text, starts, _ = _towns()
    first, comma, rest = plain(query[:100]).partition(",")
    words = re.findall(r"[^\s,]+", first)
    if not words:
        return []
    found = {}
    for split in range(len(words), 0, -1):  # take as much of it as possible as the town's name
        more = [word.encode() for word in words[split:] + re.findall(r"[^\s,]+", rest)]
        name = re.escape(" ".join(words[:split]).encode())
        for match in re.finditer(rb"\n(" + name + rb"[^\t\n]*)\t([^\t\n]*)", text):
            where = b" " + match[2]
            if (more or comma) and not re.match(name + rb"(?![^\t\n ])", match[1]):
                continue  # once the region is being typed, the name is complete
            if all(b" " + word in where for word in more):
                at = starts[bisect_right(starts, match.start() + 1) - 1]
                found.setdefault(at, _town(at))
                if len(found) >= limit:
                    return list(found.values())
    return list(found.values())
