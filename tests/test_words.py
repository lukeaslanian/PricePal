import re

import pytest

from pricepal import words
from pricepal.models import AISLES
from pricepal.words import tokenize


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Cookies, berries & tomatoes", "cooky berry tomato"),
        ("Garbanzo Beans", "chickpea"),
        ("Crème Brûlée", "creme brulee"),
        ("Trader Joe's", "trader joe"),
        ("2% Milk", "reducedfat milk"),
        ("0% Greek Yogurt", "nonfat greek yogurt"),
        ("The Original Classic Cola", "cola"),
        ("Non-Dairy Oat Beverage", "oatmilk"),
        ("Oat Non-Dairy Beverage", "oatmilk"),
        ("Extra Long Grain Rice", "longgrain rice"),
        ("Cheddar", "cheddar cheese"),
        ("Half & Half", "halfhalf"),
        ("Peanut Butter Cups", "peanutbuttercup"),
        ("!!", ""),
    ],
)
def test_things_have_one_name(text, expected):
    assert " ".join(tokenize(text)) == expected


def test_what_words_mean_makes_sense():
    for aisles in (*words.HOME.values(), *words.AISLES_OF.values(), *words.NEAR):
        assert set(aisles) <= set(AISLES)
    # A word in a list has to be what labels are turned into, or it would never match.
    lists = [words.PLAIN, words.ADJECTIVES, words.PARTS, words.PREMIUM, words.FLAVORS]
    lists += [words.IMITATION, words.ANIMAL, words.ANYTHING, words.COUNTS, words.WEIGHS]
    lists += [words.COLORS, words.EITHER, words.HOME, words.USUAL, words.DIFFERENT]
    lists += words.USUAL.values()
    known = {word for each in lists for word in each} - {"anything"}
    assert not [word for word in sorted(known) if not re.fullmatch("[a-z0-9]+", word)]
    changed = {word: tokenize(word) for word in known if word not in tokenize(word)}
    assert changed == {}
