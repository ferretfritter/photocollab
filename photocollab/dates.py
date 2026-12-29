"""Exact and approximate dates.

A date is a dict: k is the precision ("day", "month", "season", "year",
"about" or "range"), y the year, and m, d, s and t the month, day, season and
"HH:MM:SS" time where the precision uses them. A season is stored as its first
month. A range of years also has its last year, to. A year or range worked out
from someone's age has the exact first and last day it can be, as ISO dates.
"""
import re
from calendar import monthrange
from datetime import date, datetime, timedelta

MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]
SEASONS = {1: "Winter", 4: "Spring", 7: "Summer", 10: "Fall"}
FIRST_YEAR = 1826  # the oldest surviving photograph
FIRST_BIRTH = 1000  # family trees go back a long way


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


def clean(value, first_year: int = FIRST_YEAR) -> dict:
    """Return a checked copy of a date, or raise BadDate."""
    if not isinstance(value, dict):
        raise BadDate("Enter a date.")
    kind = value.get("k")
    if kind not in ("day", "month", "season", "year", "about", "range"):
        raise BadDate("Choose how exact the date is.")
    result = {"k": kind, "y": _int(value.get("y"), first_year, date.today().year, "year")}
    if kind == "range":
        result["to"] = _int(value.get("to"), result["y"] + 1, date.today().year, "last year, after the first one")
    if kind in ("year", "range") and value.get("first") and value.get("last"):
        try:
            first, last = date.fromisoformat(value["first"]), date.fromisoformat(value["last"])
        except (TypeError, ValueError):
            raise BadDate("Enter a valid date.") from None
        if not first <= last or (first.year, last.year) != (result["y"], result.get("to", result["y"])):
            raise BadDate("Enter a valid date.")
        result.update(first=first.isoformat(), last=last.isoformat())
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


def with_time_of(value: dict | None, old: dict | None) -> dict | None:
    """A new date with the time of the old one, if only the old one has a time. Only an exact day can have one."""
    if value and value["k"] == "day" and "t" not in value and old and "t" in old:
        return {**value, "t": old["t"]}
    return value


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


def clean_life(value, what: str = "birth date") -> dict:
    """Return a checked copy of a birth or death date, which can be before photography but has no time."""
    day = clean(value, FIRST_BIRTH)
    day.pop("t", None)
    if span(day)[0] > date.today():
        raise BadDate(f"That {what} is in the future.")
    return day


def check_life(born: dict | None, died: dict | None) -> None:
    if born and died and "about" not in (born["k"], died["k"]) and span(died)[1] < span(born)[0]:
        raise BadDate(f"The death date, {label(died)}, is before the birth date, {label(born)}.")


def life_label(born: dict | None, died: dict | None) -> str:
    """The years someone lived, such as 1931 to 2004."""
    first, last = (("about " if day["k"] in ("about", "range") else "") + str(day["y"]) if day else "" for day in (born, died))
    return f"{first} to {last}" if first and last else f"born {first}" if first else f"died {last}" if last else ""


def span(value: dict) -> tuple[date, date]:
    """The first and last day a date can mean. People do not agree when seasons start, so they get four months."""
    if "first" in value:
        return date.fromisoformat(value["first"]), date.fromisoformat(value["last"])
    year, last_year = value["y"], value.get("to", value["y"])
    if value["k"] == "day":
        return (date(year, value["m"], value["d"]),) * 2
    if value["k"] == "month":
        return date(year, value["m"], 1), date(year, value["m"], monthrange(year, value["m"])[1])
    if value["k"] == "season":
        month = value["s"]
        first = date(year, month - 1, 1) if month > 1 else date(year - 1, 12, 1)
        return first, date(year, month + 2, monthrange(year, month + 2)[1])
    return date(year, 1, 1), date(last_year, 12, 31)


def _age(born: date, when: date) -> int:
    return when.year - born.year - ((when.month, when.day) < (born.month, born.day))


def age_label(born: dict, taken: dict, died: dict | None = None) -> str:
    """How old someone was in a photo, as exactly as the dates allow."""
    kinds = {born["k"], taken["k"]}
    if died and "about" not in (died["k"], taken["k"]) and span(taken)[0] > span(died)[1]:
        return "after their death"
    (born_first, born_last), (first, last) = span(born), span(taken)
    if "about" in kinds and "range" not in kinds:
        low = high = taken["y"] - born["y"]
    else:
        low, high = _age(born_last, first), _age(born_first, last)
    if high < 0:
        return "not born yet"
    low = max(low, 0)
    if high == 0:
        return "under 1"
    text = f"age {low}" if low == high else f"age {low} to {high}"
    return f"about {text}" if "about" in kinds else text


def clean_age(value) -> int:
    return _int(value, 0, 120, "age, in whole years")


def _birthday(born: date, age: int) -> date:
    try:
        return born.replace(year=born.year + age)
    except ValueError:  # February 29
        return date(born.year + age, 3, 1)


def from_age(born: dict, age: int) -> dict:
    """When someone was this old. A year of life is mostly spread over two calendar years, so this is often a range."""
    first, last = span(born)
    first, last = _birthday(first, age), _birthday(last, age + 1) - timedelta(days=1)
    if first > date.today() or last.year < FIRST_YEAR:
        raise BadDate(f"That age gives {first.year}, which cannot be right. Check the age and the birth date.")
    if born["k"] == "about":
        return {"k": "about", "y": max(first.year, FIRST_YEAR)}
    first, last = max(first, date(FIRST_YEAR, 1, 1)), min(last, date.today())
    days = {"first": first.isoformat(), "last": last.isoformat()}
    if last.year > first.year:
        return {"k": "range", "y": first.year, "to": last.year, **days}
    return {"k": "year", "y": first.year, **days}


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
