import pytest

from pricepal.models import HM, LD, TJ, WF, Product
from pricepal.search import SearchIndex, line_up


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
def test_queries_with_nothing_to_find(query, catalogs):
    assert SearchIndex(catalogs[TJ].products).search(query) == []


def test_like_brings_the_counterpart_to_the_top():
    shelf = SearchIndex(
        [
            Product(WF, name, 100)
            for name in ("Peanut Butter, Crunchy, 16 oz", "Organic Creamy Peanut Butter, 16 oz")
        ]
    )
    like = Product(TJ, "Organic Creamy Salted Peanut Butter", 100)
    assert shelf.search("peanut butter", like=like)[0].name.startswith("Organic Creamy")


def test_limit(catalogs):
    assert len(SearchIndex(catalogs[TJ].products).search("cheese", limit=3)) == 3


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


def test_the_everyday_kind_comes_first():
    flours = ("Almond Flour", "Flour Tortillas", "Rice Flour", "Unbleached All-Purpose Flour")
    assert names("flour", *flours)[0] == "Unbleached All-Purpose Flour"
    assert names("almond flour", *flours)[0] == "Almond Flour"
    # People mean the baking kind, but a bunch of flowers is still there to find.
    flower = names("flower", *flours, "Flower Bouquet")
    assert flower[0] == "Unbleached All-Purpose Flour"
    assert "Flower Bouquet" in flower
    butters = ("Almond Butter", "Peanut Butter", "Butter, Salted", "Cookie Butter")
    assert names("butter", *butters)[0] == "Butter, Salted"
    assert names("milk", "Oat Milk", "Organic Whole Milk", "Whole Milk")[0] == "Whole Milk"


def test_only_unknown_words_are_taken_for_typos():
    assert names("flour", "All-Purpose Flour", "Four Cheese Pizza") == ["All-Purpose Flour"]
    assert names("flourr", "All-Purpose Flour") == ["All-Purpose Flour"]


def test_a_size_in_the_search_is_not_part_of_the_name():
    index = SearchIndex([Product(TJ, "Ground Beef", 100, size=size) for size in ("1 lb", "2 lb")])
    assert [p.size for p in index.search("2 lb ground beef")] == ["2 lb", "1 lb"]


def test_describing_words_can_come_after_the_name():
    found = names("unsalted butter", "Irish Unsalted Butter", "Sweet Cream Butter, Unsalted")
    assert found[0] == "Irish Unsalted Butter"
    assert names("unsalted butter", "Butter, Unsalted", "Irish Unsalted Butter")[0][:6] == "Butter"
    assert names("chocolate milk", "Milk Chocolate", "Chocolate Milk")[0] == "Chocolate Milk"


def shelves(**names):
    return {
        store: SearchIndex([Product(store, name, 100, size="8 oz") for name in each])
        for store, each in names.items()
    }


def lined_up(query, indexes, **kwargs):
    rows = line_up(indexes, query, **kwargs)
    return [{store: product.name for store, product in row.items()} for row in rows]


def test_the_same_thing_shares_a_row():
    indexes = shelves(
        TJ=["Salted Butter", "Peanut Butter Creamy"],
        WF=["Irish Butter", "Creamy Peanut Butter", "Butter, Salted"],
        LD=["100% Irish butter", "Salted butter"],
    )
    assert lined_up("butter", indexes) == [
        {TJ: "Salted Butter", WF: "Butter, Salted", LD: "Salted butter"},
        {WF: "Irish Butter", LD: "100% Irish butter"},
        {TJ: "Peanut Butter Creamy", WF: "Creamy Peanut Butter"},
    ]
    assert lined_up("irish butter", indexes)[0] == {WF: "Irish Butter", LD: "100% Irish butter"}
    assert lined_up("zzzz", indexes) == []


def test_a_list_only_takes_the_thing_itself():
    indexes = shelves(TJ=["Peanut Butter"], WF=["Peanut Butter"], HM=["Peanut Butter Cookies"])
    assert HM in {store for row in lined_up("peanut butter", indexes) for store in row}
    assert lined_up("peanut butter", indexes, sure=True) == [
        {TJ: "Peanut Butter", WF: "Peanut Butter"}
    ]


@pytest.mark.parametrize("query", ["flour", "eggs", "whole milk", "black beans", "olive oil"])
def test_staples_line_up_across_the_real_stores(query, catalogs):
    indexes = {store: SearchIndex(catalogs[store].products) for store in (TJ, WF, LD)}
    [row] = line_up(indexes, query, rows=1, sure=True)
    assert set(row) == {TJ, WF, LD}
    units = {product.amount[1] for product in row.values()}
    assert len(units) == 1
