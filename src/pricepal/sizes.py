"""Reading amounts off labels and shopping lists, such as "12 x 1/2 lb" and "dozen eggs"."""

from __future__ import annotations

import re
from functools import cache
from typing import NamedTuple

# Each size becomes an amount in one of four base units: fl oz, oz, ct or sq ft.
Amount = tuple[float, str]

PACK = "pack"
_UNITS = {
    word: (unit, each)
    for words, unit, each in (
        ("fz floz", "fl oz", 1),
        ("gallon gallons gal gl", "fl oz", 128),
        ("quart quarts qt", "fl oz", 32),
        ("pint pints pt", "fl oz", 16),
        ("ml", "fl oz", 1 / 29.5735),
        ("liter liters lt l", "fl oz", 33.814),
        ("ounce ounces oz", "oz", 1),
        ("pound pounds lb lbs", "oz", 16),
        ("gram grams gr g", "oz", 1 / 28.3495),
        ("kg", "oz", 1000 / 28.3495),
        ("sqft", "sq ft", 1),
        ("count counts ct each ea", "ct", 1),
        ("dozen doz dz", "ct", 12),
        ("pack packs pk", PACK, 1),
    )
    for word in words.split()
}
_GRAMS = {"gram", "grams", "gr", "g"}
_CAPACITIES = {"gallon", "gallons", "gal", "gl", "quart", "quarts", "qt"}
_NUMBERS = {
    word: number
    for number, word in enumerate(
        ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"), 1
    )
}
# Units that can go without a number, as in "a dozen eggs" and "gallon of milk".
_ALONE = {"dozen", "gallon", "quart", "pint", "liter", "pound", "lb"}
_FRACTIONS = {"¼": 0.25, "½": 0.5, "¾": 0.75, "⅓": 1 / 3, "⅔": 2 / 3}
# What follows a number that only says how many there are.
_PIECES = {"bag", "bags", "pc", "pcs", "piece", "pieces"}
# What may follow the number in "250 ml x 4 cans".
_HOLDERS = _PIECES | {"bottles", "bowls", "cans", "cups", "sticks", "t"} | set(_UNITS)
_BIGGEST_CAN = 20  # fl oz
_FEWEST_EGGS = 6  # "12 eggs" is a dozen eggs, but "2 eggs" on a list means two boxes.
_EGG_WORDS = 4

# No label means less or more than this, in ounces and so on.
_LEAST, _MOST = 0.001, 1_000_000

# A number, a word, or any other character.
_TOKEN = re.compile(r"(\d{1,3}(?:,\d{3})+(?!\d)|\d+(?:\.\d+)?|\.\d+)|([a-z]+)|(\S)", re.ASCII)


# Whether there could be an amount in there at all, because most names have none.
_HAS_AMOUNT = re.compile(
    rf"[0-9{''.join(_FRACTIONS)}]"
    rf"|(?<![a-z])(?:half|{'|'.join(sorted(_ALONE | set(_NUMBERS)))})(?![a-z])"
)


class _Token(NamedTuple):
    start: int
    end: int
    number: float | None = None
    word: str = ""
    sign: str = ""


class Measure(NamedTuple):
    """An amount, and where the text says it."""

    unit: str
    amount: float
    start: int
    end: int
    # It's for the whole package, as in "4 x 250 ml".
    whole: bool = False
    # It only counts when nothing else does, as in "20 bags".
    weak: bool = False


class _Scanner:
    """Finds the measures in some text that's in lower case."""

    def __init__(self, text: str) -> None:
        self._tokens = [
            _Token(
                found.start(),
                found.end(),
                float(found[1].replace(",", "")) if found[1] else None,
                found[2] or "",
                found[3] or "",
            )
            for found in (_TOKEN.finditer(text) if _HAS_AMOUNT.search(text) else ())
        ]
        self._end = _Token(len(text), len(text))
        # "Trash Bags, 13 Gallon" says how much fits in one rather than how much there is.
        self._bags = any(token.word in ("bag", "bags") for token in self._tokens)

    def _at(self, place: int) -> _Token:
        return self._tokens[place] if 0 <= place < len(self._tokens) else self._end

    def _is_times(self, place: int) -> bool:
        token = self._at(place)
        return token.word == "x" or token.sign in ("*", "×")

    def _skip(self, place: int, sign: str) -> int:
        return place + (self._at(place).sign == sign)

    def _fraction(self, place: int) -> tuple[float, int] | None:
        """Read "1/2" or "½". Every reading also says where the rest starts."""
        top, line, bottom = self._at(place).number, self._at(place + 1), self._at(place + 2).number
        if top in (1, 2, 3, 5, 7) and line.sign in ("/", "⁄") and bottom in (2, 3, 4, 8):
            return (top / bottom, place + 3) if top < bottom else None
        known = _FRACTIONS.get(self._at(place).sign)
        return (known, place + 1) if known else None

    def _number(self, place: int) -> tuple[float, int] | None:
        if found := self._fraction(place):
            return found
        token, before = self._at(place), self._at(place - 1)
        if token.word in _NUMBERS and len(self._at(place + 1).word) > 1:
            return _NUMBERS[token.word], place + 1
        if token.word == "half" and before.word != "and" and before.sign != "&":
            return 0.5, place + (2 if self._at(place + 1).word == "a" else 1)
        if token.number is None or (
            # In "vitamin B12" the number belongs to the letter.
            len(before.word) == 1 and before.word != "x" and before.end == token.start
        ):
            return None
        # "1 1/2" or "1-1/2"
        more = self._fraction(self._skip(place + 1, "-"))
        return (token.number + more[0], more[1]) if more else (token.number, place + 1)

    def _unit(self, place: int) -> tuple[str, float, int] | None:
        place = self._skip(place, "-")
        word, after = self._at(place).word, self._skip(place + 1, ".")
        if word == "fl" and self._at(after).word == "oz":
            return "fl oz", 1, self._skip(after + 1, ".")
        if word in ("sq", "square") and self._at(after).word in ("ft", "feet", "foot"):
            return "sq ft", 1, self._skip(after + 1, ".")
        if word == "ft" and self._at(after).sign == "²":
            return "sq ft", 1, after + 1
        if word not in _UNITS or (self._bags and word in _CAPACITIES):
            return None
        if word in _GRAMS:
            # Only at the end of a phrase, because "20g Protein" is nutrition rather than size.
            follows = self._at(after)
            ends = follows is self._end or follows.sign in (",", ")")
            if not ends and not self._is_times(after):
                return None
        unit, each = _UNITS[word]
        return unit, each, after

    def _simple(self, place: int) -> tuple[str, float, int] | None:
        """Read a number and its unit."""
        if (found := self._number(place)) and (known := self._unit(found[1])):
            return known[0], found[0] * known[1], known[2]
        return None

    def _measure(self, place: int) -> tuple[Measure, int] | None:
        start = self._at(place).start

        def result(unit: str, amount: float, rest: int, **kinds: bool) -> tuple[Measure, int]:
            return Measure(unit, amount, start, self._at(rest - 1).end, **kinds), rest

        if self._at(place).word == "pack" and self._at(place + 1).word == "of":
            many = self._at(place + 2).number
            return result(PACK, many, place + 3) if many else None
        if simple := self._simple(place):
            unit, amount, rest = simple
            by = self._skip(rest, ")")
            many = self._at(by + 1).number
            if many and unit != PACK and self._is_times(by):  # "250 ml x 4"
                rest = by + (3 if self._at(by + 2).word in _HOLDERS else 2)
                return result(unit, amount * many, rest, whole=True)
            return result(unit, amount, rest)
        if not (found := self._number(place)):
            return self._alone(place, result)
        many, after = found
        each = self._simple(after + 1) if self._is_times(after) else None
        if each and each[0] != PACK:  # "4 x 250 ml"
            return result(each[0], each[1] * many, each[2], whole=True)
        word, follows = self._at(after).word, self._at(after + 1).word
        # Eggs that are also weighed are still sold by the dozen.
        if many >= _FEWEST_EGGS and self._are_eggs(after):
            return result("ct", many, after, whole=True)
        if word in _PIECES or (word in ("tea", "total") and follows in ("bag", "bags")):
            return result("ct", many, after, weak=True)
        return None

    def _are_eggs(self, place: int) -> bool:
        """Whether eggs come next, as in "12 eggs" and "18 large brown eggs"."""
        for each in range(place, place + _EGG_WORDS):
            word = self._at(each).word
            if not word or word in ("egg", "eggs"):
                # But "12 grain egg bread" is no dozen.
                return word == "eggs" or (word == "egg" and each == place)
        return False

    def _alone(self, place: int, result) -> tuple[Measure, int] | None:
        """Read a unit without a number, as in "gallon of milk", but not in "gallon bags"."""
        word = self._at(place).word
        if word not in _ALONE or (self._bags and word in _CAPACITIES):
            return None
        ends = place + 1 == len(self._tokens)
        starts = place == 0 or self._at(place - 1).word in ("a", "one")
        said = ends or (starts and word in ("dozen", "gallon"))
        if self._at(place + 1).word != "of" and (word in ("pound", "lb") or not said):
            return None
        unit, each = _UNITS[word]
        return result(unit, each, place + 1, weak=True)

    def read(self) -> list[Measure]:
        found, place = [], 0
        while place < len(self._tokens):
            if measure := self._measure(place):
                found.append(measure[0])
                place = measure[1]
            else:
                place += 1
        return found


def measures(text: str) -> list[Measure]:
    """Find every amount in some text that's in lower case."""
    return [each for each in _Scanner(text).read() if _LEAST <= each.amount <= _MOST]


def same_size(one: float, other: float) -> bool:
    """Whether two sizes say the same thing, give or take some rounding."""
    return abs(one - other) <= 0.1 * max(one, other)


def _sizes(found: list[Measure]) -> list[Measure]:
    return [each for each in found if each.unit not in (PACK, "ct")]


def read_size(text: str) -> tuple[Amount | None, int]:
    """Read a size, and how many there are if it's unclear whether that's the size of each.

    "Yogurt 4 Pack, 5.3 oz" gives 5.3 oz and 4. "Yogurt, 32 oz" gives 32 oz and 1, and so does
    "Yogurt, 4 x 8 oz".
    """
    found = measures(text.lower())
    strong = [each for each in found if not each.weak]
    packs = {each.amount for each in strong if each.unit == PACK} - {1}
    counts = {each.amount for each in strong if each.unit == "ct"}
    whole = [each for each in strong if each.whole]
    if eggs := [each.amount for each in whole if each.unit == "ct"]:
        return (eggs[0], "ct"), 1
    sizes = _sizes(whole) or _sizes(strong) or _sizes(found)
    if not sizes:
        counts = counts or packs or {each.amount for each in found if each.weak}
        return ((counts.pop(), "ct") if len(counts) == 1 else None), 1
    size = sizes[0]
    # In "Laundry Detergent 100oz, 100 fl oz" the ounces are fluid ounces.
    for other in sizes:
        if other.unit == "fl oz" and other.amount == size.amount:
            size = other
    # "Seltzer 1.5 L, 50.7 fl oz" only says it twice.
    if any(not same_size(each.amount, size.amount) for each in sizes if each.unit == size.unit):
        return None, 1
    amount, many = size.amount, packs | counts - {1}
    if "multipack" in text.lower() and not many:
        return None, 1
    if not size.whole and size.unit != "sq ft" and many:
        count = many.pop()
        if many or count % 1:
            return None, 1
        if not packs or size.unit != "fl oz" or amount > _BIGGEST_CAN:
            return (amount, size.unit), int(count)
        amount *= count  # "Soda 4PK, 12 fl oz" is four cans.
    return (amount, size.unit), 1


@cache
def parse_size(text: str) -> Amount | None:
    """Return the amount in a package, or None if there's no size or it's unclear.

    In "Yogurt 4 Pack, 16 oz" the 16 oz could be one tub or all four.
    """
    size, count = read_size(text)
    return size if count == 1 else None


def without_sizes(text: str) -> str:
    """Take sizes such as "12 fl oz" and "6-pack" out of a name that's in lower case."""
    kept, rest = [], 0
    for measure in measures(text):
        kept.append(text[rest : measure.start])
        rest = measure.end
    return " ".join([*kept, text[rest:]])


_MORE_PACKS = 0.5  # How bad it is to have to buy one more package.
# Sizes that differ more than this measure different things, such as rolls and sheets of paper.
_MOST_PACKS = 20


def packs_for(wanted: float, size: float) -> int:
    """How many packages of some size come closest to an amount."""
    packs = int(wanted / size + 0.5)
    return packs if 1 <= packs <= _MOST_PACKS else 1


def trouble(wanted: float, size: float) -> float:
    """How far off an amount you'd be with packages of some size, and how many it takes."""
    packs = packs_for(wanted, size)
    bought = packs * size
    return max(bought, wanted) / min(bought, wanted) - 1 + _MORE_PACKS * (packs - 1)


def usual_amount(sizes: list[Amount | None]) -> Amount | None:
    """The amount that takes the least trouble to buy, given the sizes that stores sell."""
    units = [size[1] for size in sizes if size]
    if not units:
        return None
    unit = max(units, key=units.count)  # The first of equally common ones.
    amounts = sorted(size[0] for size in sizes if size and size[1] == unit)

    def all_trouble(wanted: float) -> float:
        total = 0.0
        for size in amounts:  # sum() rounds in its own way, and the web app has to agree.
            total += trouble(wanted, size)
        return total

    return min(amounts, key=all_trouble), unit  # The smallest of equally good ones.
