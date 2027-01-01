"""Tidying labels, so that every store says the same thing the same way.

Whole Foods puts it all in the name: "365 by Whole Foods Market, Organic Seltzer 8pk, 12 FZ" is
"Organic Seltzer", with eight of 12 fl oz in a pack.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import replace
from math import log
from operator import attrgetter
from statistics import mean, median
from typing import NamedTuple

from pricepal.models import HM, WF, Product
from pricepal.search import SearchIndex, food
from pricepal.sizes import (
    PACK,
    Amount,
    Measure,
    measures,
    parse_size,
    same_size,
    without_sizes,
)
from pricepal.words import HOME, NEAR, WEIGHS, tokenize

_SPELLINGS = {
    "fl oz": r"fl\.? ?oz|fz|fluid ounces?",
    "sq ft": r"sq\.? ?ft|sqft|ft²|square feet",
    "oz": r"ounces?|oz",
    "lb": r"pounds?|lbs?",
    "gallon": r"gallons?|gal|gl",
    "quart": r"quarts?|qt",
    "pint": r"pints?|pt",
    "ml": r"ml",
    "L": r"liters?|lt|l",
    "g": r"grams?|gr|g",
    "ct": r"counts?|ct",
    "each": r"each|ea",
    "dozen": r"dozen|doz",
    "bags": r"bags?",
}
_UNITS = [
    (re.compile(rf"(\d)[ -]?(?:{pattern})(?!\w)\.?", re.IGNORECASE), rf"\1 {unit}")
    for unit, pattern in _SPELLINGS.items()
]
# What's left of "Tea (20 ct), 1 oz" without its sizes: empty parentheses and loose commas.
_LEFTOVERS = [
    (re.compile(r"\((?:\W|eggs)*\)", re.IGNORECASE), " "),
    (re.compile(r"\s+(?=[,)])"), ""),
    (re.compile(r"(?<=\()\s+"), ""),
    (re.compile(r",(?=[,)])"), ""),
    (re.compile(r"\s+"), " "),
]
_PIECES = re.compile(
    r"(?:\bx ?|(?<![\w.]))(\d+) ?-?"
    r"(bags|bars|bowls|cans|cups|p|pcs?|pieces|pouches|sachets|sticks)(?!\w)",
    re.IGNORECASE,
)
# Several in a package, without saying how many. A "Multi Surface Cleaner" is something else.
_SEVERAL = re.compile(
    r"\bmulti[ -]?packs?\b|\bbundle\b|(?<=\bramen )multi\b|\bmulti(?:$| \()", re.IGNORECASE
)
_HOLDERS = re.compile(r"\b(?:bag|bottle|bowl|container|cup|jar)s?\b", re.IGNORECASE)
_ROLLS = re.compile(r"(\d+) (?:count|rolls?) \d+ sheets?(?=, \d+ ct$)", re.IGNORECASE)
_BAGGED = re.compile(r"\b(?:bag|bagged|bunch|clamshell|tray)\b", re.IGNORECASE)
_CANS = re.compile(r"\d ?-?(?:pk|packs?|cans|bottles|pcs)\b|\bpack of \d", re.IGNORECASE)

# These stores' labels don't say whether "4 Pack, 5.3 oz" is the size of one or of all four.
_UNCLEAR = (WF, HM)
_FEWEST = 3  # Similar products that it takes to know what's a typical price.
_MOST = 9
# How much closer one reading has to be to the typical price: this is about 2.5 times.
_SURE = 0.9
_BIGGEST_CAN = 20  # fl oz
_SMALLEST_DRINK = 2.5
_BIGGEST_RAMEN = 5  # oz
# What one of several can weigh, in ounces.
_BIGGEST_NOODLES = 10
_BIGGEST_STICK = 2
_SMALLEST_PIECE = {"bags": 0.03, "sachets": 0.03, "packs": 0}
_SMALLEST = 0.1  # For all other pieces.
_HEAVIEST = 400  # All together: that's 25 lb.
# H Mart's shop has nothing that weighs more than 3 oz for less than 70 cents.
_A_BITE = 3
_CHEAPEST = 70
_BIGGEST_BOTTLE = 300
# What's poured, whichever part of the shop has it.
_POURED = {"cider", "juice", "kombucha", "lemonade", "soda"}
_BREWED = {"coffee", "latte", "tea"}
# Coffee and tea at less than 30 cents an ounce is in a bottle or a can, ready to drink.
_BIGGEST_COFFEE = 17
_CHEAPEST_TO_BREW = 30
_FEWEST_BAGS = 10
# A can that costs this much, at this many times the typical price, must come with more of them.
_DEAR = 450
_TOO_DEAR = 5
_TOO_DEAR_FOR_SEVERAL = 2
# Three products at least this much like another are in the same aisle as it 98% of the time.
_ALIKE = 0.4
_AGREE = 3
# Stores sometimes put food among the cleaning supplies, but a salad bowl does belong there.
_MIXED_UP = ("bakery", "home")
_VERY_ALIKE = 0.5


def spell(size: str) -> str:
    """Write a size like the other stores do: ".75 OZ." is "0.75 oz"."""
    size = re.sub(r"(?<![\d.])\.(?=\d)", "0.", " ".join(size.split()))
    for pattern, unit in _UNITS:
        size = pattern.sub(unit, size)
    return "1 each" if size == "1 ct" else size


def _without(name: str, places: Iterable[tuple[int, int]]) -> str:
    """Cut some places out of a name, along with what they'd leave behind."""
    for start, end in sorted(places, reverse=True):
        name = f"{name[:start]} {name[end:]}"
    for pattern, instead in _LEFTOVERS:
        name = pattern.sub(instead, name)
    return name.strip(" ,-–/*")


def _measures(name: str) -> list[Measure]:
    lower = name.lower()
    # A few letters get longer in lower case, and then the places of sizes would be off.
    return measures(lower) if len(lower) == len(name) else []


def _at_end(name: str) -> list[Measure]:
    """The sizes and counts that a name ends with."""
    found: list[Measure] = []
    end = len(name)
    for each in reversed(_measures(name)):
        if re.search(r"[^\W_]", name[each.end : end]):
            break
        found.insert(0, each)
        end = each.start
    return found


def _is_inside(product: Product) -> bool:
    """Whether the size is somewhere inside the name, as in "Bar, 2.1 Ounce Bar, 1 Count"."""
    size = parse_size(product.name)
    # A 40 oz bottle that's sold by the piece doesn't hold anything yet.
    return size is not None and size[1] != "ct" and product.aisle not in ("home", "")


def _split(product: Product) -> Product:
    """Move the size at the end of a name to its own field."""
    # "Bath Tissue 4 Roll 320 Sheet, 320 CT" says the sheets twice.
    product = replace(product, name=_ROLLS.sub(r"\1 Count", product.name))
    found = [each for each in _at_end(product.name) if each.unit != PACK]
    # "Coffee Pods 10 Count, 3.9 oz" has a size and a count, and "Soymilk 0.5 gal (1.89 L)" two
    # sizes that say the same.
    sizes = [each for each in found if each.unit != "ct"] or found
    if product.aisle in ("home", "") and _HOLDERS.search(product.name):
        sizes = found  # In "Cold Cups 16oz, 10 CT" the ounces are what fits in one.
    if not sizes or (sizes[0].unit == "ct" and _is_inside(product)):
        return product
    size, pack = sizes[-1], product.pack
    if size.unit == "ct" and {each.unit for each in sizes} == {"ct"}:
        if sizes[0].amount < size.amount:
            pack = int(sizes[0].amount)  # "Toilet Paper 4 Count, 360 CT" has 360 sheets on a roll.
        else:
            size = sizes[0]
    elif product.name.startswith(")", size.end) or all(_same(each, size) for each in sizes):
        # In "Hairspray 6oz, 6 FZ" the ounces are fluid ounces.
        size = next((each for each in sizes if each.unit == "fl oz"), sizes[0])
    else:  # The store's own size comes last, as in "Cheese Chew for Dogs 35 LBs, 2.3 OZ".
        sizes = [size]
    name = _without(product.name, [(each.start, each.end) for each in sizes])
    return replace(product, name=name, size=spell(product.name[size.start : size.end]), pack=pack)


def _same(one: Measure, other: Measure) -> bool:
    return one.amount == other.amount or (
        one.unit == other.unit and same_size(one.amount, other.amount)
    )


def tidy(product: Product) -> Product:
    """Take the brand and the size out of a name, and spell the size like other stores do."""
    brand, _, name = product.name.partition(", ")
    branded = product.store == WF and brand.lower() == product.brand.lower()
    # Unless the brand is all it says, as in "Jarlsberg, 10 OZ".
    if branded and re.search("[a-z]", without_sizes(name.lower())):
        product = replace(product, name=name)
    if product.size:
        product = replace(product, size=spell(product.size))
    elif not product.per_lb:
        product = _split(product)
    found = _measures(product.name)
    size = parse_size(product.size)
    if size and product.store == WF and size[1] == "fl oz" and size[0] >= _BIGGEST_BOTTLE:
        # Whole Foods has cans of "355 FZ", which are 355 ml.
        product = replace(product, size=product.size.replace("fl oz", "ml"))
        size = parse_size(product.size)
    counts = {each.amount for each in found if each.unit == "ct" and not each.weak} - {1}
    # Avocados sold as "1 each" can be a bag of four. And some labels weigh eggs, which everyone
    # counts.
    weighed = size and size[1] == "oz" and "egg" in tokenize(product.name)
    if (weighed or product.size == "1 each") and len(counts) == 1:
        size = (counts.pop(), "ct")
        product = replace(product, size=f"{size[0]:g} ct")
    repeated = [
        (each.start, each.end)
        for each in found
        if size and not each.weak and each.unit == size[1] and same_size(each.amount, size[0])
    ]
    if name := _without(product.name, repeated):
        product = replace(product, name=name)
    product = replace(product, size=product.size or _loose(product), aisle=_aisle(product))
    if size and size[1] == "oz" and _is_poured(product):
        product = replace(product, size=f"{size[0]:g} fl oz")  # As in "Whole Milk, 64 oz".
    return product


def _is_poured(product: Product) -> bool:
    word = food(product)
    milk = word == "milk" and "cheese" not in tokenize(product.name)
    return product.aisle in ("dairy", "drinks") and (milk or word in _POURED)


def _loose(product: Product) -> str:
    """Whole Foods sells some fruit and vegetables by the piece without saying so."""
    loose = product.store == WF and product.aisle == "produce" and not product.per_lb
    if loose and WEIGHS.keys() & tokenize(product.name) and not _BAGGED.search(product.name):
        return "1 each"
    return ""


def _aisle(product: Product) -> str:
    """Keep what's ready to drink together: not in with the fruit, nor with tea and coffee."""
    words = tokenize(product.name)
    if product.aisle in ("coffee", "produce") and food(product) in _POURED and "tea" not in words:
        return "drinks"
    brewed = product.aisle == "drinks" and not _BREWED.isdisjoint(words)
    if not product.amount or not (brewed or product.aisle == "coffee"):
        return product.aisle
    size, unit = product.amount
    if unit == "ct":
        return "coffee" if size >= _FEWEST_BAGS else product.aisle
    # A can of it may well say "8.81 oz", like a bag of ground coffee.
    cheap = _cents(product) < _CHEAPEST_TO_BREW * size and (brewed or size <= _BIGGEST_COFFEE)
    return "drinks" if unit == "fl oz" or cheap else "coffee"


class _Count(NamedTuple):
    """How many a label says there are, of what, and where."""

    many: int
    what: str = "packs"
    start: int = 0
    end: int = 0
    # How much the price has to say that the size is for each of them, and for all of them. In
    # between, nobody knows.
    each: float = _SURE
    total: float = -_SURE


def _count(product: Product) -> _Count | None:
    if product.pack > 1:
        # It came after the size, as in "Curry 7 oz 4 Packs", which nearly always means each.
        return _Count(product.pack, each=-_SURE)
    found = [each for each in _measures(product.name) if each.unit in (PACK, "ct")]
    counts = [each for each in found if not each.weak and each.amount > 1 and not each.amount % 1]
    if len({each.amount for each in counts}) == 1:
        return _Count(int(counts[0].amount), start=counts[0].start, end=counts[0].end)
    if not counts and (pieces := _PIECES.search(product.name)) and int(pieces[1]) > 1:
        # "10 sticks" could just be what's inside.
        return _Count(int(pieces[1]), pieces[2].lower(), *pieces.span(), each=_SURE, total=_SURE)
    return None


def _is_each(product: Product, size: Amount, count: _Count) -> bool | None:
    """Whether a size is for each or for all, if what one of them can weigh says so."""
    weight, unit = size
    if unit != "oz":  # "Ice Bar 2.37 fl oz 8 Bars" is clear.
        return True if product.pack > 1 else None
    words = tokenize(product.name)
    noodles = ("noodle" in words or "ramen" in words) and "broth" not in words
    if (
        weight * count.many > _HEAVIEST
        or (count.what == "sticks" and weight > _BIGGEST_STICK)
        or (noodles and weight > _BIGGEST_NOODLES and "soup" not in words)
        or (product.store == HM and weight > _A_BITE and _cents(product) < _CHEAPEST * count.many)
    ):
        return False
    smallest = _SMALLEST_PIECE.get(count.what, _SMALLEST)
    if (noodles and weight <= _BIGGEST_RAMEN) or weight < smallest * count.many:
        return True
    return None


def _cents(product: Product) -> int:
    return product.regular_cents or product.cents


def settle(products: list[Product]) -> list[Product]:
    """Work out whether "4 Pack, 5.3 oz" is the size of one or of all four.

    One of the two makes an ounce cost about as much as it does in the products most like it. If
    neither is clearly better, the size goes back into the name, which means that it isn't known.
    """
    clear, likely, unclear = [], [], []
    for product in products:
        size = parse_size(product.size)
        weighed = size and size[1] in ("oz", "fl oz")
        may_be = weighed and product.store in _UNCLEAR and not product.per_lb
        if may_be and (count := _count(product)):
            (likely if product.pack > 1 else unclear).append((product, size, count))
        else:
            clear.append(product)
    index = _known(clear)
    settled = [_check(index, product) for product in clear] + _judge(index, likely)
    return settled + _judge(_known(settled), unclear)


def _known(products: list[Product]) -> SearchIndex:
    """The products that show what an ounce costs."""
    known = (each for each in products if each.amount and not _SEVERAL.search(each.name))
    return SearchIndex(list(known))


def _judge(index: SearchIndex, labels: list[tuple[Product, Amount, _Count]]) -> list[Product]:
    # A brand packs all its flavors the same way, so judge those together.
    alike: dict[tuple, list[float]] = defaultdict(list)
    for product, size, count in labels:
        alike[product.brand, size, count.many].append(_fits_each(index, product, size, count.many))
    result = []
    for product, size, count in labels:
        fits = mean(alike[product.brand, size, count.many])
        if size[1] == "fl oz" and size[0] <= _BIGGEST_CAN:
            # The likes of "Soda 4PK, 12 fl oz" are nearly always cans or bottles.
            drink = product.aisle in ("drinks", "alcohol")
            cans, sips = _CANS.search(product.name), size[0] / count.many < _SMALLEST_DRINK
            said = count.what == "packs"
            if (drink and (cans or (said and sips))) or (cans and (sips or fits > -_SURE)):
                fits = _SURE
        is_each = _is_each(product, size, count)
        if is_each or (is_each is None and fits >= count.each):
            name = _without(product.name, [(count.start, count.end)])
            product = replace(product, name=name, pack=count.many)
        elif is_each is None and fits > count.total:
            product = replace(product, name=f"{product.name}, {product.size}", size="", pack=1)
        else:
            product = replace(product, pack=1)
        result.append(product)
    return result


def _fits_each(index: SearchIndex, product: Product, size: Amount, count: int) -> float:
    """How much better the price fits if that's the size of each, rather than of all of them."""
    typical = _typical(index, product, size[1])
    if not typical:
        return 0.0
    total = log(_cents(product) / size[0] / typical)
    return abs(total) - abs(total - log(count))


def _check(index: SearchIndex, product: Product) -> Product:
    """Spot labels that only say how big one of several is, by their price."""
    size = parse_size(product.size)
    stated = product.store not in _UNCLEAR or product.per_lb or product.pack > 1
    if stated or not size or size[1] not in ("oz", "fl oz"):
        return product
    several = _SEVERAL.search(product.name)
    can = size[1] == "fl oz" and size[0] <= _BIGGEST_CAN and product.aisle in ("drinks", "dairy")
    ramen = size[0] <= _BIGGEST_RAMEN and "ramen" in tokenize(product.name)
    if several and (can or ramen):
        return replace(product, pack=0)
    if not several and not (can and _cents(product) >= _DEAR):
        return product
    one = replace(product, name=_SEVERAL.sub(" ", product.name))
    typical = _typical(index, one, size[1])
    limit = _TOO_DEAR_FOR_SEVERAL if several else _TOO_DEAR
    if typical and _cents(product) / size[0] >= limit * typical:
        return replace(product, pack=0)
    return product


def _typical(index: SearchIndex, product: Product, unit: str) -> float | None:
    """What an ounce of the products most like this one costs, or None if there are too few."""
    prices: dict[str, list[float]] = defaultdict(list)
    for other in index.alike(product):
        if other.sku != product.sku and other.amount and len(prices[other.amount[1]]) < _MOST:
            prices[other.amount[1]].append(_cents(other) / other.amount[0])
    return median(prices[unit]) if len(prices[unit]) >= _FEWEST else None


def _guess_aisles(products: list[Product]) -> list[Product]:
    """Put products where the three most like them are, if their own aisle is missing or wrong.

    Eggs and the like have a usual aisle if nothing else helps.
    """
    index = SearchIndex([product for product in products if product.aisle])
    result = []
    for product in products:
        if not product.aisle:
            aisle = _aisle_of_others(index, product, _ALIKE)
            usual = HOME.get(food(product), ())
            if not aisle and len(usual) == 1:
                (aisle,) = usual
            product = replace(product, aisle=aisle)
        elif _may_be_wrong(product):
            aisle = _aisle_of_others(index, product, _VERY_ALIKE)
            if aisle and (product.aisle, aisle) not in NEAR:
                product = replace(product, aisle=aisle)
        result.append(product)
    return result


def _may_be_wrong(product: Product) -> bool:
    """Lidl has had milk among the cleaning supplies, and peanut butter in with the wine."""
    solid = product.amount is not None and product.amount[1] == "oz"
    return product.aisle in _MIXED_UP or (product.aisle == "alcohol" and solid)


def _aisle_of_others(index: SearchIndex, product: Product, least: float) -> str:
    """The aisle that the three products most like this one agree on, if they do."""
    others = index.alike(replace(product, aisle=""), least)
    aisles = [other.aisle for other in others if other.sku != product.sku][:_AGREE]
    return aisles[0] if len(aisles) == _AGREE and len(set(aisles)) == 1 else ""


def clean(products: list[Product], old: list[Product]) -> list[Product]:
    """Tidy every label, and settle what's unclear. ``old`` is what the store had before."""
    aisles = {product.sku: product.aisle for product in old if product.sku}
    products = [
        product if product.aisle else replace(product, aisle=aisles.get(product.sku, ""))
        for product in products
    ]
    products = settle(_guess_aisles([tidy(product) for product in products]))
    # Similar products next to each other make the files a sixth smaller to download.
    return sorted(products, key=attrgetter("aisle", "brand", "name", "sku"))
