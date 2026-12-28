"""Product search that ranks what a thing *is* above what merely mentions it.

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

from pricepal.models import Product

_STOPWORDS = {"a", "and", "for", "in", "of", "the", "with"}
# Words that narrow a search but shouldn't rule out a product that lacks them.
_OPTIONAL = {"organic": 0.4, "fresh": 0.2, "large": 0.2, "small": 0.2, "natural": 0.2}
# Words that describe the ordinary version of a food. Other words usually mean a different
# product, so "butter" ranks "Salted Butter" above "Fig Butter".
_PLAIN = {
    "baby",
    "boneless",
    "brown",
    "cage",
    "creamy",
    "crunchy",
    "cultured",
    "cut",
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
    "unsalted",
    "virgin",
    "white",
    "whole",
}

_PARENTHESES = re.compile(r"\([^)]*\)")
_SIZE = re.compile(
    r"\b\d+(?:\.\d+)?\s*-?(?:fl\.? ?oz|fz|oz|ounces?|pounds?|lbs?|gallons?|gl|gal"
    r"|quarts?|qt|pints?|pt|ml|liters?|lt|l|grams?|gr|g|count|ct|packs?|pk|each|ea)\b"
)
_SEGMENTS = re.compile(r",|:|\s[-–]\s|/")
_QUALIFIER = re.compile(r"\b(?:with|in|for|from)\b|(?<=\w )no\b")

# Trader Joe's sells mostly its own brand, so Whole Foods' own brands are the closest comparison.
# "Produce" and the like are how Whole Foods labels loose fruit, vegetables, meat and fish.
_HOUSE_BRANDS = ("365", "whole foods", "produce", "meat", "seafood")
_HOUSE_BRAND_BONUS = 0.05
_PHRASE_BONUS = 0.1
_SAME_SIZE_BONUS = 0.3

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


@dataclass(frozen=True)
class _Entry:
    product: Product
    tokens: frozenset[str]
    # Adjacent words run together, so "almondmilk" finds "Almond Milk".
    joined: frozenset[str]
    brand: frozenset[str]
    text: str
    head: str
    other_heads: frozenset[str]
    bonus: float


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
        nouns = [word for word in words if word not in _PLAIN] or words
        if nouns:
            heads.append(nouns[-1])
    tokens = tokenize(cleaned) or tokenize(product.name)
    return _Entry(
        product=product,
        tokens=frozenset(tokens),
        joined=frozenset(a + b for a, b in pairwise(tokens)),
        brand=frozenset(tokenize(product.brand)),
        text=" ".join(sorted(set(tokens))),
        head=heads[0] if heads else "",
        other_heads=frozenset(heads[1:]),
        bonus=_HOUSE_BRAND_BONUS if product.brand.lower().startswith(_HOUSE_BRANDS) else 0.0,
    )


def _word_score(query: str, word: str) -> float:
    if query == word:
        return 1.0
    if len(query) >= 2 and word.startswith(query):
        return 0.6 + 0.35 * len(query) / len(word)
    if len(query) >= 4 and len(word) >= 4:
        ratio = fuzz.ratio(query, word, score_cutoff=_MIN_TYPO_RATIO)
        return 0.8 * ratio / 100
    return 0.0


def _score(query: list[str], similar: dict[str, dict[str, float]], entry: _Entry) -> float:
    """Score one product. ``similar`` maps each query word to the words that match it."""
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
            elif best in entry.other_heads:
                position = max(position, 0.2 * score)

    coverage = earned / possible
    if coverage < _MIN_COVERAGE:
        return 0.0
    unmatched = entry.tokens - matched
    plain = sum(word in _PLAIN or word.isdigit() for word in unmatched)
    clutter = 0.005 * plain + 0.03 * (len(unmatched) - plain)
    phrase = _PHRASE_BONUS if any(a + b in entry.joined for a, b in pairwise(query)) else 0.0
    return coverage + position + phrase + entry.bonus - min(clutter, 0.2)


def _size_likeness(one: Product, other: Product) -> float:
    """Compare package sizes: 1 for the same size, 0.5 for half or double, and so on."""
    a, b = one.amount, other.amount
    if a is None or b is None or a[1] != b[1]:
        return 0.5  # Can't tell, so neither reward nor rule it out.
    return min(a[0], b[0]) / max(a[0], b[0])


class SearchIndex:
    def __init__(self, products: list[Product]) -> None:
        self._entries = [entry for entry in map(_index, products) if entry.tokens]
        self._containing: dict[str, list[int]] = defaultdict(list)
        for number, entry in enumerate(self._entries):
            for word in entry.tokens | entry.joined | entry.brand:
                self._containing[word].append(number)
        self._vocabulary = {
            word for entry in self._entries for word in (*entry.tokens, *entry.brand)
        }

    def search(self, query: str, like: Product | None = None, limit: int = 50) -> list[Product]:
        """Return the best matches for ``query``, best first.

        ``like`` is the product already chosen at the other store. Products that resemble it in
        name and package size move up, so its counterpart is usually the first result.
        """
        words = tokenize(query)
        if not words:
            return []
        reference = _index(like) if like else None

        similar = {
            word: {
                known: score for known in self._vocabulary if (score := _word_score(word, known))
            }
            for word in words
        }
        # Only products containing some matching word can score, which skips most of the catalog.
        found = {*words, *(a + b for a, b in pairwise(words))}
        found.update(known for scores in similar.values() for known in scores)
        candidates = {number for word in found for number in self._containing.get(word, ())}

        ranked = []
        for number in sorted(candidates):
            entry = self._entries[number]
            score = _score(words, similar, entry)
            if not score:
                continue
            if like and reference:
                score += _SAME_SIZE_BONUS * _size_likeness(like, entry.product)
                score += 0.8 * fuzz.token_sort_ratio(reference.text, entry.text) / 100
                if ("organic" in reference.tokens) != ("organic" in entry.tokens):
                    score -= 0.15
            ranked.append((score, entry.product))
        ranked.sort(key=lambda pair: (-pair[0], not pair[1].in_stock, pair[1].name, pair[1].cents))
        return [product for _, product in ranked[:limit]]
