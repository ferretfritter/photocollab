"""Two entries for the same person made into one, such as when a family tree that was imported has someone who was here already.

One of them stays. The other's photos, relationships, dates and notes go to the one that stays, and then the other is gone.
"""
import json

from . import dates, relatives
from .library import Refused

LIFE = ("born", "died")


def _day(row, which: str) -> dict | None:
    return json.loads(row[which]) if row[which] else None


def more_exact(gone, keep) -> list[str]:
    """The dates of the one that goes that say the same as those of the one that stays, only more exactly."""
    return [which for which in LIFE if gone[which] and keep[which] and dates.within(_day(gone, which), _day(keep, which))]


def _both(one: str, other: str) -> str:
    """Two descriptions as one, without saying the same twice."""
    if other.lower() in one.lower():
        return one
    return other if one.lower() in other.lower() else f"{one}\n\n{other}"


def facts(gone, keep, take) -> dict:
    """What is known about the one that stays afterwards, as it is stored. What only one of them has is always kept. Where
    their dates differ, those in `take` come from the one that goes."""
    life = {which: _day(gone, which) if gone[which] and (which in take or not keep[which]) else _day(keep, which) for which in LIFE}
    dates.check_life(**life)
    description = _both(keep["description"], gone["description"])
    links = list(dict.fromkeys(json.loads(keep["links"]) + json.loads(gone["links"])))
    if len(description) > 2000 or len(links) > 20:
        raise Refused(f"The notes about {keep['name']} and {gone['name']} are too long together. Shorten them first, to 2,000 characters and 20 links.")
    return {**{which: json.dumps(day) if day else None for which, day in life.items()}, "description": description, "links": links}


def compare(con, ids: tuple[int, int], where: str, args: list) -> dict:
    """Both people, and where they differ, to choose who stays. `where` limits photos to those that the user may see."""
    rows = [con.execute("SELECT * FROM people WHERE id = ?", (i,)).fetchone() for i in ids]
    everyone = relatives.family_of(con)
    family = [{one["id"]: one for one in everyone.get(i, [])} for i in ids]
    photos = f"SELECT photo_id FROM photo_people WHERE person_id = ? AND {where}"
    better = [set(more_exact(*rows)), set(more_exact(*rows[::-1]))]
    people = []
    for row, them in zip(rows, family):
        face = con.execute(f"SELECT id FROM faces WHERE person_id = ? AND NOT hidden AND {where} ORDER BY score DESC LIMIT 1", (row["id"], *args)).fetchone()
        people.append({"id": row["id"], "name": row["name"], "face": face and face["id"],
                       "count": con.execute(f"SELECT count(*) FROM ({photos})", (row["id"], *args)).fetchone()[0],
                       "born": dates.label(_day(row, "born")), "died": dates.label(_day(row, "died")),
                       "notes": bool(row["description"] or json.loads(row["links"])),
                       "family": [{key: one[key] for key in ("name", "kind")} for one in them.values()]})
    return {"people": people,
            "dates": [{"kind": which, "better": 0 if which in better[0] else 1 if which in better[1] else None}
                      for which in LIFE if rows[0][which] and rows[1][which] and _day(rows[0], which) != _day(rows[1], which)],
            "differ": [{"name": one["name"], "kinds": [one["kind"], family[1][i]["kind"]]}
                       for i, one in family[0].items() if i in family[1] and family[1][i]["kind"] != one["kind"]],
            "related": family[0][ids[1]]["kind"] if ids[1] in family[0] else None,
            "together": con.execute(f"SELECT count(*) FROM ({photos} INTERSECT {photos})", (ids[0], *args, ids[1], *args)).fetchone()[0]}
