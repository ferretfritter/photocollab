"""How people are related. Each relationship is stored both ways, so that it can be read from either person."""

# What someone can be to a person, and what that person then is to them.
BACK = {"parent": "child", "child": "parent", "partner": "partner", "sibling": "sibling",
        "grandparent": "grandchild", "grandchild": "grandparent", "aunt": "niece", "niece": "aunt",
        "cousin": "cousin", "friend": "friend"}


def family_of(con, who: str = "1") -> dict[int, list[dict]]:
    """Everyone's relationships, by the number of the person, in the order of `BACK`. `who` is SQL to only get those of some people."""
    found = {}
    for row in con.execute("SELECT person_id, people.id, people.name, kind FROM family JOIN people ON people.id = other_id"
                           f" WHERE {who} ORDER BY people.name COLLATE NOCASE"):
        found.setdefault(row["person_id"], []).append({key: row[key] for key in ("id", "name", "kind")})
    order = list(BACK)
    return {person: sorted(them, key=lambda one: order.index(one["kind"])) for person, them in found.items()}


def set_family(con, person_id: int, family: dict[str, str]) -> None:
    """Replace a person's relationships with these, given as what each name is to them. New names become people."""
    given = {name.lower(): kind for name, kind in family.items()}
    for row in con.execute("SELECT other_id, name, kind FROM family JOIN people ON people.id = other_id WHERE person_id = ?",
                           (person_id,)).fetchall():
        if given.get(row["name"].lower()) != row["kind"]:
            con.execute("DELETE FROM family WHERE person_id = ? AND other_id = ? OR other_id = ? AND person_id = ?",
                        (person_id, row["other_id"]) * 2)
    for name, kind in family.items():
        con.execute("INSERT OR IGNORE INTO people (name) VALUES (?)", (name,))
        other = con.execute("SELECT id FROM people WHERE name = ?", (name,)).fetchone()["id"]
        con.execute("INSERT OR IGNORE INTO family VALUES (?, ?, ?), (?, ?, ?)", (person_id, other, kind, other, person_id, BACK[kind]))


def set_one(con, name: str, other: str, kind: str | None) -> None:
    """Say what `other` is to someone, or with None that they are not related. The rest of their family stays."""
    con.executemany("INSERT OR IGNORE INTO people (name) VALUES (?)", [(name,), (other,)] if kind else [])
    ids = [con.execute("SELECT id FROM people WHERE name = ?", (one,)).fetchone() for one in (name, other)]
    if all(ids):
        (one,), (two,) = ids
        con.execute("DELETE FROM family WHERE (person_id = ? AND other_id = ? OR other_id = ? AND person_id = ?) AND kind IS NOT"
                    " iif(person_id = ?, ?, ?)", (one, two, one, two, one, kind, BACK.get(kind)))
        if kind:
            con.execute("INSERT OR IGNORE INTO family VALUES (?, ?, ?), (?, ?, ?)", (one, two, kind, two, one, BACK[kind]))


def join_family(con, old: int, new: int, table: str = "family") -> None:
    """Give one person's relationships to another, whose own ones are kept."""
    con.execute(f"UPDATE OR IGNORE {table} SET person_id = ? WHERE person_id = ? AND other_id != ?", (new, old, new))
    con.execute(f"UPDATE OR IGNORE {table} SET other_id = ? WHERE other_id = ? AND person_id != ?", (new, old, new))
    con.execute(f"DELETE FROM {table} WHERE person_id = ? OR other_id = ?", (old, old))
