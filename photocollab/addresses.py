"""Finds the pin of a typed address.

The address is looked up online, first at OpenStreetMap, which knows many houses in the whole world, then at the U.S.
Census Bureau, which works out where a number is along its street. Only the address itself is sent. When neither
finds it, the pin goes on its town, which is in the list inside the app.
"""
import json
import logging
import re
import threading
import time
import urllib.parse
import urllib.request

from . import __version__, maps, places

log = logging.getLogger("photocollab")
CENSUS = "https://geocoding.geo.census.gov/geocoder/locations/onelineaddress"
SECONDS = 8  # to wait for an answer
PAUSE = 1.1  # seconds between requests: OpenStreetMap allows one a second, from everyone here together
FAR_KM = 60  # from the town that the address names, and it is another address
TOWNS = ("city", "town", "village", "hamlet", "municipality", "suburb")


def fetch(service: str, /, **values) -> object:
    """The JSON answer of a service."""
    request = urllib.request.Request(f"{service}?{urllib.parse.urlencode(values)}",
                                     headers={"User-Agent": f"PhotoCollab/{__version__}", "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=SECONDS) as response:
        return json.loads(response.read(2_000_000))


def _house(text: str) -> str:
    """The house number of an address, such as "412" or "221b", or nothing."""
    found = re.search(r"(?<![\w-])\d+[a-z]?(?![\w-])", text.split(",")[0].lower())
    return found[0] if found else ""


class Lookup:
    """Looks up addresses, one at a time, and remembers the answers."""

    def __init__(self, service: str):
        self.service = service  # the address of a Nominatim search, or nothing to stay offline
        self._known: dict[str, list[dict]] = {}
        self._turn, self._last = threading.Lock(), 0.0

    def find(self, text: str) -> dict:
        """Where an address can be: {"choices": [place, ...], "problem": why there is no better pin, or None}.

        `how` says what each pin is on: a "house", an "estimated" spot along the street, a "street", another "place", the
        "town" or, without a pin, "none".
        """
        towns = places.towns_in(text)
        problem = "The address could not be found."
        if not self.service:
            problem = "Looking up addresses is turned off."
        else:
            try:
                if found := self._online(text, towns):
                    return {"choices": [{"name": text, **one} for one in found], "problem": None}
            except (OSError, ValueError, LookupError, TypeError, AttributeError) as error:  # also when an answer makes no sense
                log.warning("Could not look up an address: %s", type(error).__name__)
                problem = "The address lookup could not be reached."
        return {"choices": in_town(text, towns), "problem": problem}

    def _online(self, text: str, towns: list[dict]) -> list[dict]:
        key = places.plain(text)
        if key in self._known:
            return self._known[key]
        if not self._turn.acquire(timeout=SECONDS):
            raise TimeoutError
        try:
            if key not in self._known:
                found = self._ask(text, towns)
                if len(self._known) >= 1000:
                    self._known.pop(next(iter(self._known)))
                self._known[key] = found
            return self._known[key]
        finally:
            self._turn.release()

    def _ask(self, text: str, towns: list[dict]) -> list[dict]:
        time.sleep(max(0, self._last + PAUSE - time.monotonic()))
        failed = None
        try:
            answers = fetch(self.service, q=text, format="jsonv2", addressdetails=1, limit=5, **{"accept-language": "en"})
            found = [_from_map(answer, _house(text)) for answer in answers]
        except (OSError, ValueError, LookupError, TypeError, AttributeError) as error:
            found, failed = [], error  # the other service may still know it
        finally:
            self._last = time.monotonic()
        found = _likely(found, towns)
        if houses := [one for one in found if one["how"] == "house"]:
            return houses
        abroad = towns and all(town["country"] != "United States" for town in towns)
        if _house(text) and not abroad:
            try:
                matches = fetch(CENSUS, address=text, benchmark="Public_AR_Current", format="json")["result"]["addressMatches"]
                if estimated := _likely([_from_census(match) for match in matches], towns):
                    return estimated
            except (OSError, ValueError, LookupError, TypeError, AttributeError) as error:
                failed = failed or error
        if not found and failed:
            raise failed
        # With a house number, something larger than its street is no answer.
        return [one for one in found if one["how"] == "street" or not _house(text)]


def _pin(lat, lon) -> dict:
    pin = places.clean({"name": "", "lat": lat, "lon": lon})
    return {"lat": pin["lat"], "lon": pin["lon"]}


def _from_map(answer: dict, house: str) -> dict:
    parts = answer.get("address") or {}
    number, road = str(parts.get("house_number") or ""), parts.get("road")
    town = next((parts[kind] for kind in TOWNS if parts.get(kind)), "")
    if number and house and house in re.split(r"[^\da-z]+", number.lower()):
        how = "house"
    elif road and (number or answer.get("category", answer.get("class")) == "highway"):
        how, number = "street", ""
    else:
        how = "place"
    street = " ".join(part for part in (number, road) if part)
    where = answer["display_name"] if how == "place" else places.join(street, town, parts.get("state"), parts.get("country"))
    pin = _pin(answer["lat"], answer["lon"])
    here = maps.area(**pin)
    area = {"town": town or here.get("town", ""), "region": parts.get("state") or here.get("region", ""),
            "country": parts.get("country") or here.get("country", "")}
    return {**pin, "how": how, "where": where, "area": area}


def _from_census(match: dict) -> dict:
    spot = match["coordinates"]
    pin = _pin(spot["y"], spot["x"])
    here, city = maps.area(**pin), (match.get("addressComponents") or {}).get("city")
    return {**pin, "how": "estimated", "where": match["matchedAddress"], "area": {**here, "town": city.title()} if city else here}


def _likely(found: list[dict], towns: list[dict]) -> list[dict]:
    """Without what is far from the towns in the address, and with each answer once."""
    near = [one for one in found if not towns or any(
        places.distance(one["lat"], one["lon"], town["lat"], town["lon"]) <= FAR_KM for town in towns)]
    return list({one["where"]: one for one in reversed(near)}.values())[::-1]


def in_town(text: str, towns: list[dict]) -> list[dict]:
    """The address with its pin on its town, for each town it can be in, or without a pin."""
    found = {}  # the largest of the towns that read the same
    for town in towns:
        found.setdefault(places.join(town["town"], town["region"], town["country"]), town)
    return [{"name": text, "lat": town["lat"], "lon": town["lon"], "how": "town", "where": where}
            for where, town in list(found.items())[:8]] or [{"name": text, "lat": None, "lon": None, "how": "none", "where": ""}]
