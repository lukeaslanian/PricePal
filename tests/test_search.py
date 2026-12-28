import pytest

from pricepal.models import TJ, WF, Product
from pricepal.search import SearchIndex


def names(query, *products, **kwargs):
    index = SearchIndex([Product(TJ, name, 100) for name in products])
    return [product.name for product in index.search(query, **kwargs)]


def test_the_product_itself_beats_things_flavored_with_it():
    assert names("carrots", "Carrot Cake", "Carrot Turmeric Juice", "Organic Rainbow Carrots")[
        0
    ] == ("Organic Rainbow Carrots")
    assert names("butter", "Fig Butter", "Cultured Salted Butter")[0] == "Cultured Salted Butter"


@pytest.mark.parametrize(
    ("query", "name"),
    [
        ("berry", "Berries"),
        ("cookies", "Cookie"),
        ("tomatoes", "Tomato"),
        ("bannana", "Bananas"),
        ("carr", "Carrots"),
        ("almond milk", "Unsweetened Almondmilk"),
        ("almondmilk", "Almond Milk"),
        ("creme", "Crème Fraîche"),
        ("joes", "Trader Joe's Coffee"),
        ("organic leeks", "Leeks"),
        ("oat milk", "Non-Dairy Oat Beverage"),
    ],
)
def test_finds(query, name):
    assert names(query, name, "Paper Towels") == [name]


def test_every_important_word_must_match():
    assert names("peanut butter", "Butter", "Peanuts") == []
    assert names("organic", "Paper Towels") == []


@pytest.mark.parametrize("query", ["", "   ", "!!", "the", "zzzzqqq"])
def test_queries_with_nothing_to_find(query, tj):
    assert SearchIndex(tj.products).search(query) == []


def test_like_brings_the_counterpart_to_the_top():
    shelf = SearchIndex(
        [
            Product(WF, name, 100)
            for name in ("Peanut Butter, Crunchy, 16 oz", "Organic Creamy Peanut Butter, 16 oz")
        ]
    )
    like = Product(TJ, "Organic Creamy Salted Peanut Butter", 100)
    assert shelf.search("peanut butter", like=like)[0].name.startswith("Organic Creamy")


def test_limit(tj):
    assert len(SearchIndex(tj.products).search("cheese", limit=3)) == 3


def test_brands_can_be_searched_and_the_house_brand_comes_first():
    index = SearchIndex(
        [
            Product(WF, "Cola", 100, brand="Zevia"),
            Product(WF, "Creamy Peanut Butter", 100, brand="Jif"),
            Product(WF, "Creamy Peanut Butter", 200, brand="365 by Whole Foods Market"),
        ]
    )
    assert [p.brand for p in index.search("zevia cola")] == ["Zevia"]
    assert index.search("peanut butter")[0].brand.startswith("365")


def test_plain_versions_of_everyday_items_come_first():
    peanut = names("peanut butter", "Energy Bar Peanut Butter", "Peanut Butter Creamy Salted")
    assert peanut[0] == "Peanut Butter Creamy Salted"
    cheddar = names("cheddar cheese", "Cheddar Macaroni & Cheese", "Unexpected Cheddar Cheese")
    assert cheddar[0] == "Unexpected Cheddar Cheese"
    juice = names("orange juice", "Orange Peach Mango Juice", "100% Orange Juice No Pulp")
    assert juice[0] == "100% Orange Juice No Pulp"
    index = SearchIndex(
        [
            Product(WF, "Organic Sliced Strawberries and Bananas", 849, brand="365"),
            Product(WF, "Banana", 59, brand="PRODUCE", per_lb=True),
        ]
    )
    assert index.search("bananas")[0].name == "Banana"


def test_like_prefers_a_similar_package_size():
    sizes = ("128 FZ", "64 FZ", "8 FZ")
    index = SearchIndex([Product(WF, f"Whole Milk, {size}", 100) for size in sizes])
    for size, expected in (("8 Fl Oz", "8 FZ"), ("2 Qt", "64 FZ"), ("1 Gallon", "128 FZ")):
        like = Product(TJ, "Whole Milk", 100, size=size)
        assert index.search("milk", like=like)[0].name == f"Whole Milk, {expected}"


def test_size_does_not_outweigh_being_the_right_product():
    index = SearchIndex(
        [Product(WF, "Almond Butter, 16 OZ", 100), Product(WF, "Peanut Butter, 28 OZ", 100)]
    )
    like = Product(TJ, "Creamy Peanut Butter", 100, size="16 Oz")
    assert index.search("butter", like=like)[0].name == "Peanut Butter, 28 OZ"
