"""Product search, and lining up the same thing across stores.

Search ranks what a thing *is* above what merely mentions it.

Searching "carrots" should list bags of carrots before carrot cake. Product names put the noun
that says what the product is at the end of a phrase ("Organic Rainbow Carrots", "Butter,
Unsalted"), so matches on that word score higher than matches elsewhere in the name.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from itertools import pairwise

from rapidfuzz import fuzz

from pricepal.models import ONE_WEIGHS, Product, parse_size

_STOPWORDS = {"a", "and", "for", "in", "of", "the", "with"}
# Words that narrow a search but shouldn't rule out a product that lacks them.
_OPTIONAL = {"organic": 0.4, "fresh": 0.2, "large": 0.2, "small": 0.2, "natural": 0.2}
# Words that describe the ordinary version of a food. Other words usually mean a different
# product, so "butter" ranks "Salted Butter" above "Fig Butter".
_PLAIN = {
    "aa",
    "baby",
    "boneless",
    "brown",
    "cage",
    "creamy",
    "crunchy",
    "cultured",
    "cut",
    "enriched",
    "extra",
    "fat",
    "fine",
    "free",
    "fresh",
    "grade",
    "ground",
    "large",
    "lowfat",
    "medium",
    "natural",
    "nonfat",
    "organic",
    "pasture",
    "peeled",
    "raised",
    "raw",
    "reduced",
    "salted",
    "shredded",
    "skinless",
    "sliced",
    "small",
    "unbleached",
    "unsalted",
    "virgin",
    "white",
    "whole",
}

# The everyday kinds of a food, for searches that name only the food. "Flour" means all-purpose
# flour unless it says otherwise, so those come before almond or tapioca flour.
_USUAL = {
    "bean": {"black", "kidney", "pinto"},
    "bread": {"sandwich", "wheat", "white"},
    "butter": {"salted", "unsalted"},
    "cheddar": {"mild", "sharp"},
    "cheese": {"cheddar", "mozzarella"},
    "chicken": {"breast", "thigh"},
    "chip": {"potato", "tortilla"},
    "coffee": {"ground", "bean"},
    "cream": {"heavy", "sour", "whipping"},
    "egg": {"grade", "large"},
    "flour": {"all", "purpose"},
    "juice": {"apple", "orange"},
    "lettuce": {"iceberg", "romaine"},
    "milk": {"2", "reduced", "whole"},
    "mushroom": {"white", "button", "cremini"},
    "mustard": {"dijon", "yellow"},
    "oat": {"fashioned", "old", "rolled"},
    "oil": {"canola", "olive", "vegetable"},
    "onion": {"red", "yellow"},
    "pasta": {"penne", "spaghetti"},
    "pepper": {"bell", "black"},
    "potato": {"gold", "russet"},
    "rice": {"basmati", "jasmine", "white"},
    "salmon": {"atlantic", "coho", "fillet", "sockeye"},
    "salt": {"kosher", "sea", "table"},
    "sugar": {"cane", "granulated"},
    "syrup": {"maple"},
    "tea": {"black", "green"},
    "vinegar": {"cider", "distilled", "white"},
    "yogurt": {"greek", "plain"},
}
# And words that make it a different food altogether.
_DIFFERENT = {
    "apple": {"cider", "sauce"},
    "banana": {"bread", "chip", "tokyo"},
    "butter": {"almond", "apple", "body", "cashew", "coconut", "cookie", "fig", "granola"}
    | {"maple", "nut", "peanut", "pumpkin", "sunflower"},
    "cola": {"baking"},
    "cream": {"cheese", "cookie", "ice", "shaving"},
    "egg": {"boiled", "cooked", "noodle", "roll", "tart"},
    "flour": {"acorn", "almond", "buckwheat", "cassava", "chickpea", "coconut", "malt", "oat"}
    | {"rice", "soybean", "tapioca", "tortilla"},
    "milk": {"almond", "cashew", "chocolate", "coconut", "condensed", "evaporated", "oat"}
    | {"rice", "soy", "tea"},
    "oil": {"essential", "tuna"},
    "onion": {"pickled", "powder", "ring"},
    "pasta": {"sauce"},
    "potato": {"chip", "sweet"},
    "rice": {"cake", "cauliflower", "cracker", "noodle", "vinegar"},
    "salmon": {"burger", "candied", "smoked"},
    "soda": {"baking"},
    "tomato": {"paste", "sauce", "soup"},
    "yogurt": {"covered", "drink", "pretzel"},
}
# Words people type for something that's spelled, or called, something else on the label.
_MEANS = {
    "aubergine": "eggplant",
    "catsup": "ketchup",
    "coke": "cola",
    "flower": "flour",
    "garbanzo": "chickpea",
    "soda": "cola",
    "yoghurt": "yogurt",
}
# Parts and shapes. In "Chicken Breast" the food is the word before.
_PARTS = {
    "bag",
    "breast",
    "bunch",
    "chop",
    "clove",
    "crown",
    "drumstick",
    "fillet",
    "floret",
    "half",
    "heart",
    "leaf",
    "leave",
    "loin",
    "quarter",
    "slice",
    "spear",
    "steak",
    "stick",
    "tender",
    "tenderloin",
    "thigh",
    "wing",
}

_PARENTHESES = re.compile(r"\([^)]*\)")
_SIZE = re.compile(
    r"\b\d+(?:\.\d+)?\s*-?(?:fl\.? ?oz|fz|oz|ounces?|pounds?|lbs?|gallons?|gl|gal"
    r"|quarts?|qt|pints?|pt|ml|liters?|lt|l|grams?|gr|g|count|ct|packs?|pk|each|ea)\b"
)
_SEGMENTS = re.compile(r",|:|\s[-–]\s|/")
_QUALIFIER = re.compile(r"\b(?:with|in|for|from)\b|(?<=\w )no\b")

_HOUSE_BRAND_BONUS = 0.05
_PHRASE_BONUS = 0.1
_USUAL_BONUS = 0.15
_DIFFERENT_PENALTY = 0.15
# Words for a dearer version, which shouldn't stand in for the ordinary one unless asked for.
_PREMIUM = {"a2", "grass", "heirloom", "organic", "pasture", "truffle"}
_PREMIUM_PENALTY = 0.06
_SIZE_BONUS = 0.3

_MIN_COVERAGE = 0.6
_MIN_TYPO_RATIO = 80


def _stem(word: str) -> str:
    """Fold plurals together: carrots/carrot, berries/berry, cookies/cookie, tomatoes/tomato."""
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        word = word[:-1]
    if len(word) > 3:
        if word.endswith("ie"):
            return word[:-2] + "y"
        if word.endswith(("oe", "che", "she", "sse", "xe")):
            return word[:-1]
    return word


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c) and c not in "'’")


def tokenize(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", _fold(text))
    return [_stem(word) for word in words if word not in _STOPWORDS]


_COUNT = re.compile(r"^(\d+) +(?=[a-z])")


def asked_size(query: str) -> tuple[tuple[float, str] | None, str]:
    """Split "2 lb ground beef" or "6 bananas" into how much is wanted, and of what."""
    query = _fold(query.strip())
    if size := parse_size(query):
        return size, _SIZE.sub(" ", query)
    words = tokenize(query)
    if (count := _COUNT.match(query)) and int(count[1]) and words[-1] in ONE_WEIGHS:
        return (float(int(count[1]) * ONE_WEIGHS[words[-1]]), "oz"), query[count.end() :]
    return None, _SIZE.sub(" ", query)


@dataclass(frozen=True)
class _Entry:
    product: Product
    tokens: frozenset[str]
    # Adjacent words run together, so "almondmilk" finds "Almond Milk".
    joined: frozenset[str]
    brand: frozenset[str]
    text: str
    # The nouns that say what it is, most telling first.
    head: str
    heads: frozenset[str]
    # Words that make it a different food: peanut, in peanut butter.
    kind: frozenset[str]
    size: tuple[float, str] | None
    house: bool


def _index(product: Product) -> _Entry:
    name = _fold(product.name)
    if "non-dairy" in name:
        # Trader Joe's labels say "Non-Dairy Oat Beverage", but people look for oat milk.
        name = name.replace("beverage", "milk")
    cleaned = _SIZE.sub(" ", _PARENTHESES.sub(" ", name))
    heads = []
    for segment in _SEGMENTS.split(cleaned):
        words = tokenize(_QUALIFIER.split(segment, maxsplit=1)[0])
        # In "Peanut Butter Creamy Salted" the noun is "butter".
        nouns = [word for word in words if word not in _PLAIN and word.isalpha()] or words
        if nouns:
            if nouns[-1] in _PARTS and len(nouns) > 1:
                heads.append(nouns[-2])
            heads.append(nouns[-1])
    tokens = tokenize(cleaned) or tokenize(product.name)
    kind = {word for token in tokens for word in _DIFFERENT.get(token, set()) if word in tokens}
    return _Entry(
        product=product,
        tokens=frozenset(tokens),
        joined=frozenset(a + b for a, b in pairwise(tokens)),
        brand=frozenset(tokenize(product.brand)),
        text=" ".join(sorted(set(tokens))),
        head=heads[0] if heads else "",
        heads=frozenset(heads),
        kind=frozenset(kind),
        size=product.amount,
        house=product.house,
    )


def _word_score(query: str, word: str, typos: bool = True) -> float:
    if query == word:
        return 1.0
    if len(query) >= 2 and word.startswith(query):
        return 0.6 + 0.35 * len(query) / len(word)
    if typos and len(query) >= 4 and len(word) >= 4:
        ratio = fuzz.ratio(query, word, score_cutoff=_MIN_TYPO_RATIO)
        return 0.8 * ratio / 100
    return 0.0


def _score(
    query: list[str], similar: dict[str, dict[str, float]], food: str, entry: _Entry
) -> float:
    """Score one product.

    ``similar`` maps each query word to the words that match it. ``food`` is the query's only
    important word, if it has just one.
    """
    usual = _USUAL.get(food, set())
    # "almond milk" should find "Almondmilk".
    compounds = {word for a, b in pairwise(query) if a + b in entry.tokens for word in (a, b)}

    earned = possible = position = 0.0
    matched: set[str] = set()
    for word in query:
        weight = _OPTIONAL.get(word, 1.0)
        possible += weight
        if word in compounds or word in entry.joined:
            earned += weight
            continue
        scores = similar[word]
        score, best = max((scores.get(token, 0.0), token) for token in entry.tokens)
        if not score:
            earned += weight * max((scores.get(token, 0.0) for token in entry.brand), default=0.0)
            continue
        earned += weight * score
        matched.add(best)
        if weight == 1.0:
            if best == entry.head:
                position = max(position, 0.3 * score)
            elif best in entry.heads:
                position = max(position, 0.2 * score)

    coverage = earned / possible
    if coverage < _MIN_COVERAGE:
        return 0.0
    unmatched = entry.tokens - matched
    plain = sum(word in _PLAIN or word in usual or word.isdigit() for word in unmatched)
    clutter = 0.005 * plain + 0.03 * (len(unmatched) - plain)
    phrase = 0.0
    for a, b in pairwise(query):
        # "Butter, Unsalted" is unsalted butter, but milk chocolate isn't chocolate milk.
        turned = b + a in entry.joined and (a in _PLAIN or b in _PLAIN)
        if turned or a + b in entry.joined:
            phrase = _PHRASE_BONUS
    everyday = _USUAL_BONUS if position and usual & entry.tokens else 0.0
    if food and _DIFFERENT.get(food, set()) & entry.tokens:
        everyday = -_DIFFERENT_PENALTY
    if any(word in entry.tokens and word not in query for word in _PREMIUM):
        everyday -= _PREMIUM_PENALTY
    house = _HOUSE_BRAND_BONUS if entry.house else 0.0
    return coverage + position + phrase + everyday + house - min(clutter, 0.2)


def _size_likeness(a: tuple[float, str] | None, b: tuple[float, str] | None) -> float:
    """Compare package sizes: 1 for the same size, 0.5 for half or double, and so on."""
    if a is None or b is None or a[1] != b[1]:
        return 0.5  # Can't tell, so neither reward nor rule it out.
    return min(a[0], b[0]) / max(a[0], b[0])


def _weight(word: str) -> int:
    """How much a word says about what something is. Whole numbers, so that sums are exact."""
    if word.isdigit():
        return 1
    return 4 if word in _PLAIN else 10


def _likeness(one: _Entry, other: _Entry) -> float:
    """Say how likely two products are to be the same thing, from about 0 to 1.1."""
    shared = sum(map(_weight, one.tokens & other.tokens))
    total = sum(map(_weight, one.tokens)) + sum(map(_weight, other.tokens))
    likeness = 0.4 * fuzz.ratio(one.text, other.text) / 100
    likeness += 0.4 * (2 * shared / total)
    likeness += 0.2 * _size_likeness(one.size, other.size)
    if one.house and other.house:
        likeness += 0.05
    elif one.brand and one.brand == other.brand:
        likeness += 0.1
    if ("organic" in one.tokens) != ("organic" in other.tokens):
        likeness -= 0.15
    if one.kind != other.kind:
        likeness -= 0.3
    if not one.heads & other.heads:
        likeness -= 0.2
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
    return bool(wanted) and wanted <= entry.brand | entry.tokens


_Ranked = list[tuple[float, _Entry]]


class SearchIndex:
    def __init__(self, products: list[Product]) -> None:
        self.products = products
        self._entries = [entry for entry in map(_index, products) if entry.tokens]
        self._containing: dict[str, list[int]] = defaultdict(list)
        for number, entry in enumerate(self._entries):
            for word in entry.tokens | entry.joined | entry.brand:
                self._containing[word].append(number)
        self._vocabulary = {
            word for entry in self._entries for word in (*entry.tokens, *entry.brand)
        }

    def search(
        self, query: str, like: Product | None = None, limit: int = 50, prefer: str = ""
    ) -> list[Product]:
        """Return the best matches for ``query``, best first.

        ``like`` is a product already chosen at another store. Products that resemble it move up,
        so its counterpart is usually the first result.
        """
        return [entry.product for _, entry in self._rank(query, prefer, like)[:limit]]

    def _rank(self, query: str, prefer: str = "", like: Product | None = None) -> _Ranked:
        wanted_size, name = asked_size(query)
        words = tokenize(name) or tokenize(query)
        if not words:
            return []
        reference = _index(like) if like else None

        similar = {}
        for word in words:
            meant = {word, _MEANS.get(word, word)}
            # A word that's on the shelves is spelled right: flour isn't a slip for four.
            typos = self._vocabulary.isdisjoint(meant)
            scores = {
                known: max(_word_score(each, known, typos) for each in meant)
                for known in self._vocabulary
            }
            similar[word] = {known: score for known, score in scores.items() if score}
        main = [word for word in words if word not in _OPTIONAL]
        food = _MEANS.get(main[0], main[0]) if len(main) == 1 else ""
        # Only products containing some matching word can score, which skips most of the catalog.
        found = {*words, *(a + b for a, b in pairwise(words))}
        found.update(known for scores in similar.values() for known in scores)
        candidates = {number for word in found for number in self._containing.get(word, ())}

        ranked = []
        for number in sorted(candidates):
            entry = self._entries[number]
            if not _allowed(entry, prefer):
                continue
            score = _score(words, similar, food, entry)
            if not score:
                continue
            if wanted_size:
                score += _SIZE_BONUS * _size_likeness(wanted_size, entry.size)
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


_DEPTH = 40  # Products considered at each store when lining them up.
_ANCHORS = 10
_SAME_THING = 0.58  # The likeness at which two products count as the same thing.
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
    left = {store: index._rank(query, prefer)[:_DEPTH] for store, index in indexes.items()}
    if sure:
        best = max((ranked[0][0] for ranked in left.values() if ranked), default=0.0)
        enough = min(_SURE, best - 0.2)
        left = {store: [each for each in r if each[0] >= enough] for store, r in left.items()}
    alike: dict[tuple[int, int], float] = {}

    def likeness(one: _Entry, other: _Entry) -> float:
        key = (id(one), id(other))
        if key not in alike:
            alike[key] = alike[key[1], key[0]] = _likeness(one, other)
        return alike[key]

    def row_from(store: str, place: int) -> tuple[float, dict[str, int]]:
        """Build the best row around one product. Returns its score and each store's place."""
        score, anchor = left[store][place]
        row = {store: place}
        total = 2 * score
        for other, ranked in left.items():
            if other == store:
                continue
            best, chosen = 0.0, None
            for number, (relevance, entry) in enumerate(ranked):
                same = likeness(anchor, entry)
                if same >= _SAME_THING and relevance + same > best:
                    best, chosen = relevance + same, number
            if chosen is not None:
                row[other] = chosen
                total += 0.2 * best
        return total, row

    result = []
    while len(result) < rows and any(left.values()):
        options = [
            row_from(store, place)
            for store, ranked in left.items()
            for place in range(min(_ANCHORS, len(ranked)))
        ]
        # The first of equally good rows, in store order.
        _, row = max(options, key=lambda option: option[0])
        result.append(
            {store: left[store].pop(row[store])[1].product for store in left if store in row}
        )
    return result
