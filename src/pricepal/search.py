"""Product search that ranks what a thing *is* above what merely mentions it.

Searching "carrots" should list bags of carrots before carrot cake. Product names put the noun
that says what the product is at the end of a phrase ("Organic Rainbow Carrots", "Butter,
Unsalted"), so matches on that word score higher than matches elsewhere in the name.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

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
    r"\b\d+(?:\.\d+)?\s*(?:fl\.? oz|oz|ounces?|pounds?|lbs?|gallons?|count|ct|pack|each)\b"
)
_SEGMENTS = re.compile(r",|:|\s[-–]\s|/")
_QUALIFIER = re.compile(r"\b(?:with|in|for|from)\b")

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
    tokens: tuple[str, ...]
    text: str
    head: str
    other_heads: frozenset[str]


def _index(product: Product) -> _Entry:
    cleaned = _SIZE.sub(" ", _PARENTHESES.sub(" ", _fold(product.name)))
    heads = []
    for segment in _SEGMENTS.split(cleaned):
        words = tokenize(_QUALIFIER.split(segment, maxsplit=1)[0])
        if words:
            heads.append(words[-1])
    tokens = tuple(tokenize(cleaned)) or tuple(tokenize(product.name))
    return _Entry(
        product=product,
        tokens=tokens,
        text=" ".join(sorted(set(tokens))),
        head=heads[0] if heads else "",
        other_heads=frozenset(heads[1:]),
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


def _score(query: list[str], entry: _Entry) -> float:
    joined_name = {a + b for a, b in zip(entry.tokens, entry.tokens[1:], strict=False)}
    # "almond milk" should find "Almondmilk", and the reverse.
    compounds = {
        word
        for a, b in zip(query, query[1:], strict=False)
        if a + b in entry.tokens
        for word in (a, b)
    }

    earned = possible = position = 0.0
    matched: set[str] = set()
    for word in query:
        weight = _OPTIONAL.get(word, 1.0)
        possible += weight
        if word in compounds or word in joined_name:
            earned += weight
            continue
        score, best = max((_word_score(word, token), token) for token in entry.tokens)
        if not score:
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
    extra_words = set(entry.tokens) - matched
    clutter = sum(0.005 if word in _PLAIN else 0.03 for word in extra_words)
    return coverage + position - min(clutter, 0.2)


class SearchIndex:
    def __init__(self, products: list[Product]) -> None:
        self._entries = [entry for entry in map(_index, products) if entry.tokens]

    def search(self, query: str, like: Product | None = None, limit: int = 50) -> list[Product]:
        """Return the best matches for ``query``, best first.

        ``like`` is the product already chosen at the other store. Products that resemble it move
        up, so its counterpart is usually the first result.
        """
        words = tokenize(query)
        if not words:
            return []
        reference = _index(like) if like else None

        ranked = []
        for entry in self._entries:
            score = _score(words, entry)
            if not score:
                continue
            if reference:
                score += 0.8 * fuzz.token_sort_ratio(reference.text, entry.text) / 100
                if ("organic" in reference.tokens) != ("organic" in entry.tokens):
                    score -= 0.15
            ranked.append((score, entry.product))
        ranked.sort(key=lambda pair: (-pair[0], not pair[1].in_stock, pair[1].name, pair[1].cents))
        return [product for _, product in ranked[:limit]]
