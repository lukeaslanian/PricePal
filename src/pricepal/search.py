"""Product search, and lining up the same thing across stores.

Search ranks what a thing *is* above what merely mentions it.

Searching "carrots" should list bags of carrots before carrot cake. Product names put the noun
that says what the product is at the end of a phrase ("Organic Rainbow Carrots", "Butter,
Unsalted"), so matches on that word score higher than matches elsewhere in the name.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import pairwise
from math import sqrt

from rapidfuzz import fuzz

from pricepal.models import Product
from pricepal.sizes import Amount, packs_for, parse_size, usual_amount, without_sizes
from pricepal.words import (
    ADJECTIVES,
    AISLES_OF,
    ANIMAL,
    ANYTHING,
    COLORS,
    DIFFERENT,
    EITHER,
    FLAVORS,
    HOME,
    IMITATION,
    NEAR,
    PARTS,
    PLAIN,
    PREMIUM,
    TYPED,
    USUAL,
    WEIGHS,
    counts,
    fold,
    rename,
    split,
    tokenize,
)

_PARENTHESES = re.compile(r"\([^)]*\)|\[[^\]]*\]")
_SEGMENTS = re.compile(r",|:|\s[-–]\s|/")
# What follows these says more about the words before them, but not in "3-in-1" and "bone in".
_QUALIFIER = re.compile(r"(?<=\w )(?<!\bbone )(?:with|in|for|from)\b")
_WITHOUT = re.compile(r"\bno\W+(?:added )?\w+(?: added)?\b")
_COUNT = re.compile(r"^([0-9]{1,6}) +(?=[a-z])")
_OF_A_KIND = {"flavor", "scent"}

_HOUSE_BRAND_BONUS = 0.05
_PHRASE_BONUS = 0.1
_USUAL_BONUS = 0.15
_DIFFERENT_PENALTY = 0.3
_PREMIUM_PENALTY = 0.1
_OUT_OF_STOCK_PENALTY = 0.3
_SIZE_BONUS = 0.3
# "Ginger" is the root rather than the capsules, unless the search says otherwise.
_FRESH_BONUS = {"produce": 0.2, "meat": 0.1, "seafood": 0.1}
_HOME_BONUS = 0.2
# For words that only start like one in the search, when that's a word too: grapefruit isn't grape.
_LONGER = 0.8
# How much a good price counts among products that match about as well as the best one.
_PRICE_BONUS = 0.3
_TINY_PENALTY = 0.2
_TYPICAL = 5  # How many of the best matches at each store say what size is usual.
# Packages are tiny if it takes more than three for the usual amount, and doubly so beyond six.
_MANY = 3
_MOST_PACKS = 6  # Nobody buys seven to get the usual amount.
_EACH_PACK = 0.05  # How much dearer it may be to buy one package fewer.
_ABOUT_AS_WELL = 0.3

_MIN_COVERAGE = 0.6
_MIN_TYPO_RATIO = 80


_DRY_OUNCE = 0.75  # What a fluid ounce of berries or cherry tomatoes weighs.


def _weigh(size: Amount, words: list[str], dry: bool = False) -> Amount:
    """Turn a size into ounces if possible, so that stores can be compared.

    A lemon, a bag of lemons and lemons by the pound all have a weight. And a fluid ounce of most
    other food weighs about an ounce.
    """
    amount, unit = size
    if unit == "ct" and words and words[-1] in WEIGHS:
        return float(amount * WEIGHS[words[-1]]), "oz"
    if unit == "fl oz":
        return amount * (_DRY_OUNCE if dry else 1), "oz"
    return size


def asked_size(query: str) -> tuple[Amount | None, str]:
    """Split "2 lb ground beef" or "6 bananas" into how much is wanted, and of what."""
    query = query.strip().lower()
    if size := parse_size(query):
        name = fold(without_sizes(query))
        return _weigh(size, tokenize(name)), name
    if (count := _COUNT.match(query)) and int(count[1]):
        size = _weigh((int(count[1]), "ct"), tokenize(query))
        if size[1] == "oz":
            return size, fold(query[count.end() :])
    return None, fold(without_sizes(query))


def comparable(product: Product) -> Amount | None:
    """How much one unit of the price buys, in ounces wherever that's possible."""
    size, produce = product.amount, product.aisle == "produce"
    if not size:
        return None
    return _weigh(size, tokenize(product.name) if produce or not product.aisle else [], produce)


@dataclass(frozen=True)
class _Entry:
    product: Product
    # The words of its name, and how much each says about what it is.
    tokens: dict[str, int]
    # What the label calls those, where that's different.
    also: frozenset[str]
    # Adjacent words run together, so "blueberry" finds "Blue Berry".
    joined: frozenset[str]
    brand: frozenset[str]
    text: str
    # The same without words like "organic" that don't make it another product.
    same: str
    # The nouns that say what it is, most telling first.
    head: str
    heads: frozenset[str]
    # Words that make it a different food, such as root in root beer, or a different flavor or
    # color.
    kind: frozenset[str]
    flavor: frozenset[str]
    colors: frozenset[str]
    size: Amount | None
    aisle: str
    house: bool


def _says(word: str) -> int:
    """How much a word says about what something is. Whole numbers, so that sums are exact."""
    if word.isdigit():
        return 1
    return 4 if word in PLAIN else 10


def _subject(phrase: str) -> str:
    """What a phrase is about: "ketchup", in "no sugar added ketchup with extra tomatoes"."""
    return _WITHOUT.sub(" ", _QUALIFIER.split(phrase, maxsplit=1)[0])


def _index(product: Product) -> _Entry:
    raw = fold(product.name)
    name = without_sizes(_PARENTHESES.sub(" ", raw))
    words = split(name) or split(raw)
    tokens = rename(words) or words
    # As in "Soymilk (Black Sesame)".
    tokens += [word for word in tokenize(" ".join(_PARENTHESES.findall(raw))) if word in FLAVORS]
    brand = frozenset(tokenize(product.brand))
    tokens += sorted(PREMIUM & brand - set(tokens))  # As in "Organic Valley".
    aisle = product.aisle
    if "frozen" in tokens and len(tokens) > 1:
        # Some labels say so, and others leave it to the aisle.
        tokens = [word for word in tokens if word != "frozen"]
        aisle = "frozen"

    heads, subject = [], []
    for segment in _SEGMENTS.split(name):
        said = rename(split(_subject(segment)))
        subject += said
        # In "Sunflower Seeds Roasted Salted" the noun is "seed".
        nouns = [
            word for word in said if word not in ADJECTIVES and len(word) > 1 and word.isalpha()
        ]
        if len(nouns) > 2 and nouns[-1] in _OF_A_KIND:
            nouns = nouns[:-2]  # "Liquid Dish Soap Citrus Scent" is soap.
        first = len(nouns) - 1
        while first > 0 and nouns[first] in PARTS:
            first -= 1
        heads += nouns[max(first, 0) :]
    if any(word not in FLAVORS and word not in PARTS for word in heads):
        # In "Oat Milk, Chocolate" the chocolate is only a flavor.
        heads = [word for word in heads if word not in FLAVORS]
    heads = heads or subject

    known = set(tokens)
    kind = {word for token in known for word in DIFFERENT.get(token, ()) if word in known}
    kind |= ANYTHING & known
    if ANIMAL & known:
        kind |= IMITATION & known
    return _Entry(
        product=product,
        # In "Tuna in Water" the water says little.
        tokens={word: _says(word) if word in subject else min(_says(word), 4) for word in known},
        also=frozenset(words) - known,
        joined=frozenset(a + b for a, b in pairwise(tokens)),
        brand=brand,
        text=" ".join(sorted(known)),
        same=" ".join(sorted(known - EITHER)),
        head=heads[0] if heads else "",
        heads=frozenset(heads),
        kind=frozenset(kind),
        flavor=FLAVORS & known - set(heads),
        colors=COLORS & known,
        size=comparable(product),
        aisle=aisle,
        house=product.house,
    )


def food(product: Product) -> str:
    """The word that says what a product is: "yogurt" for "Greek Yogurt, Plain"."""
    return _index(product).head


def _other_color(one: frozenset[str], other: frozenset[str]) -> bool:
    """Whether these name different colors. If either names none, nobody knows."""
    return bool(one and other) and one.isdisjoint(other)


def _word_score(query: str, word: str, typos: bool = True) -> float:
    if query == word:
        return 1.0
    if len(query) >= 2 and word.startswith(query):
        return 0.6 + 0.35 * len(query) / len(word)
    if typos and len(query) >= 4 and len(word) >= 4:
        ratio = fuzz.ratio(query, word, score_cutoff=_MIN_TYPO_RATIO)
        return 0.8 * ratio / 100
    return 0.0


class _Query:
    """What someone searched for."""

    def __init__(self, text: str) -> None:
        self.size, name = asked_size(text)
        self.words = tokenize(name) or tokenize(text)
        self.possible = 0.0
        for word in self.words:  # sum() rounds in its own way, and the web app has to agree.
            self.possible += counts(word)
        self.pairs = list(pairwise(self.words))
        # The nouns that matter, as in "tuna in water" and "frozen peas".
        main = [
            TYPED.get(word, word)
            for word in tokenize(_subject(name))
            if counts(word) == 1 and word not in AISLES_OF
        ]
        last = len(main) - 1
        while last > 0 and (main[last] in PARTS or main[last] in ADJECTIVES):
            last -= 1
        food = main[last] if main else ""
        self.usual = USUAL.get(food, frozenset()) if last == 0 else frozenset()
        asked = frozenset(self.words)
        imitation = IMITATION if food in ANIMAL else frozenset()
        self.different = (DIFFERENT.get(food, frozenset()) | ANYTHING | imitation) - asked
        self.unasked = PREMIUM - asked
        # Gluten-free bread has to be that, and a red onion can't be a yellow one.
        self.premium = PREMIUM & asked
        self.colors = COLORS & asked
        self.either = EITHER & asked
        # How much better it is to find it in some aisles than in others.
        self.aisles = {aisle: _HOME_BONUS for aisle in HOME.get(food, ())} or _FRESH_BONUS


def _score(query: _Query, similar: dict[str, dict[str, float]], entry: _Entry) -> float:
    """Score one product. ``similar`` maps each query word to the words that match it."""
    # "blue berry" should find "Blueberry".
    compounds = {word for a, b in query.pairs if a + b in entry.tokens for word in (a, b)}

    earned = position = 0.0
    matched: set[str] = set()
    for word in query.words:
        weight = counts(word)
        if word in compounds or word in entry.joined:
            earned += weight
            continue
        scores = similar[word]
        score, best = max((scores.get(token, 0.0), token) for token in entry.tokens)
        if score < 1 and entry.aisle in AISLES_OF.get(word, ()):
            earned += weight  # Frozen peas don't always say that they're frozen.
            continue
        if not score:
            others = entry.brand | entry.also
            earned += weight * max((scores.get(token, 0.0) for token in others), default=0.0)
            continue
        earned += weight * score
        matched.add(best)
        if weight == 1.0:
            if best == entry.head:
                position = max(position, 0.3 * score)
            elif best in entry.heads:
                position = max(position, 0.2 * score)

    coverage = earned / query.possible
    if coverage < _MIN_COVERAGE:
        return 0.0
    unmatched = entry.tokens.keys() - matched
    plain = sum(word in PLAIN or word in query.usual or word.isdigit() for word in unmatched)
    flavors = len(entry.flavor & unmatched - query.usual)
    other = len(unmatched) - plain - flavors
    clutter = 0.005 * plain + 0.03 * other + 0.1 * flavors
    phrase = 0.0
    for a, b in query.pairs:
        # "Butter, Unsalted" is unsalted butter, but milk chocolate isn't chocolate milk.
        turned = b + a in entry.joined and (a in PLAIN or b in PLAIN)
        if turned or a + b in entry.joined:
            phrase = _PHRASE_BONUS
    everyday = 0.0
    premium = query.unasked & entry.tokens.keys()
    usual = query.usual & entry.tokens.keys() if query.usual else not (other or premium)
    if (
        query.different & entry.tokens.keys()
        or query.premium - entry.tokens.keys()
        or _other_color(query.colors, entry.colors)
    ):
        everyday = -_DIFFERENT_PENALTY
    elif position and usual and not flavors:
        everyday = _USUAL_BONUS
    if position:
        everyday += query.aisles.get(entry.aisle, 0.0)
    if premium:
        everyday -= _PREMIUM_PENALTY
    house = _HOUSE_BRAND_BONUS if entry.house else 0.0
    return coverage + position + phrase + everyday + house - min(clutter, 0.2)


def _size_likeness(a: Amount | None, b: Amount | None) -> float:
    """Compare package sizes: 1 for the same size, 0.5 for half or double, and so on."""
    if a is None or b is None or a[1] != b[1]:
        return 0.5  # Can't tell, so neither reward nor rule it out.
    return min(a[0], b[0]) / max(a[0], b[0])


def _likeness(one: _Entry, other: _Entry) -> float:
    """Say how likely two products are to be the same thing, from about 0 to 1.1."""
    both = one.tokens.keys() & other.tokens.keys()
    shared = sum(one.tokens[word] + other.tokens[word] for word in both)
    total = sum(one.tokens.values()) + sum(other.tokens.values())
    likeness = 0.25 * fuzz.ratio(one.text, other.text) / 100
    likeness += 0.55 * (shared / total)
    likeness += 0.2 * _size_likeness(one.size, other.size)
    if one.house and other.house:
        likeness += 0.05
    elif one.brand and one.brand == other.brand:
        likeness += 0.1
    if ("organic" in one.tokens) != ("organic" in other.tokens):
        likeness -= 0.15
    if one.kind != other.kind or _other_color(one.colors, other.colors):
        likeness -= 0.3
    if one.flavor != other.flavor:
        likeness -= 0.1
    if not one.heads & other.heads:
        likeness -= 0.2
    if one.aisle and other.aisle and one.aisle != other.aisle:
        likeness -= 0.05 if (one.aisle, other.aisle) in NEAR else 0.6
    return likeness


STORE_BRAND = "store brand"
ORGANIC = "organic"


def _allowed(entry: _Entry, prefer: str) -> bool:
    """Whether a product fits what's preferred: nothing, organic, the store's own, or a brand."""
    if not prefer:
        return True
    if prefer == STORE_BRAND:
        return entry.house
    if prefer == ORGANIC:
        return "organic" in entry.tokens
    wanted = set(tokenize(prefer))
    return bool(wanted) and wanted <= entry.brand | entry.tokens.keys()


_Ranked = list[tuple[float, _Entry]]


class SearchIndex:
    def __init__(self, products: list[Product]) -> None:
        self.products = products
        self._entries = [entry for entry in map(_index, products) if entry.tokens]
        self._containing: dict[str, list[int]] = defaultdict(list)
        for number, entry in enumerate(self._entries):
            for word in entry.tokens.keys() | entry.also | entry.joined | entry.brand:
                self._containing[word].append(number)
        self._vocabulary = {
            word
            for entry in self._entries
            for word in entry.tokens.keys() | entry.also | entry.brand
        }

    def search(
        self, query: str, like: Product | None = None, limit: int = 50, prefer: str = ""
    ) -> list[Product]:
        """Return the best matches for ``query``, best first.

        ``like`` is a product already chosen at another store. Products that resemble it move up,
        so its counterpart is usually the first result.
        """
        return [entry.product for _, entry in self._rank(query, prefer, like)[:limit]]

    def alike(self, product: Product, least: float = 0.0) -> list[Product]:
        """The same kind of thing, most like this one first. ``least`` is how alike, at least."""
        reference = _index(product)
        numbers = {number for head in reference.heads for number in self._containing.get(head, ())}
        entries = [self._entries[number] for number in sorted(numbers)]
        scored = [(_likeness(reference, entry), entry) for entry in entries]
        scored.sort(key=lambda pair: -pair[0])
        return [entry.product for likeness, entry in scored if likeness >= least]

    def _rank(
        self,
        query: str,
        prefer: str = "",
        like: Product | None = None,
        others: Iterable[SearchIndex] = (),
    ) -> _Ranked:
        asked = _Query(query)
        if not asked.words:
            return []
        reference = _index(like) if like else None

        similar = {}
        for word in asked.words:
            meant = {word, TYPED.get(word, word)}
            # A word that's on the shelves is spelled right: flour isn't a slip for four, nor are
            # chickpeas one for chicken if another store has them.
            typos = all(index._vocabulary.isdisjoint(meant) for index in (self, *others))
            exact = not self._vocabulary.isdisjoint(meant)
            scores = {
                known: max(_word_score(each, known, typos) for each in meant)
                * (_LONGER if exact and known not in meant else 1.0)
                for known in self._vocabulary
            }
            similar[word] = {known: score for known, score in scores.items() if score}
        # Only products containing some matching word can score, which skips most of the catalog.
        found = {*asked.words, *(a + b for a, b in asked.pairs)}
        found.update(known for scores in similar.values() for known in scores)
        candidates = {number for word in found for number in self._containing.get(word, ())}

        ranked = []
        for number in sorted(candidates):
            entry = self._entries[number]
            if not _allowed(entry, prefer):
                continue
            score = _score(asked, similar, entry)
            if not score:
                continue
            if not entry.product.in_stock:
                score -= _OUT_OF_STOCK_PENALTY
            if asked.size:
                score += _SIZE_BONUS * _size_likeness(asked.size, entry.size)
            if reference:
                score += 1.2 * _likeness(reference, entry)
            ranked.append((score, entry))
        ranked.sort(
            key=lambda pair: (
                -pair[0],
                not pair[1].product.in_stock,
                pair[1].product.name,
                pair[1].product.cents,
                pair[1].product.sku,
            )
        )
        return ranked


def _favor_low_prices(ranked: _Ranked) -> _Ranked:
    """Move products up if they cost less than others like them, and down if they cost more."""

    def price(entry: _Entry) -> float:
        # The square root is between the whole price and the price of an ounce. By the ounce the
        # biggest packages would always win.
        return entry.product.cents / sqrt(entry.size[0]) if entry.size else 0.0

    prices: dict[str, list[float]] = defaultdict(list)
    for score, entry in ranked:
        if entry.size and score >= ranked[0][0] - _ABOUT_AS_WELL:
            prices[entry.size[1]].append(price(entry))
    usual = {unit: sorted(each)[len(each) // 2] for unit, each in prices.items()}
    result = []
    for score, entry in ranked:
        if entry.size and (middle := usual.get(entry.size[1])):
            score += _PRICE_BONUS * (middle - price(entry)) / (middle + price(entry))
        result.append((score, entry))
    return sorted(result, key=lambda pair: -pair[0])


def _avoid_tiny_sizes(left: dict[str, _Ranked]) -> dict[str, _Ranked]:
    """Move products down if it takes a whole lot of them to get the usual amount."""
    best = max((ranked[0][0] for ranked in left.values() if ranked), default=0.0)
    # By unit and aisle, because a box of tea bags isn't tiny beside a bottle of iced tea.
    sizes: dict[tuple[str, str], list[float]] = defaultdict(list)
    for ranked in left.values():
        for score, entry in ranked[:_TYPICAL]:
            if entry.size and score >= best - _ABOUT_AS_WELL:
                sizes[entry.size[1], entry.aisle].append(entry.size[0])
    usual = {kind: sorted(each)[len(each) // 2] for kind, each in sizes.items()}

    def tiny(entry: _Entry) -> int:
        if not entry.size or entry.product.amount == (1, "ct"):
            return 0  # Lemons are fine one by one.
        packs = usual.get((entry.size[1], entry.aisle), 0.0) / entry.size[0]
        return (packs > _MANY) + (packs > 2 * _MANY)

    return {
        store: sorted(
            [(score - _TINY_PENALTY * tiny(entry), entry) for score, entry in ranked],
            key=lambda pair: -pair[0],
        )
        for store, ranked in left.items()
    }


def _without_tiny_sizes(row: dict[str, _Entry]) -> dict[str, _Entry]:
    """Leave out stores where it takes too many packages to get what the others sell."""
    usual = usual_amount([entry.size for entry in row.values()])

    def fits(entry: _Entry) -> bool:
        if not usual or not entry.size or entry.size[1] != usual[1]:
            return True
        return (
            entry.product.amount == (1, "ct") or packs_for(usual[0], entry.size[0]) <= _MOST_PACKS
        )

    return {store: entry for store, entry in row.items() if fits(entry)}


def _best_buy(ranked: _Ranked, place: int, wanted: Amount, query: _Query) -> int:
    """The place of the same product in the size that costs least for an amount.

    Nobody minds getting the organic one if it costs less.
    """
    chosen = ranked[place][1]
    if not chosen.size or chosen.size[1] != wanted[1]:
        return place
    asked = query.either & chosen.tokens.keys()

    def cost(entry: _Entry) -> float:
        packs = packs_for(wanted[0], entry.size[0])
        # Too little of something isn't a bargain, and carrying many packages is a bother.
        short = max(1.0, wanted[0] / (packs * entry.size[0]))
        return entry.product.cents * packs * short * (1 + _EACH_PACK * (packs - 1))

    options = [  # More for the same price is better.
        (cost(entry), -entry.size[0], number != place, number)
        for number, (_, entry) in enumerate(ranked)
        if (entry.same, entry.aisle) == (chosen.same, chosen.aisle)
        and asked <= entry.tokens.keys()
        and entry.size
        and entry.size[1] == wanted[1]
        and entry.product.in_stock >= chosen.product.in_stock
    ]
    return min(options)[-1]


_DEPTH = 40  # Products considered at each store when lining them up.
_ANCHORS = 10
# The likeness at which two products count as the same thing, and as the same kind of thing.
_SAME_THING = 0.58
_SAME_KIND = 0.36
_SURE = 1.12  # What a product scores when it is the thing searched for, not just related to it.


def line_up(
    indexes: dict[str, SearchIndex],
    query: str,
    prefer: str = "",
    rows: int = 30,
    sure: bool = False,
) -> list[dict[str, Product]]:
    """Search every store, putting the same thing at each store in the same row.

    The likeliest rows come first: good matches for the search that many stores sell. With
    ``sure``, leave out products that only mention what was searched for.
    """
    everywhere = indexes.values()
    left = {
        store: index._rank(query, prefer, others=everywhere)[:_DEPTH]
        for store, index in indexes.items()
    }
    if sure:
        best = max((ranked[0][0] for ranked in left.values() if ranked), default=0.0)
        enough = min(_SURE, best - 0.2)
        left = {store: [each for each in r if each[0] >= enough] for store, r in left.items()}
    asked = _Query(query)
    wanted = asked.size
    if not wanted:
        left = _avoid_tiny_sizes(left)
    left = {store: _favor_low_prices(ranked) for store, ranked in left.items()}
    alike: dict[tuple[int, int], float] = {}

    def likeness(one: _Entry, other: _Entry) -> float:
        key = (id(one), id(other))
        if key not in alike:
            alike[key] = alike[key[1], key[0]] = _likeness(one, other)
        return alike[key]

    def most_alike(anchor: _Entry, store: str, least: float) -> tuple[float, int] | None:
        """How good the best counterpart is at a store, and its place."""
        found = [
            (relevance + same, -place)
            for place, (relevance, entry) in enumerate(left[store])
            if (same := likeness(anchor, entry)) >= least
        ]
        best, place = max(found, default=(0.0, 0))
        return (best, -place) if found else None

    def row_from(store: str, place: int) -> tuple[float, _Entry, dict[str, int]]:
        """Build the best row around one product. Returns its score and each store's place."""
        score, anchor = left[store][place]
        row = {store: place}
        total = 2 * score
        for other in left:
            if other != store and (found := most_alike(anchor, other, _SAME_THING)):
                total += 0.2 * found[0]
                row[other] = found[1]
        return total, anchor, row

    result = []
    while len(result) < rows and any(left.values()):
        options = [
            row_from(store, place)
            for store, ranked in left.items()
            for place in range(min(_ANCHORS, len(ranked)))
        ]
        # The first of equally good rows, in store order.
        _, anchor, row = max(options, key=lambda option: option[0])
        if sure:
            # Something similar is better than nothing.
            for store in left.keys() - row.keys():
                if found := most_alike(anchor, store, _SAME_KIND):
                    row[store] = found[1]
            sizes = [left[store][row[store]][1].size for store in left if store in row]
            if amount := wanted or usual_amount(sizes):
                row = {
                    store: _best_buy(left[store], place, amount, asked)
                    for store, place in row.items()
                }
        entries = {store: left[store].pop(row[store])[1] for store in left if store in row}
        if sure and not wanted:
            entries = _without_tiny_sizes(entries)
        result.append({store: entry.product for store, entry in entries.items()})
    return result
