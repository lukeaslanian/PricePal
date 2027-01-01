"""The words on labels and shopping lists, and what they mean."""

from __future__ import annotations

import re
import unicodedata
from configparser import ConfigParser
from pathlib import Path

_WORD = re.compile(r"[a-z0-9]+|%", re.ASCII)
_Words = frozenset[str]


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


def fold(text: str) -> str:
    """Put text in lower case, and drop its accents and apostrophes."""
    decomposed = unicodedata.normalize("NFKD", text).lower()
    return "".join(c for c in decomposed if not unicodedata.combining(c) and c not in "'’")


def _stems(text: str) -> list[str]:
    return [_stem(word) for word in _WORD.findall(text)]


_FILE = ConfigParser(interpolation=None)
_FILE.read(Path(__file__).with_name("words.ini"), encoding="utf-8")


def _section(name: str) -> dict[str, _Words]:
    return {_stem(word): frozenset(_stems(words)) for word, words in _FILE[name].items()}


def _aisles(name: str) -> dict[str, _Words]:
    return {word: frozenset(aisles.split()) for word, aisles in _FILE[name].items()}


_KINDS = _section("words")
_FILLER = _KINDS["filler"]
PLAIN = _KINDS["plain"]
ADJECTIVES = _KINDS["adjective"] | PLAIN
PARTS = _KINDS["part"]
PREMIUM = _KINDS["premium"]
FLAVORS = _KINDS["flavor"]
IMITATION = _KINDS["imitation"]
ANIMAL = _KINDS["animal"]
COLORS = _KINDS["color"]
EITHER = _KINDS["either"]
COUNTS = {word: float(count) for word, count in _FILE["counts"].items()}
TYPED = {word: _stem(meaning) for word, meaning in _FILE["typed"].items()}
USUAL = _section("usual")
DIFFERENT = _section("different")
ANYTHING = DIFFERENT["anything"]
WEIGHS = {word: int(ounces) for word, ounces in _FILE["weighs"].items()}
HOME = _aisles("home")
NEAR = {
    (one, other)
    for aisle, others in _aisles("near").items()
    for near in others
    for one, other in ((aisle, near), (near, aisle))
}
AISLES_OF = _aisles("aisle")

# By first word, each name of something and the one to call it by, longest first.
_NAMES: dict[str, list[tuple[list[str], list[str]]]] = {}
for _name, _others in _FILE["same"].items():
    _said = [] if _name == "nothing" else _stems(_name)
    for _other in map(_stems, _others.split(",")):
        _NAMES.setdefault(_other[0], []).append((_other, _said))
for _others in _NAMES.values():
    _others.sort(key=lambda names: -len(names[0]))


def counts(word: str) -> float:
    """How much a word counts in a search. Low ones narrow it without ruling products out."""
    return COUNTS.get("number" if word.isdigit() else word, 1.0)


def split(text: str) -> list[str]:
    """The words in some text that's already folded, as it says them."""
    return [word for word in _stems(text) if word not in _FILLER]


def rename(words: list[str]) -> list[str]:
    """Call everything by one name: garbanzo beans become chickpeas."""
    result: list[str] = []
    place = 0
    while place < len(words):
        for names, name in _NAMES.get(words[place], ()):
            if words[place : place + len(names)] == names:
                result += name
                place += len(names)
                break
        else:
            result.append(words[place])
            place += 1
    return result


def tokenize(text: str) -> list[str]:
    """The words in some text, with each thing called by one name."""
    return rename(split(fold(text)))
