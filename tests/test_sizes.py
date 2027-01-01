import random

import pytest

from pricepal.sizes import (
    measures,
    packs_for,
    parse_size,
    read_size,
    usual_amount,
    without_sizes,
)


@pytest.mark.parametrize(
    ("text", "size"),
    [
        ("Beans, 15.5 oz", (15.5, "oz")),
        ("Carrots (5 Pound)", (80, "oz")),
        ("Carrots 5lb Bag", (80, "oz")),
        ("Milk, 1 gallon", (128, "fl oz")),
        ("Almondmilk (64 Fl Oz)", (64, "fl oz")),
        ("Broth, 32 FZ", (32, "fl oz")),
        ("Cider, .5 gal.", (64, "fl oz")),
        ("Eggs 18 Count", (18, "ct")),
        ("12 Doz", (144, "ct")),
        ("Paper Towels, 1,150 sq. ft.", (1150, "sq ft")),
        ("Lemons", None),
        ("Nothing, 0 oz", None),
        ("Everything, " + "9" * 400 + " oz", None),
        # Fractions
        ("1 1/2 lb ground beef", (24, "oz")),
        ("1-1/2 lb ground beef", (24, "oz")),
        ("½ lb ham", (8, "oz")),
        ("1/2 gallon milk", (64, "fl oz")),
        ("half a pound of ham", (8, "oz")),
        ("half & half, 1 pint", (16, "fl oz")),
        ("12 x 1/2 lb", (96, "oz")),
        # Words
        ("gallon of milk", (128, "fl oz")),
        ("a dozen eggs", (12, "ct")),
        ("two pounds of apples", (32, "oz")),
        ("12 eggs", (12, "ct")),
        ("18 large brown eggs, 36 oz", (18, "ct")),
        ("2 eggs", None),
        ("12 grain egg bread", None),
        ("pound cake", None),
        ("one bread", None),
        # Packs
        ("Soda, 4PK, 12 fl oz", (48, "fl oz")),
        ("Water, 12 Fl Oz (pack of 12)", (144, "fl oz")),
        ("Rose Wine, 4 X 250 Ml Cans", (pytest.approx(33.814, abs=0.001), "fl oz")),
        ("Juice, 250 ml x 4 cans", (pytest.approx(33.814, abs=0.001), "fl oz")),
        ("Apple Sauce Cups, 6 x 4oz (Pack of 1)", (24, "oz")),
        ("Soda 12-pack, 144 fl oz", None),
        ("Yogurt 4 Pack, 16 oz", None),
        ("Yogurt Multipack, 16 oz", None),
        ("Bars 4 Count, 5 OZ", None),
        ("Green Tea, 20 bags", (20, "ct")),
        # The same thing twice, or two things
        ("Seltzer 1.5 L, 50.7 fl oz", (pytest.approx(50.721), "fl oz")),
        ("Detergent 100oz, 100 fl oz", (100, "fl oz")),
        ("Nuts, 8 oz, 16 oz", None),
        # Numbers that say something else
        ("Powder - 5g Fiber", None),
        ("Chocolate, 100 g", (100 / 28.3495, "oz")),
        ("Trash Bags, 13 Gallon, 80 ct", (80, "ct")),
        ("Vitamin B12 pack", None),
        ("2% milk", None),
    ],
)
def test_reading_a_size(text, size):
    assert parse_size(text) == size


def test_an_unclear_pack_says_how_many():
    assert read_size("Yogurt 4 Pack, 5.3 oz") == ((5.3, "oz"), 4)
    assert read_size("Yogurt, 32 oz") == ((32, "oz"), 1)
    assert read_size("Yogurt") == (None, 1)


@pytest.mark.parametrize(
    ("text", "left"),
    [
        ("2 lb ground beef", "ground beef"),
        ("organic milk, 1/2 gallon (64 fl oz)", "organic milk ( )"),
        ("gallon of milk", "of milk"),
        ("7 up", "7 up"),
        ("bread", "bread"),
    ],
)
def test_taking_sizes_out(text, left):
    assert " ".join(without_sizes(text).replace(",", " ").split()) == left


def test_odd_text_is_never_trouble():
    random.seed(1)
    pieces = ["1", "1/2", "½", "0", "12", "1,000", ".", ",", "-", "x", "×", "(", ")", "fl", "oz"]
    pieces += ["lb", "g", "ct", "pack", "pack of", "dozen", "half", "a", "eggs", "é", "İ", "²", ""]
    for _ in range(3000):
        text = random.choice(("", " ")).join(random.choices(pieces, k=random.randint(0, 8)))
        places = [(each.start, each.end) for each in measures(text.lower())]
        assert all(start < end for start, end in places)
        assert all(one[1] <= two[0] for one, two in zip(places, places[1:], strict=False))
        size = parse_size(text)
        assert size is None or size[0] > 0


def test_how_many_packages_to_buy():
    assert [packs_for(32, size) for size in (8, 16, 20, 24, 64)] == [4, 2, 2, 1, 1]
    # Nobody means 300 rolls when one store counts the sheets.
    assert packs_for(300, 1) == 1


@pytest.mark.parametrize(
    ("sizes", "amount"),
    [
        ([], None),
        ([None, None], None),
        ([(16, "oz"), None], (16, "oz")),
        # Two pounds takes one box at most stores. One pound would be too little of theirs.
        ([(32, "oz"), (16, "oz"), (32, "oz"), (32, "oz")], (32, "oz")),
        ([(12, "ct"), (18, "ct"), (12, "ct"), (64, "oz")], (12, "ct")),
        # The smaller of two that suit equally.
        ([(12, "ct"), (24, "ct")], (24, "ct")),
    ],
)
def test_the_amount_that_suits_every_store(sizes, amount):
    assert usual_amount(sizes) == amount
