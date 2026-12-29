"""Reads family trees from GEDCOM files (.ged), which programs and websites for family research can all make.

Files come as version 5.5, 5.5.1 and 7, in several older text encodings, and many programs bend the rules. So what is not
understood is left out instead of refusing the file. Only names, birth and death dates and relationships are read.
"""
import re
import unicodedata
from dataclasses import dataclass, field

from . import dates

FILE_BYTES = 30_000_000


class NotATree(ValueError):
    pass


# ---- text ----------------------------------------------------------------

# ANSEL, which older programs write. Its accents come before their letter, and those of Unicode after it.
_LETTERS = dict(zip(b"\xa1\xa2\xa3\xa4\xa5\xa6\xa7\xa8\xa9\xaa\xab\xac\xad\xae\xb0\xb1\xb2\xb3\xb4\xb5\xb6\xb7\xb8\xb9\xba\xbc\xbd"
                    b"\xc0\xc1\xc2\xc3\xc4\xc5\xc6\xc7\xc8\xcf", "ŁØĐÞÆŒʹ·♭®±ƠƯʼʻłøđþæœʺı£ðơư°ℓ℗©♯¿¡ß€ß"))
_ACCENTS = dict(zip(range(0xE0, 0x100), "\u0309\u0300\u0301\u0302\u0303\u0304\u0306\u0307\u0308\u030c\u030a\ufe20\ufe21\u0315\u030b\u0310"
                                        "\u0327\u0328\u0323\u0324\u0325\u0333\u0332\u0326\u031c\u032e\ufe22\ufe23\ufffd\ufffd\u0313\ufffd"))


def _from_ansel(data: bytes) -> str:
    out, accents = [], []
    for byte in data:
        if byte in _ACCENTS:
            accents.append(_ACCENTS[byte])
            continue
        out.append(chr(byte) if byte < 0x80 else _LETTERS.get(byte, "\ufffd"))
        out += accents
        accents = []
    return unicodedata.normalize("NFC", "".join(out))


def text_of(data: bytes) -> str:
    """The text of a file. What it says about its encoding is often wrong, so what can be seen from the bytes goes first."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    if data[:4] == b"0\x00 \x00":
        return data.decode("utf-16-le", "replace")
    if data[:4] == b"\x000\x00 ":
        return data.decode("utf-16-be", "replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        said = re.search(rb"[\r\n]\s*1\s+CHAR\s+(\S+)", data[:5000])
        said = said[1].upper() if said else b""
        if said == b"ANSEL":
            return _from_ansel(data)
        if said.startswith(b"UTF"):  # with a few damaged letters
            return data.decode("utf-8-sig", "replace")
        return data.decode("mac_roman" if said.startswith(b"MAC") else "cp1252", "replace")


# ---- dates ---------------------------------------------------------------

_MONTHS = {name[:3].upper(): number for number, name in enumerate(dates.MONTHS, 1)}
_ONE = re.compile(r"(?:(\d{1,2})\s+)?(?:([A-Z]{3,9})\.?\s+)?(\d{3,4})(?:/\d{1,4})?(?:\s+(?:A\.?D|C\.?E)\.?)?")


def _one(text: str) -> dict | None:
    """A single date, such as 14 MAR 1931, MAR 1931 or 1931."""
    if match := re.fullmatch(r"(\d{4})-(\d\d)-(\d\d)", text):  # not allowed, but clear
        return {"k": "day", "y": int(match[1]), "m": int(match[2]), "d": int(match[3])}
    match = _ONE.fullmatch(text)
    if not match or (match[2] and match[2][:3] not in _MONTHS) or (match[1] and not match[2]):
        return None
    day, month, year = int(match[1] or 0), _MONTHS.get((match[2] or "")[:3]), int(match[3])
    return {"k": "day", "y": year, "m": month, "d": day} if day else {"k": "month", "y": year, "m": month} if month else {"k": "year", "y": year}


def date_of(text: str) -> dict | None:
    """A date as PhotoCollab keeps it, or None if it cannot say this, such as before 1900."""
    text = re.sub(r"\s+", " ", re.sub(r"\([^)]*\)?", "", text)).strip().upper()
    calendar = re.match(r"(@#D([A-Z ]+)@|GREGORIAN\b|JULIAN\b|HEBREW\b|FRENCH_R\b)\s*", text)
    if calendar:
        text = text[calendar.end():]
        if "GREGORIAN" not in calendar[1] and "JULIAN" not in calendar[1]:
            return None
    # Days of the old calendar are up to two weeks earlier, so of those only the year is taken.
    old = bool(calendar and "JULIAN" in calendar[1])
    try:
        if match := re.fullmatch(r"(?:BET|FROM)\.? (.+) (?:AND|TO) (.+)", text):
            first, last = _one(match[1]), _one(match[2])
            if not first or not last or first["y"] > last["y"]:
                return None
            return dates.clean_life({"k": "range", "y": first["y"], "to": last["y"]} if first["y"] < last["y"] else {"k": "year", "y": first["y"]})
        about = re.match(r"(ABT|ABOUT|CAL|EST|CIRCA|CA|C)\b\.? *", text)
        found = _one(re.sub(r"^INT ", "", text[about.end():] if about else text))
        if found and (about or old):
            found = {"k": "about", "y": found["y"]}
        return dates.clean_life(found) if found else None
    except dates.BadDate:
        return None


# ---- people and families -------------------------------------------------

@dataclass
class Person:
    ref: str
    name: str = ""  # empty if the file does not say it, such as for people who are still living
    names: set[str] = field(default_factory=set)  # other ways to write it, such as with the name of a husband
    given: str = ""
    surname: str = ""
    born: dict | None = None
    died: dict | None = None


@dataclass
class Family:
    parents: list[str] = field(default_factory=list)
    children: list[str] = field(default_factory=list)


@dataclass
class Tree:
    people: dict[str, Person]
    families: list[Family]
    odd_dates: int  # birth and death dates that were left out


@dataclass
class _Line:
    tag: str
    value: str
    ref: str = ""
    inside: list["_Line"] = field(default_factory=list)

    def all(self, *tags: str) -> list["_Line"]:
        return [line for line in self.inside if line.tag in tags]

    def value_of(self, tag: str) -> str:
        return next((line.value for line in self.all(tag) if line.value), "")


_LINE = re.compile(r"\s*(\d{1,2})\s+(?:@([^@\s][^@]*)@\s+)?([A-Za-z0-9_]+)(?: (.*))?")
_NOBODY = re.compile(r"[\W\d_]*(living|private|unknown|unnamed|not known|nn|n n|fnu|lnu|infant|stillborn)?[\W\d_]*", re.IGNORECASE)


def _records(text: str) -> list[_Line]:
    top, above = [], []
    for row in re.split(r"[\r\n]+", text):
        match = _LINE.fullmatch(row[:1000])  # names and dates are short
        if not match:  # the rest of a long note, which some programs break without saying so
            continue
        level, line = int(match[1]), _Line(match[3].upper(), (match[4] or "").strip(), match[2] or "")
        if level > len(above):
            continue
        del above[level:]
        (above[-1].inside if above else top).append(line)
        above.append(line)
    return top


def _calm(surname: str) -> str:
    """Many programs write the surname in capitals."""
    return surname.title() if len(surname) > 2 and surname.isupper() else surname


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("/", " ")).strip()


def _read_name(line: _Line) -> tuple[str, str, str]:
    """The whole name, the given names and the surname."""
    match = re.fullmatch(r"([^/]*)/([^/]*)/?(.*)", line.value)
    given, surname, after = (match[1], match[2], match[3]) if match else (line.value, "", "")
    given = _plain(given) or ("" if match and after.strip() else _plain(line.value_of("GIVN")))
    surname = _calm(_plain(surname) or _plain(line.value_of("SURN")))
    after = _plain(after) or ("" if line.value else _plain(line.value_of("NSFX")))
    if not match and surname and given.lower().endswith(surname.lower()):  # without slashes, but with the surname
        given = given[:-len(surname)].strip()
    if _NOBODY.fullmatch(surname):
        surname = ""
    whole = re.sub(r"\s+", " ", " ".join(filter(None, (given, surname, after)))).replace(" ,", ",").strip(" ,")
    return whole[:80].strip(), given, surname


def _read_person(record: _Line) -> tuple[Person, int]:
    person, odd = Person(record.ref), 0
    for line in record.all("NAME"):
        whole, given, surname = _read_name(line)
        if not person.names and not _NOBODY.fullmatch(given):
            person.name, person.given, person.surname = whole, given, surname
        if whole and not _NOBODY.fullmatch(given):
            person.names.add(whole)
        for married in line.all("_MARNM") + record.all("_MARNM"):
            if married.value:
                name = _plain(married.value)
                person.names.add(name if " " in name else f"{given} {_calm(name)}".strip())
    for event, which in (("BIRT", "born"), ("DEAT", "died")):
        said = [line.value_of("DATE") for line in record.all(event) if line.value_of("DATE")]
        if said:  # the first is the one that whoever made the tree prefers
            setattr(person, which, date_of(said[0]))
            odd += getattr(person, which) is None
    try:
        dates.check_life(person.born, person.died)
    except dates.BadDate:
        person.died, odd = None, odd + 1
    return person, odd


def read(data: bytes) -> Tree:
    """The people and families in a file."""
    if data[:4] == b"PK\x03\x04":
        raise NotATree("That is a zipped file. Unzip it first, and choose the .ged file that is in it.")
    records = _records(text_of(data))
    if not records or records[0].tag != "HEAD":
        raise NotATree("That is not a GEDCOM file. Choose a file that ends in .ged.")
    people, odd = {}, 0
    for record in records:
        if record.tag == "INDI" and record.ref:
            people[record.ref], more = _read_person(record)
            odd += more
    if not people:
        raise NotATree("There are no people in that file.")
    families = {record.ref: Family() for record in records if record.tag == "FAM"}

    def add(family: str, whom: str, where: str) -> None:
        them = getattr(families[family], where) if family in families else None
        if them is not None and whom in people and whom not in them:
            them.append(whom)

    pointer = lambda line: line.value.strip("@")
    for record in records:
        if record.tag == "FAM":
            for line in record.all("HUSB", "WIFE"):
                add(record.ref, pointer(line), "parents")
            for line in record.all("CHIL"):
                add(record.ref, pointer(line), "children")
    for record in records:  # some programs say it only here
        if record.tag == "INDI":
            for line in record.all("FAMS"):
                add(pointer(line), record.ref, "parents")
            for line in record.all("FAMC"):
                add(pointer(line), record.ref, "children")
    return Tree(people, [family for family in families.values() if len(family.parents) + len(family.children) > 1], odd)
