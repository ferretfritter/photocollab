"""Small maps that show where a place is, drawn from outlines that come with the app, so nothing is sent anywhere."""
import gzip
import json
import math
from functools import lru_cache
from pathlib import Path

from . import places

OUTLINES = Path(__file__).parent / "maps.json.gz"  # made by tools/build_maps.sh
WIDTH, HEIGHT = 280, 150
EDGE = 14  # how far the region stays from the sides
NARROWEST, WIDEST = 260, 1500  # kilometres across
TOWN_KM = 10  # a pin further from a town is not in it
KM = 111.2  # in a degree of latitude


class Shape:
    """A country, state, province or lake: polygons, each a list of rings of (longitude, latitude)."""

    def __init__(self, name: str, polygons: list):
        self.name = name
        self.parts = [(polygon, _box(polygon[0])) for polygon in polygons]

    def part_with(self, lat: float, lon: float):
        for part in self.parts:
            polygon, (west, south, east, north) = part
            if west <= lon <= east and south <= lat <= north and sum(_inside(ring, lat, lon) for ring in polygon) % 2:
                return part
        return None


def get_ready() -> None:
    """Read the outlines and towns. It takes long enough to hold up everything else, so it is done before anyone is waiting."""
    _outlines()
    places.nearest(0, 0)


def _box(points) -> tuple:
    across, up = [p[0] for p in points], [p[1] for p in points]
    return min(across), min(up), max(across), max(up)


def _inside(ring, lat: float, lon: float) -> bool:
    inside, (x1, y1) = False, ring[-1]
    for x2, y2 in ring:
        if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
            inside = not inside
        x1, y1 = x2, y2
    return inside


@places.once
def _outlines() -> dict[str, list[Shape]]:
    layers = {}
    for layer, topology in json.loads(gzip.decompress(OUTLINES.read_bytes())).items():
        (across, up), (west, south) = topology["transform"]["scale"], topology["transform"]["translate"]
        arcs = []
        for arc in topology["arcs"]:
            x = y = 0
            points = []
            for dx, dy in arc:
                x, y = x + dx, y + dy
                points.append((round(x * across + west, 4), round(y * up + south, 4)))
            arcs.append(points)

        def ring(numbers):
            points = []
            for number in numbers:  # neighbours share a border, which one of them follows backwards
                arc = arcs[number] if number >= 0 else arcs[~number][::-1]
                points += arc[1:] if points else arc
            return points

        layers[layer] = [Shape(shape["n"], [[ring(r) for r in polygon] for polygon in shape["p"]])
                         for shape in topology["shapes"]]
    return layers


def _region(lat: float, lon: float):
    """The smallest region with this point in it, and which of its parts. A pin just off the coast gets the region beside it."""
    layers = _outlines()
    away = [(0, 0)] + [(r * math.sin(a * math.pi / 4), r * math.cos(a * math.pi / 4)) for r in (.02, .06, .15) for a in range(8)]
    for up, across in away:
        for layer in ("states", "canada", "south", "countries"):
            for shape in layers[layer]:
                if part := shape.part_with(lat + up, lon + across):
                    return shape, part
    return None, None


def _view(lat: float, lon: float, shape: Shape | None, part) -> tuple[float, float, float]:
    """The middle of the map, and how many kilometres are in one unit of it."""
    narrow = math.cos(math.radians(lat))
    smallest, largest = NARROWEST / WIDTH, WIDEST / WIDTH
    if not shape:
        return lat, lon, largest
    west, south, east, north = part[1]

    def size(box):
        return (box[2] - box[0]) * (box[3] - box[1])

    for _, box in shape.parts:  # with the islands and other pieces near it, but not the tiny or faraway ones
        gap = max((box[0] - part[1][2]) * narrow, (part[1][0] - box[2]) * narrow, box[1] - part[1][3], part[1][1] - box[3])
        if gap * KM < 150 and size(box) > size(part[1]) / 20:
            west, south, east, north = min(west, box[0]), min(south, box[1]), max(east, box[2]), max(north, box[3])
    scale = max((east - west) * KM * narrow / (WIDTH - 2 * EDGE), (north - south) * KM / (HEIGHT - 2 * EDGE), smallest)
    if scale > largest:  # too large to show whole
        return lat, lon, largest
    return (south + north) / 2, (west + east) / 2, scale


def _clip(points: list, low: float, high: float, axis: int) -> list:
    """The part of a ring between two parallel lines."""
    for limit, sign in ((low, 1), (high, -1)):
        kept, before = [], points[-1] if points else None
        for point in points:
            here, there = (point[axis] - limit) * sign, (before[axis] - limit) * sign
            if (here < 0) != (there < 0):
                share = there / (there - here)
                kept.append((before[0] + (point[0] - before[0]) * share, before[1] + (point[1] - before[1]) * share))
            if here >= 0:
                kept.append(point)
            before = point
        points = kept
    return points


def _path(shapes, project, view: tuple) -> str:
    """SVG path data for the parts of shapes that are in view, without details too small to see."""
    drawn = []
    for shape in shapes:
        for polygon, box in shape.parts:
            for turn in (-360, 0, 360):  # the map may lie across the date line
                if box[0] + turn > view[2] or box[2] + turn < view[0] or box[1] > view[3] or box[3] < view[1]:
                    continue
                for ring in polygon:
                    points = [project(y, x + turn) for x, y in ring]
                    points = _clip(_clip(points, -8, WIDTH + 8, 0), -8, HEIGHT + 8, 1)
                    kept = points[:1]
                    for x, y in points[1:]:
                        if abs(x - kept[-1][0]) + abs(y - kept[-1][1]) >= .9:
                            kept.append((x, y))
                    if len(kept) > 2:
                        drawn.append("M" + "L".join(f"{x:.1f} {y:.1f}" for x, y in kept) + "Z")
    return "".join(drawn)


def _cities(view: tuple, project, pin: tuple, title: str) -> list[dict]:
    """Up to four of the largest towns in view, where their names have room."""
    taken = [(pin[0] - 11, pin[1] - 24, pin[0] + 11, pin[1] + 6), (0, 0, 14 + 7 * len(title), 23)]
    found = []
    for town in places.largest(view[1], view[0], view[3], view[2], 60):
        x, y = project(town["lat"], town["lon"] + 360 * round(((view[0] + view[2]) / 2 - town["lon"]) / 360))
        wide = 5.6 * len(town["town"]) + 6
        for left in (False, True):
            box = (x - wide - 4, y - 7, x + 4, y + 7) if left else (x - 4, y - 7, x + wide + 4, y + 7)
            if box[0] < 3 or box[2] > WIDTH - 3 or box[1] < 3 or box[3] > HEIGHT - 3:
                continue
            if all(box[2] < t[0] or box[0] > t[2] or box[3] < t[1] or box[1] > t[3] for t in taken):
                taken.append((box[0] - 6, box[1] - 6, box[2] + 6, box[3] + 6))
                found.append({"name": town["town"], "x": round(x, 1), "y": round(y, 1), "left": left})
                break
        if len(found) == 4:
            break
    return found


@lru_cache(maxsize=1000)
def _title(shape: Shape | None, lat: float, lon: float) -> str:
    if shape and not shape.name:
        return next((s.name for s in _outlines()["countries"] if s.part_with(lat, lon)), "")
    return shape.name if shape else ""


def area(lat: float, lon: float) -> dict:
    """The town, region and country that a pin is in: those of the closest town on the same side of the border."""
    near, layers = places.around(lat, lon), _outlines()
    shape = _region(lat, lon)[0]
    title = _title(shape, lat, lon)
    for km, town in near:
        if title in (town["region"], town["country"]):
            return {"town": town["town"] if km <= TOWN_KM else "", "region": town["region"], "country": town["country"]}
    for layer, country in (("states", "United States"), ("canada", "Canada")):
        if shape in layers[layer] and title:
            return {"town": "", "region": title, "country": country}
    if near:  # the list of towns has another name for this country
        km, town = near[0]
        return {"town": town["town"] if km <= TOWN_KM else "", "region": town["region"], "country": town["country"]}
    country = next((s.name for s in layers["countries"] if s.part_with(lat, lon)), "")
    return {"town": "", "region": title if title != country else "", "country": country}


def draw(lat: float, lon: float) -> dict:
    """A map of the region around a pin: SVG paths, the cities to name on it, and where the pin goes."""
    shape, part = _region(lat, lon)
    middle_lat, middle_lon, scale = _view(lat, lon, shape, part)
    narrow = math.cos(math.radians(min(abs(middle_lat), 85)))

    def project(y, x):
        return WIDTH / 2 + (x - middle_lon) * KM * narrow / scale, HEIGHT / 2 - (y - middle_lat) * KM / scale

    half_wide, half_high = WIDTH / 2 * scale / KM / narrow, HEIGHT / 2 * scale / KM
    view = (middle_lon - half_wide, middle_lat - half_high, middle_lon + half_wide, middle_lat + half_high)
    layers, pin = _outlines(), project(lat, lon)
    title = _title(shape, lat, lon)
    land = [s for layer in ("countries", "canada", "south", "states") for s in layers[layer] if s is not shape]
    return {"width": WIDTH, "height": HEIGHT, "title": title, "land": [_path([s], project, view) for s in land if _seen(s, view)],
            "here": _path([shape], project, view) if shape else "",
            "lakes": _path(layers["lakes"] + layers["nalakes"], project, view),
            "cities": _cities(view, project, pin, title), "pin": {"x": round(pin[0], 1), "y": round(pin[1], 1)}}


def _seen(shape: Shape, view: tuple) -> bool:
    return any(box[0] + turn < view[2] and box[2] + turn > view[0] and box[1] < view[3] and box[3] > view[1]
               for _, box in shape.parts for turn in (-360, 0, 360))
