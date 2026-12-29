"""Where everyone goes in the family tree, and the lines between them.

Parents are a row above their children, and partners stand side by side. People who are related in any way are drawn
together. What has no line of its own, such as cousins whose grandparents nobody entered, gets a dashed one if nothing else
connects the two, and is always listed in words too, so that nothing people entered is left out.
"""
from collections import defaultdict

CARD_WIDTH, CARD_HEIGHT = 136, 158
MIDDLE = 50  # how far below the top of a card the line between partners is, which is the middle of the face
BESIDE_PARTNER, BESIDE_OTHERS, MARGIN, LANE, TWEEN = 40, 26, 24, 14, 20
STEP = CARD_WIDTH + BESIDE_PARTNER

# How many generations someone of this kind is above the person, those that say the most about the tree first.
ABOVE = {"parent": 1, "partner": 0, "sibling": 0, "grandparent": 2, "aunt": 1, "cousin": 0}
SAME = {"child": "parent", "grandchild": "grandparent", "niece": "aunt"}


def _pairs(links) -> list[tuple[int, str, int]]:
    """Each relationship once, as (one, what they are to the other, other)."""
    found = set()
    for person, kind, other in links:  # `other` is a `kind` of `person`
        if kind in SAME:
            found.add((person, SAME[kind], other))
        elif kind in ("partner", "sibling", "cousin", "friend"):
            found.add((min(person, other), kind, max(person, other)))
        else:
            found.add((other, kind, person))
    return sorted(found)


class _Generations:
    """Puts people in rows, as far as what was entered fits together."""

    def __init__(self):
        self.up, self.height = {}, {}

    def root(self, one):
        height = 0
        while self.up.get(one, one) != one:
            height += self.height[one]
            one = self.up[one]
        return one, height

    def join(self, one, other, above) -> bool:
        """Say that `one` is so many rows above `other`. False if that is impossible with what is known already."""
        (a, height_a), (b, height_b) = self.root(one), self.root(other)
        if a == b:
            return height_a - height_b == above
        self.up[a], self.height[a] = b, height_b + above - height_a
        return True


def layout(links, order) -> dict:
    """The drawing for these (person, what `other` is to them, other). `order` has all people, the oldest first."""
    rank = {person: at for at, person in enumerate(order)}
    pairs = _pairs(links)
    kin = sorted((pair for pair in pairs if pair[1] != "friend"), key=lambda pair: (list(ABOVE).index(pair[1]), rank[pair[0]], rank[pair[2]]))
    rows, fits = _Generations(), set()
    for one, kind, other in kin:
        if rows.join(one, other, ABOVE[kind]):
            fits.add((one, kind, other))
    groups = defaultdict(list)
    for person in order:
        if any(person in (one, other) for one, _, other in kin):
            groups[rows.root(person)[0]].append(person)
    trees, listed = [], []
    for people in sorted(groups.values(), key=len, reverse=True):
        inside = set(people)
        tree = _Tree(people, [pair for pair in kin if pair[0] in inside and pair in fits], {p: rows.root(p)[1] for p in people}, rank)
        trees.append(tree.draw())
        listed += [pair for pair in kin if pair[0] in inside and (pair not in fits or not tree.says(*pair))]
    related = {person for people in groups.values() for person in people}
    listed += [pair for pair in pairs if pair[1] == "friend"]
    return {"card": {"width": CARD_WIDTH, "height": CARD_HEIGHT}, "trees": trees,
            "friends": [p for p in order if p not in related and any(p in (one, other) for one, _, other in pairs)],
            "also": [{"one": one, "kind": kind, "other": other} for one, kind, other in listed]}


class _Family:
    """A line from parents to their children. Without parents it joins brothers and sisters, and without children partners."""

    def __init__(self, parents=(), children=()):
        self.parents, self.children = tuple(parents), tuple(children)


class _Block:
    """People who stay next to each other: partners, and the parents of the same child. `line` is where only a line passes."""

    def __init__(self, row, people):
        self.row, self.people, self.x = row, people, 0.0

    @property
    def width(self):
        return len(self.people) * STEP - BESIDE_PARTNER if self.people else 0

    def middle(self, person) -> float:
        return self.people.index(person) * STEP + CARD_WIDTH / 2 if self.people else 0


class _Tree:
    def __init__(self, people, pairs, height, rank):
        self.rank = rank
        top = max(height.values())
        self.row = {person: top - height[person] for person in people}
        self.parents, self.partners, self.siblings = defaultdict(set), defaultdict(set), defaultdict(set)
        for one, kind, other in pairs:
            if kind == "parent":
                self.parents[other].add(one)
            elif kind in ("partner", "sibling"):
                near = self.partners if kind == "partner" else self.siblings
                near[one].add(other)
                near[other].add(one)
        self.people = people
        self._make_families()
        self._make_blocks()
        self._find_loose(pairs)
        self._order()
        self._place()

    # What is in the tree.

    def _make_families(self) -> None:
        children = defaultdict(list)
        for person in self.people:
            if self.parents[person]:
                children[frozenset(self.parents[person])].append(person)
        self.families = [_Family(sorted(parents, key=self.rank.get), them) for parents, them in children.items()]
        seen = set()
        for person in self.people:  # brothers and sisters without a parent in common
            group, look = [], [person]
            while look:
                one = look.pop()
                if one not in seen:
                    seen.add(one)
                    group.append(one)
                    look += [other for other in self.siblings[one] if not self.parents[one] & self.parents[other]]
            if len(group) > 1:
                self.families.append(_Family(children=sorted(group, key=self.rank.get)))

    def _make_blocks(self) -> None:
        near = defaultdict(set)
        for person in self.people:
            near[person] |= self.partners[person]
        for family in self.families:
            for one in family.parents:
                near[one] |= set(family.parents) - {one}
        self.block = {}
        ends = sorted(self.people, key=lambda p: (len(near[p]) != 1, self.rank[p]))  # start at someone at the end of a row of partners
        for person in ends:
            if person in self.block:
                continue
            row, look = [], [person]
            while look:
                one = look.pop()
                if one not in row:
                    row.append(one)
                    look += sorted(near[one] - set(row), key=lambda p: (p in self.partners[one], len(near[p]), -self.rank[p]))
            block = _Block(self.row[person], row)
            self.block.update(dict.fromkeys(row, block))
        self.blocks = list(dict.fromkeys(self.block[person] for person in self.people))

    def beside(self, one, other) -> bool:
        block = self.block[one]
        return block is self.block[other] and abs(block.people.index(one) - block.people.index(other)) == 1

    def says(self, one, kind, other) -> bool:
        """Whether the solid lines show this relationship, also if they show it through others."""
        def parents(who):
            return {parent for person in who for parent in self.parents[person]}

        def siblings(who):
            return {p for p in self.people for person in who if p != person and (self.parents[p] & self.parents[person] or p in self.siblings[person])}

        def partners(who):
            return {partner for person in who for partner in self.partners[person]}

        if kind == "grandparent":
            found = parents(parents({other}))
        elif kind == "aunt":
            found = siblings(parents({other}))
        elif kind == "cousin":
            return bool(siblings(parents({other})) & parents({one}))
        else:
            return True
        return one in found | partners(found)

    def _find_loose(self, pairs) -> None:
        """The relationships that get a dashed line, because without it the two would not be connected."""
        joined = _Generations()
        for person in self.people:
            joined.join(self.block[person].people[0], person, 0)
        for family in self.families:
            for person in (*family.parents, *family.children):
                joined.join((family.parents or family.children)[0], person, 0)
        self.loose = []
        for one, kind, other in pairs:
            if joined.root(one)[0] != joined.root(other)[0]:
                joined.join(one, other, 0)
                self.loose.append((one, other))

    # Who comes next to whom.

    def _order(self) -> None:
        """Start with families together and the oldest child first, and then swap what makes lines cross less."""
        self.joints = []  # what a line connects: a block with some of its people above, and others below
        for family in self.families:
            if family.children:
                if family.parents:
                    above = self.block[family.parents[0]]
                else:  # an empty place above them keeps brothers and sisters together
                    above = _Block(self.row[family.children[0]] - 1, [])
                    self.blocks.append(above)
                self.joints.append((above, family.parents, [(self.block[child], child) for child in family.children]))
        for one, other in self.loose:
            one, other = sorted((one, other), key=self.row.get)
            if self.row[other] - self.row[one] == 1:
                self.joints.append((self.block[one], (one,), [(self.block[other], other)]))
            else:
                above = _Block(self.row[other] - 1, [])
                self.blocks.append(above)
                self.joints.append((above, (), [(self.block[other], other)] + ([(self.block[one], one)] if self.row[one] == self.row[other] else [])))
                if self.row[one] < self.row[other]:
                    self.joints.append((self.block[one], (one,), [(above, None)]))
        self.up, self.down = defaultdict(list), defaultdict(list)
        for joint in self.joints:
            self.down[joint[0]].append(joint)
            for block, _ in joint[2]:
                self.up[block].append(joint)
        self.rows = defaultdict(list)
        seen = set()

        def visit(start):
            look = [start]
            while look:
                block = look.pop()
                if block in seen:
                    continue
                seen.add(block)
                self.rows[block.row].append(block)
                near = [other for joint in self.down[block] for other, _ in joint[2]] + [joint[0] for joint in self.up[block]]
                look += reversed([other for other in near if other not in seen])

        for block in sorted(self.blocks, key=lambda b: (b.row, min((self.rank[p] for p in b.people), default=-1))):
            visit(block)
        self.levels = sorted(self.rows)
        self._spread()
        best, kept = self._crossings(), self._arrangement()
        for turn in range(12):
            if not best:
                break
            downwards = turn % 2 == 0
            for level in self.levels if downwards else self.levels[::-1]:
                self.rows[level].sort(key=lambda b: self._pull(b, up=downwards))
                self._spread(level)
            if (now := self._crossings()) < best:
                best, kept = now, self._arrangement()
        self._arrange(kept)
        for _ in range(4):
            if not best or not self._improve():
                break

    def _arrangement(self):
        return {level: list(blocks) for level, blocks in self.rows.items()}, {block: list(block.people) for block in self.blocks}

    def _arrange(self, kept) -> None:
        for level, blocks in kept[0].items():
            self.rows[level] = list(blocks)
        for block, people in kept[1].items():
            block.people = list(people)
        self._spread()

    def _spread(self, *levels) -> None:
        for level in levels or self.levels:
            x = 0
            for block in self.rows[level]:
                block.x = x
                x += block.width + BESIDE_OTHERS

    @staticmethod
    def _anchor(joint) -> float:
        above, parents, _ = joint
        return above.x + (sum(map(above.middle, parents)) / len(parents) if parents else 0)

    def _pull(self, block, up: bool) -> float:
        """Where the lines of a block come from, or where it is if it has none on that side."""
        if up:
            at = [self._anchor(joint) for joint in self.up[block]]
        else:
            at = [other.x + other.middle(person) for joint in self.down[block] for other, person in joint[2]]
        return sum(at) / len(at) if at else block.x + block.width / 2

    def _crossings(self, *levels) -> int:
        """How often lines cross between each of these rows and the row below it."""
        total = 0
        for level in levels or self.levels:
            lines = sorted((self._anchor(joint), other.x + other.middle(person)) for block in self.rows.get(level, ())
                           for joint in self.down[block] for other, person in joint[2])
            for at, (start, end) in enumerate(lines):
                total += sum(1 for before, below in lines[:at] if before < start and below > end)
        return total

    def _improve(self) -> bool:
        better = False
        for level in self.levels:
            row, near = self.rows[level], (level - 1, level)
            now = self._crossings(*near)
            for at in range(len(row)):
                if not now:
                    break
                tries = [lambda: row[at].people.reverse()] * (len(row[at].people) > 1)
                if at + 1 < len(row):
                    tries.append(lambda: row.__setitem__(slice(at, at + 2), row[at:at + 2][::-1]))
                for change in tries:  # each of them also takes itself back
                    change()
                    self._spread(level)
                    if (then := self._crossings(*near)) < now:
                        now, better = then, True
                    else:
                        change()
                        self._spread(level)
        return better

    # Where exactly.

    def _place(self) -> None:
        """Move everyone towards the middle of their relatives, as far as those beside them leave room."""
        for turn in range(80):
            for level in self.levels if turn % 2 else self.levels[::-1]:
                blocks, wishes = self.rows[level], []
                for block in blocks:
                    wish = []
                    for joint in self.up[block]:
                        own = [person for other, person in joint[2] if other is block]
                        wish += [self._anchor(joint) - block.middle(person) for person in own]
                    for joint in self.down[block]:
                        below = [other.x + other.middle(person) for other, person in joint[2]]
                        wish.append((min(below) + max(below)) / 2 - (self._anchor(joint) - block.x))
                    wishes.append((sum(wish) / len(wish) if wish else block.x, max(len(wish), .1)))
                self._settle(blocks, wishes)
        left = min(block.x for block in self.blocks if block.people)
        for block in self.blocks:
            block.x = round(block.x - left) + MARGIN

    @staticmethod
    def _settle(blocks, wishes) -> None:
        """The places nearest to the wishes that keep the order and leave room between the blocks."""
        groups, before, offsets = [], 0, []
        for block, (wish, weight) in zip(blocks, wishes):
            offsets.append(before)
            groups.append([wish - before, weight, 1])
            before += block.width + BESIDE_OTHERS
            while len(groups) > 1 and groups[-2][0] > groups[-1][0]:
                (a, heavy, many), (b, light, few) = groups[-2:]
                groups[-2:] = [[(a * heavy + b * light) / (heavy + light), heavy + light, many + few]]
        at = 0
        for place, _, many in groups:
            for i in range(at, at + many):
                blocks[i].x = place + offsets[i]
            at += many

    def center(self, person) -> int:
        block = self.block[person]
        return round(block.x + block.middle(person))

    def draw(self) -> dict:
        """The cards and lines, in pixels. The lines that run across between two rows each get a height of their own."""
        levels = range(max(self.row.values()) + 1)
        families = [family for family in self.families if family.children]
        apart = {(min(p, other), max(p, other)) for p in self.people for other in self.partners[p] if not self.beside(p, other)}
        apart -= {(min(a, b), max(a, b)) for family in families for a in family.parents for b in family.parents if a != b}
        families += [_Family(parents=pair) for pair in sorted(apart)]
        gap = lambda family: self.row[family.children[0]] - 1 if family.children else self.row[family.parents[0]]
        ends = self._ends(families, gap)
        lanes, deep = {}, defaultdict(int)
        for family in sorted(families, key=lambda f: max(x for x, _ in ends[f][0] + ends[f][1]) - min(x for x, _ in ends[f][0] + ends[f][1])):
            xs = [x for x, _ in ends[family][0] + ends[family][1]]
            taken = {lane for other, (lane, low, high) in lanes.items() if gap(other) == gap(family) and low <= max(xs) + 8 and high >= min(xs) - 8}
            lane = next(i for i in range(len(families) + 1) if i not in taken)
            lanes[family] = (lane, min(xs), max(xs))
            deep[gap(family)] = max(deep[gap(family)], lane + 1)
        curved = any(self.row[one] == self.row[other] == 0 for one, other in self.loose)
        y, tops = max(MARGIN, TWEEN * 2 * curved, (deep[-1] and TWEEN + deep[-1] * LANE)), {}
        for level in levels:
            tops[level] = y
            y += CARD_HEIGHT + TWEEN * 2 + max(0, deep[level] - 1) * LANE
        height = tops[levels[-1]] + CARD_HEIGHT + (TWEEN + deep[levels[-1]] * LANE if deep[levels[-1]] else MARGIN)
        lines = []
        for person in self.people:
            block = self.block[person].people
            at = block.index(person)
            if at + 1 < len(block) and block[at + 1] in self.partners[person]:
                lines.append(f"M{self.center(person)} {tops[self.row[person]] + MIDDLE}H{self.center(block[at + 1])}")
        for family in families:
            above, below = ends[family]
            lane, low, high = lanes[family]
            level = gap(family)
            # Counted from the row below for families, so that those without parents stay close to the children.
            bar = tops[level + 1] - TWEEN - lane * LANE if family.children else tops[level] + CARD_HEIGHT + TWEEN + lane * LANE
            path = f"M{low} {bar}H{high}" if high > low else ""
            path += "".join(f"M{x} {tops[level] + (MIDDLE if joined else CARD_HEIGHT)}V{bar}" for x, joined in above)
            path += "".join(f"M{x} {bar}V{tops[level + 1]}" for x, _ in below)
            lines.append(path)
        dashed = []
        for one, other in self.loose:
            one, other = sorted((one, other), key=lambda p: (self.row[p], self.center(p)))
            a, b, top, bottom = self.center(one), self.center(other), tops[self.row[one]], tops[self.row[other]]
            if top == bottom:
                dashed.append(f"M{a} {top}C{a} {top - 34} {b} {top - 34} {b} {top}")
            else:
                start, half = top + CARD_HEIGHT, (bottom - top - CARD_HEIGHT) / 2
                dashed.append(f"M{a} {start}C{a} {start + half:g} {b} {bottom - half:g} {b} {bottom}")
        width = max(self.center(person) for person in self.people) + CARD_WIDTH // 2 + MARGIN
        return {"width": width, "height": height, "lines": lines, "dashed": dashed,
                "people": [{"id": person, "x": self.center(person) - CARD_WIDTH // 2, "y": tops[self.row[person]]}
                           for person in sorted(self.people, key=lambda p: (self.row[p], self.center(p)))]}

    def _ends(self, families, gap) -> dict:
        """Where the lines of each family start and end, as (x, whether it starts between two partners). Lines of different
        families do not start or end at the same place, because they would look like one."""
        wanted = defaultdict(list)  # at the bottom and top of each card
        for family in families:
            couple = len(family.parents) == 2 and family.children and family.parents[1] in self.partners[family.parents[0]] and self.beside(*family.parents)
            family.couple = bool(couple)
            for person in () if couple else family.parents:
                wanted[person, "bottom"].append(family)
            for person in family.children:
                wanted[person, "top"].append(family)
        at = {(person, side, family): self.center(person) + round((i - (len(them) - 1) / 2) * 16)
              for (person, side), them in wanted.items() for i, family in enumerate(them)}
        below = {family: [(at[child, "top", family], False) for child in family.children] for family in families}
        above, taken = {}, defaultdict(set)
        for family in families:
            others = {x for other in families if other is not family and gap(other) == gap(family) for x, _ in below[other]} | taken[gap(family)]
            own = [x for x, _ in below[family]]
            starts = [round(sum(map(self.center, family.parents)) / 2)] if family.couple else [at[p, "bottom", family] for p in family.parents]
            above[family] = []
            for x in starts:
                near = min(own, key=lambda child: abs(child - x), default=x)
                tries = ([near] if abs(near - x) <= 10 else []) + [x + shift for shift in (0, 8, -8, 14, -14)]  # without a small bend
                x = next((x for x in tries if all(abs(x - other) > 5 for other in others)), x)
                taken[gap(family)].add(x)
                above[family].append((x, family.couple))
        return {family: (above[family], below[family]) for family in families}
