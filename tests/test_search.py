from dataclasses import replace

import pytest

from pricepal.models import HM, LD, TJ, WF, WG, Product
from pricepal.search import SearchIndex, asked_size, comparable, food, line_up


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


@pytest.mark.parametrize(
    ("query", "best", "other"),
    [
        ("bacon", "Uncured Hickory Smoked Bacon Slices", "Turkey Bacon"),
        ("bacon", "Applewood Bacon", "Plant-Based Bacon"),
        ("turkey bacon", "Uncured Turkey Bacon", "Bacon"),
        ("oat milk", "Oat Milk, Simple", "Oat Milk, Chocolate"),
        ("soy milk", "Soymilk (Sweetened, in a Box)", "Soymilk (Black Sesame)"),
        ("yogurt", "Plain Greek Yogurt", "Strawberry Yogurt"),
        ("pretzels", "Pretzels, Dry Roasted", "Pretzel Buns"),
        ("dish soap", "Liquid Dish Soap Citrus Scent", "Dish Soap Dispenser Pump"),
        ("rice", "Extra Long Grain White Rice", "Instant White Rice"),
        ("white rice", "Jasmine Rice from Thailand", "Brown Jasmine Rice"),
        ("chicken breast", "Organic Free Range Chicken Breasts", "Pesto Chicken Breast"),
        ("tortilla chips", "White Corn Tortilla Chips", "Quinoa Infused Tortilla Chips"),
    ],
)
def test_lookalikes_come_later(query, best, other):
    assert names(query, other, best)[0] == best


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Ketchup with Extra Tomatoes", "ketchup"),
        ("No Sugar Added Ketchup", "ketchup"),
        ("Black Beans, No Added Salt", "bean"),
        ("3-in-1 Coffee", "coffee"),
        ("Bone in Chicken Thighs", "chicken"),
        ("Orange Juice No Pulp from Florida", "juice"),
        ("Seitan", "seitan"),
    ],
)
def test_what_a_name_is_about(name, expected):
    assert food(Product(TJ, name, 100)) == expected


def test_another_color_is_another_thing():
    peppers = ["Yellow Bell Pepper", "Bell Pepper", "Red Bell Pepper"]
    assert names("yellow bell pepper", *reversed(peppers)) == peppers
    indexes = shelves(TJ=["Yellow Onion"], WF=["Red Onion"], LD=["Yellow onion"])
    assert lined_up("onion", indexes)[0] == {TJ: "Yellow Onion", LD: "Yellow onion"}


def test_numbers_only_narrow_a_search():
    beef = ("Ground Beef", "80/20 Ground Beef", "Ground Beef, 93/7")
    assert set(names("80/20 ground beef", *beef)) == set(beef)
    assert names("80/20 ground beef", *beef)[0] == "80/20 Ground Beef"


def test_the_aisle_says_what_something_is():
    def first(query, *products):
        shelf = [Product(WF, name, 100, aisle=aisle) for name, aisle in products]
        return SearchIndex(shelf).search(query)[0].name

    assert first("ginger", ("Ginger", "health"), ("Ginger Root", "produce")) == "Ginger Root"
    assert first("eggs", ("Eggs", "snacks"), ("Brown Eggs", "dairy")) == "Brown Eggs"
    peas = (("Sweet Peas", "pantry"), ("Petite Peas", "frozen"))
    assert first("frozen peas", *peas) == "Petite Peas"
    assert first("canned peas", *peas) == "Sweet Peas"


@pytest.mark.parametrize(
    ("query", "size", "name"),
    [
        ("2 lb Ground Beef", (32, "oz"), "ground beef"),
        ("18 large eggs", (18, "ct"), "large eggs"),
        ("6 bananas", (36, "oz"), "bananas"),
        ("gallon of milk", (128, "oz"), "of milk"),
        ("6 yogurts", None, "6 yogurts"),
        ("milk", None, "milk"),
    ],
)
def test_reading_how_much_is_asked_for(query, size, name):
    asked, rest = asked_size(query)
    assert (asked, " ".join(rest.split())) == (size, name)


def test_amounts_are_turned_into_ounces():
    def ounces(name, size, aisle=""):
        return comparable(Product(WF, name, 100, size=size, aisle=aisle))

    assert ounces("Organic Lemons", "6 ct", "produce") == (24, "oz")
    assert ounces("Lemon Cookies", "6 ct", "snacks") == (6, "ct")
    assert ounces("Whole Milk", "1 gallon", "dairy") == (128, "oz")
    # A pint of berries weighs about 12 ounces.
    assert ounces("Blueberries", "1 pint", "produce") == (12, "oz")
    assert ounces("Blueberries", "") is None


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


def shelf(store, *products):
    return SearchIndex(
        [
            Product(store, name, cents, sku=f"{name} {size}", size=size, aisle="pantry")
            for name, size, cents in products
        ]
    )


def test_a_word_that_another_store_knows_is_no_typo():
    indexes = shelves(TJ=["Chickpeas"], HM=["Chicken Broth"])
    assert lined_up("chickpeas", indexes) == [{TJ: "Chickpeas"}]


def test_tiny_packages_only_come_first_when_asked_for():
    indexes = {
        TJ: shelf(TJ, ("Corn Chips", "12 oz", 299)),
        WF: shelf(WF, ("Corn Chips", "1 oz", 179), ("Sea Salt Corn Chips", "10 oz", 399)),
        LD: shelf(LD, ("Corn Chips", "13 oz", 219)),
    }
    [row] = line_up(indexes, "corn chips", rows=1, sure=True)
    assert row[WF].size == "10 oz"
    [row] = line_up(indexes, "1 oz corn chips", rows=1, sure=True)
    assert row[WF].size == "1 oz"


def test_lists_take_the_size_that_costs_least():
    indexes = {
        TJ: shelf(TJ, ("Strawberries", "1 lb", 549), ("Strawberries", "2 lb", 699)),
        WF: shelf(WF, ("Strawberries", "1 lb", 299), ("Strawberries", "2 lb", 899)),
        LD: shelf(LD, ("Strawberries", "2 lb", 499)),
        WG: shelf(WG, ("Strawberries", "2 lb", 549)),
    }
    [row] = line_up(indexes, "strawberries", rows=1, sure=True)
    assert {store: product.size for store, product in row.items()} == {
        TJ: "2 lb",
        WF: "1 lb",
        LD: "2 lb",
        WG: "2 lb",
    }
    [row] = line_up(indexes, "1 lb strawberries", rows=1, sure=True)
    assert (row[TJ].size, row[WF].size) == ("1 lb", "1 lb")


def test_nobody_buys_seven_to_get_the_usual_amount():
    indexes = {
        TJ: shelf(TJ, ("Minced Garlic", "16 oz", 299)),
        WF: shelf(WF, ("Minced Garlic", "2 oz", 99)),
        LD: shelf(LD, ("Minced Garlic", "16 oz", 259)),
    }
    [row] = line_up(indexes, "minced garlic", rows=1, sure=True)
    assert row.keys() == {TJ, LD}
    [row] = line_up(indexes, "2 oz minced garlic", rows=1, sure=True)
    assert row.keys() == {TJ, WF, LD}


def test_the_organic_one_will_do_if_it_costs_less():
    loaves = [("Wheat Bread", "24 oz", 459), ("Organic Wheat Bread", "24 oz", 339)]
    indexes = {TJ: shelf(TJ, ("Wheat Bread", "24 oz", 299)), WF: shelf(WF, *loaves)}
    assert lined_up("wheat bread", indexes, rows=1, sure=True) == [
        {TJ: "Wheat Bread", WF: "Organic Wheat Bread"}
    ]
    # Anything else won't do if organic is what was asked for.
    assert lined_up("organic wheat bread", indexes, rows=1, sure=True) == [
        {WF: "Organic Wheat Bread"}
    ]


def test_a_brand_can_say_that_it_is_organic():
    milk = Product(WF, "Whole Milk", 699, brand="Organic Valley", size="64 fl oz")
    index = SearchIndex([milk, Product(WF, "Whole Milk", 399, size="64 fl oz")])
    assert index.search("organic milk")[0] == milk


def test_more_for_the_same_price_is_better():
    cola = [Product(WF, "Cola", 779, size="12 fl oz", pack=pack) for pack in (6, 12)]
    indexes = {WF: SearchIndex(cola), LD: shelf(LD, ("Cola", "67.6 fl oz", 99))}
    [row] = line_up(indexes, "cola", rows=1, sure=True)
    assert row[WF].pack == 12


def test_things_in_stock_come_first():
    milk = Product(TJ, "Whole Milk", 399, size="0.5 gallon")
    gone = replace(milk, cents=199, in_stock=False)
    small = Product(TJ, "Large Eggs", 299, size="12 ct", in_stock=False)
    index = SearchIndex([gone, milk, small])
    assert index.search("whole milk") == [milk, gone]
    # Not even at a lower price.
    assert line_up({TJ: index}, "whole milk", rows=1, sure=True) == [{TJ: milk}]
    assert line_up({TJ: index}, "eggs", rows=1, sure=True) == [{TJ: small}]


def test_something_similar_is_better_than_nothing():
    indexes = {
        TJ: shelf(TJ, ("Smoked Ham", "8 oz", 499)),
        LD: shelf(LD, ("Smoked Ham", "8 oz", 399)),
        WF: shelf(WF, ("Black Forest Ham", "6 oz", 699)),
    }
    assert line_up(indexes, "ham", rows=1, sure=True)[0].keys() == {TJ, WF, LD}


def test_an_aisle_far_away_holds_something_else():
    tea = Product(TJ, "Ginger", 100, aisle="produce")
    pills = Product(WF, "Ginger", 100, aisle="health")
    indexes = {TJ: SearchIndex([tea]), WF: SearchIndex([pills])}
    assert line_up(indexes, "ginger") == [{TJ: tea}, {WF: pills}]


@pytest.mark.parametrize("query", ["flour", "eggs", "whole milk", "black beans", "olive oil"])
def test_staples_line_up_across_the_real_stores(query, catalogs):
    indexes = {store: SearchIndex(catalogs[store].products) for store in (TJ, WF, LD)}
    [row] = line_up(indexes, query, rows=1, sure=True)
    assert set(row) == {TJ, WF, LD}
    units = {product.amount[1] for product in row.values()}
    assert len(units) == 1
