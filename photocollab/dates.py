"""Exact and approximate dates.

A date is a dict: k is the precision ("day", "month", "season", "year",
"about" or "range"), y the year, and m, d, s and t the month, day, season and
"HH:MM:SS" time where the precision uses them. A season is stored as its first
month. A range of years also has its last year, to.
"""
import re
from calendar import monthrange
from datetime import date, datetime

MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]
SEASONS = {1: "Winter", 4: "Spring", 7: "Summer", 10: "Fall"}
FIRST_YEAR = 1826  # the oldest surviving photograph


class BadDate(ValueError):
    pass


def _int(value, low, high, what):
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise BadDate(f"Enter a valid {what}.") from None
    if not low <= number <= high:
        raise BadDate(f"Enter a valid {what}.")
    return number


def clean(value) -> dict:
    """Return a checked copy of a date, or raise BadDate."""
    if not isinstance(value, dict):
        raise BadDate("Enter a date.")
    kind = value.get("k")
    if kind not in ("day", "month", "season", "year", "about", "range"):
        raise BadDate("Choose how exact the date is.")
    result = {"k": kind, "y": _int(value.get("y"), FIRST_YEAR, date.today().year, "year")}
    if kind == "range":
        result["to"] = _int(value.get("to"), result["y"] + 1, date.today().year, "last year, after the first one")
    if kind == "season":
        result["s"] = _int(value.get("s"), 1, 10, "season")
        if result["s"] not in SEASONS:
            raise BadDate("Enter a valid season.")
    if kind in ("day", "month"):
        result["m"] = _int(value.get("m"), 1, 12, "month")
    if kind == "day":
        result["d"] = _int(value.get("d"), 1, monthrange(result["y"], result["m"])[1], "day")
        time = str(value.get("t") or "").strip()
        if time:
            match = re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?", time)
            if not match:
                raise BadDate("Enter a valid time.")
            result["t"] = f"{match[1]}:{match[2]}:{match[3] or '00'}"
    return result


def label(value: dict | None) -> str:
    if not value:
        return ""
    year = value["y"]
    if value["k"] == "day":
        text = f"{MONTHS[value['m'] - 1]} {value['d']}, {year}"
        return f"{text} at {value['t'][:5]}" if value.get("t") else text
    if value["k"] == "month":
        return f"{MONTHS[value['m'] - 1]} {year}"
    if value["k"] == "season":
        return f"{SEASONS[value['s']]} {year}"
    if value["k"] == "range":
        return f"{year} to {value['to']}"
    return f"About {year}" if value["k"] == "about" else str(year)


def moment(value: dict) -> datetime:
    """The point in time a date is filed under: the start of its period."""
    month = value["s"] if value["k"] == "season" else value.get("m", 1)
    hour, minute, second = map(int, (value.get("t") or "00:00:00").split(":"))
    return datetime(value["y"], month, value.get("d", 1), hour, minute, second)


def within(value: dict, wider: dict) -> bool:
    """Whether a date says the same as another one, only more exactly."""
    if wider["k"] in ("year", "range"):
        return value["k"] in ("day", "month", "season") and wider["y"] <= value["y"] <= wider.get("to", wider["y"])
    if wider["k"] == "month":
        return value["k"] == "day" and (value["y"], value["m"]) == (wider["y"], wider["m"])
    return (wider["k"] == value["k"] == "day" and "t" in value and "t" not in wider
            and {**wider, "t": value["t"]} == value)


def partial(value: dict) -> str:
    """The date as XMP allows it: only the parts that are known."""
    if value["k"] == "day":
        return f"{value['y']:04}:{value['m']:02}:{value['d']:02}" + (f" {value['t']}" if value.get("t") else "")
    return f"{value['y']:04}:{value['m']:02}" if value["k"] == "month" else f"{value['y']:04}"


def from_moment(when: datetime) -> dict:
    value = {"k": "day", "y": when.year, "m": when.month, "d": when.day}
    if when.hour or when.minute or when.second:
        value["t"] = when.strftime("%H:%M:%S")
    return clean(value)


_YEAR = r"(1[89]\d\d|20\d\d)"
_MONTH = "(" + "|".join(name for month in MONTHS for name in (month, month[:3])) + "|Sept)"
_CAMERA_NAME = re.compile(_YEAR + r"-(\d\d)-(\d\d) at (\d\d)-(\d\d)-(\d\d)(?!\d)")
_DATED_NAME = re.compile(r"(?<!\d)" + _YEAR + r"(\d\d)(\d\d)(?!\d)")
_MONTH_YEAR = re.compile(rf"(?<![a-z]){_MONTH}[ ._-]*{_YEAR}(?!\d)", re.IGNORECASE)
_YEAR_MONTH = re.compile(rf"(?<!\d){_YEAR}[ ._-]*{_MONTH}(?![a-z])", re.IGNORECASE)


def _month_number(name: str) -> int:
    return next(i for i, month in enumerate(MONTHS, 1) if month.lower().startswith(name.lower()[:3]))


def _written_in(text: str):
    """Dates written out in one filename or folder name."""
    if match := _DATED_NAME.search(text):
        year, month, day = match.groups()
        if month == "00":
            yield {"k": "year", "y": year}
        elif day in ("00", "01"):  # both are used to mean that the day is not known
            yield {"k": "month", "y": year, "m": month}
        else:
            yield {"k": "day", "y": year, "m": month, "d": day}
    if match := _MONTH_YEAR.search(text):
        yield {"k": "month", "y": match[2], "m": _month_number(match[1])}
    if match := _YEAR_MONTH.search(text):
        yield {"k": "month", "y": match[1], "m": _month_number(match[2])}


def _written_dates(folders: list[str], stem: str):
    """Dates in a hand-made filename or its folders, the most trustworthy first. Some may not be real dates."""
    if match := _CAMERA_NAME.match(stem):
        yield {"k": "day", "y": match[1], "m": match[2], "d": match[3], "t": ":".join(match.groups()[3:])}
    yield from _written_in(stem)
    for depth in range(len(folders) - 1, -1, -1):
        folder, parent = folders[depth], folders[depth - 1] if depth else ""
        if match := re.match(_YEAR + r"\s*[_-]\s*" + _YEAR + r"(?!\d)", folder):
            yield {"k": "range", "y": match[1], "to": match[2]}
        yield from _written_in(folder)
        if re.fullmatch(r"\d{1,2}", folder) and re.fullmatch(_YEAR, parent) and int(folder):
            yield {"k": "month", "y": parent, "m": folder}
        if match := re.match(_YEAR + r"(?![\ds])", folder):  # but not a decade such as 1960s
            yield {"k": "year", "y": match[1]}


def from_path(path: str) -> tuple[dict | None, str | None]:
    """Read a date and a source from yyyymmdd_hhmmss_source, another dated filename, or the folders it is in.

    Only yyyymmdd_hhmmss_source has a real time. In names such as 19591227-120100_p_sc the time just numbers the scans.
    """
    *folders, name = path.split("/")
    stem = name.rsplit(".", 1)[0]
    match = re.fullmatch(r"(\d{8})_(\d{6})(?:_([A-Za-z0-9-]+))?", stem)
    if match:
        try:
            return from_moment(datetime.strptime(match[1] + match[2], "%Y%m%d%H%M%S")), (match[3] or "").lower() or None
        except ValueError:
            pass
    for value in _written_dates(folders, stem):
        try:
            return clean(value), None
        except BadDate:
            continue
    return None, None
