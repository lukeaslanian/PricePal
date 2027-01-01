import pytest

from pricepal.models import HM, LD, TJ, WF, Product
from pricepal.sources.labels import clean, settle, spell, tidy


@pytest.mark.parametrize(
    ("size", "expected"),
    [
        (".75 OZ.", "0.75 oz"),
        ("12FZ", "12 fl oz"),
        ("64 fl.oz", "64 fl oz"),
        ("2 LBS", "2 lb"),
        ("1 CT", "1 each"),
        ("1  Dozen", "1 dozen"),
        ("100 Sq. Ft.", "100 sq ft"),
        ("a handful", "a handful"),
    ],
)
def test_spelling_sizes_alike(size, expected):
    assert spell(size) == expected


@pytest.mark.parametrize(
    ("name", "brand", "aisle", "expected"),
    [
        ("Acme, Oat Bread, 24 OZ", "Acme", "bakery", ("Oat Bread", "24 oz")),
        # Nothing but the brand says what it is.
        ("Jarlsberg, 10 OZ", "Jarlsberg", "dairy", ("Jarlsberg", "10 oz")),
        ("Eggs, Large (12 Eggs), 12 CT", "", "dairy", ("Eggs, Large", "12 ct")),
        ("Eggs, Large, 12 Count, 24 OZ", "", "dairy", ("Eggs, Large", "12 ct")),
        ("Seltzer 1.5 L, 50.7 FZ", "", "drinks", ("Seltzer", "1.5 L")),
        ("Spritz, 355 FZ", "", "drinks", ("Spritz", "355 ml")),
        ("Dog Chew for 35 LB Dogs, 2.3 OZ", "", "pet", ("Dog Chew for 35 LB Dogs", "2.3 oz")),
        ("Cold Cups 16oz, 10 CT", "", "home", ("Cold Cups 16oz", "10 ct")),
        ("Avocado", "", "produce", ("Avocado", "1 each")),
        ("Avocado Bag", "", "produce", ("Avocado Bag", "")),
        ("Avocados, 4 ct, 1 CT", "", "produce", ("Avocados", "4 ct")),
    ],
)
def test_tidying_whole_foods_labels(name, brand, aisle, expected):
    product = tidy(Product(WF, name, 499, brand=brand, aisle=aisle))
    assert (product.name, product.size) == expected


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Toilet Paper 4 Count, 360 CT", ("Toilet Paper", "360 ct", 4)),
        ("Bath Tissue 6 Roll 320 Sheet, 320 CT", ("Bath Tissue", "320 ct", 6)),
        ("Baby Wipes 60 Count, 60 CT", ("Baby Wipes", "60 ct", 1)),
    ],
)
def test_rolls_of_paper_have_sheets(name, expected):
    product = tidy(Product(WF, name, 499, aisle="home"))
    assert (product.name, product.size, product.pack) == expected


@pytest.mark.parametrize(
    ("name", "aisle", "cents", "expected"),
    [
        ("Coffee, 11 FZ", "coffee", 499, "drinks"),
        ("Coffee, 12 OZ", "coffee", 499, "coffee"),
        ("Coffee, 8.8 OZ", "coffee", 199, "drinks"),
        ("Coffee Mix 20 Sticks, 9.5 OZ", "drinks", 879, "coffee"),
        ("Honey Citron Tea, 35 OZ", "coffee", 799, "coffee"),
        ("Iced Green Tea, 16 OZ", "drinks", 259, "drinks"),
        ("Energy Black Tea, 18 CT", "drinks", 419, "coffee"),
        ("Iced Tea, 4 CT", "drinks", 699, "drinks"),
        ("Green Tea Kombucha Bags, 16 CT", "coffee", 569, "coffee"),
        ("Zero Sugar Soda - Root Beer, 4-Pack", "coffee", 699, "drinks"),
        ("Apple Cider, 64 FZ", "produce", 449, "drinks"),
        ("Juice Oranges, 4 LB", "produce", 599, "produce"),
    ],
)
def test_what_is_ready_to_drink_is_with_the_drinks(name, aisle, cents, expected):
    assert tidy(Product(WF, name, cents, aisle=aisle)).aisle == expected


@pytest.mark.parametrize(
    ("name", "aisle", "expected"),
    [
        ("Whole Milk", "dairy", "64 fl oz"),
        ("Apple Juice", "coffee", "64 fl oz"),
        ("Goat Milk Cheese", "dairy", "64 oz"),
        ("Whole Milk Yogurt", "dairy", "64 oz"),
        ("Dry Milk", "pantry", "64 oz"),
    ],
)
def test_drinks_are_measured_in_fluid_ounces(name, aisle, expected):
    assert tidy(Product(HM, name, 599, size="64 oz", aisle=aisle)).size == expected


def yogurts(*more):
    """Tubs of yogurt at about 20 cents an ounce, and something unclear."""
    tubs = [
        Product(WF, f"{kind} Yogurt", cents, sku=kind, size=size, aisle="dairy")
        for kind, cents, size in (
            ("Plain", 640, "32 oz"),
            ("Whole Milk", 330, "16 oz"),
            ("Greek", 720, "35 oz"),
            ("Creamy", 110, "5.3 oz"),
        )
    ]
    return settle([*tubs, *more])[len(tubs) :]


def unclear(cents, name="Vanilla Yogurt 4 Pack", brand="Cow"):
    return Product(WF, name, cents, sku=f"{cents}", brand=brand, size="5.3 oz", aisle="dairy")


def test_the_price_says_whether_a_size_is_for_one_or_for_all():
    [each] = yogurts(unclear(449))
    assert (each.full_name, each.amount) == ("Vanilla Yogurt, 5.3 oz (4-pack)", (21.2, "oz"))
    [total] = yogurts(unclear(120))
    assert (total.full_name, total.amount) == ("Vanilla Yogurt 4 Pack, 5.3 oz", (5.3, "oz"))
    # Right in between, so nobody knows.
    [unknown] = yogurts(unclear(220))
    assert (unknown.full_name, unknown.amount) == ("Vanilla Yogurt 4 Pack, 5.3 oz", None)


def test_one_brand_packs_all_its_flavors_alike():
    plain, fancy = yogurts(unclear(449), unclear(300, "Fancy Yogurt 4 Pack"))
    assert (plain.pack, fancy.pack) == (4, 4)
    other = yogurts(unclear(449), unclear(300, "Fancy Yogurt 4 Pack", "Goat"))[1]
    assert other.amount is None


def test_drinks_in_a_pack_are_cans():
    cola = Product(WF, "Cola 6pk", 699, sku="1", size="12 fl oz", aisle="drinks")
    [cans] = settle([cola])
    assert (cans.full_name, cans.pack) == ("Cola, 12 fl oz (6-pack)", 6)


@pytest.mark.parametrize(
    ("name", "size", "cents", "known"),
    [
        ("Shin Ramyun Multi", "4.2 oz", 599, False),
        ("Shin Ramyun Multi", "16.8 oz", 599, True),
        ("Juice Multipack", "6.75 fl oz", 419, False),
        ("Trail Mix Multipack", "1.5 oz", 999, False),
        ("Trail Mix Multipack", "15 oz", 999, True),
    ],
)
def test_a_bundle_of_unknown_size_has_no_price_per_ounce(name, size, cents, known):
    mixes = [
        Product(HM, f"{kind} Trail Mix", 899, sku=kind, size="16 oz", aisle="snacks")
        for kind in ("Sweet", "Salty", "Spicy")
    ]
    aisle = "drinks" if "Juice" in name else "snacks"
    found = settle([*mixes, Product(HM, name, cents, sku="1", size=size, aisle=aisle)])[-1]
    assert (found.pack, bool(found.amount), bool(found.unit_price_text())) == (known, known, known)


@pytest.mark.parametrize(
    ("name", "size", "pack", "cents", "expected"),
    [
        ("Instant Noodle 5 Pack", "2.65 oz", 1, 399, 5),
        ("Udon Noodle Value Pack", "24 oz", 3, 899, 1),
        ("Chicken Noodle Soup", "14.5 oz", 6, 1899, 6),
        ("Coffee Mix 100 Sticks", "0.42 oz", 1, 2499, 100),
        ("Latte 10 Sticks", "4.76 oz", 1, 999, 1),
        ("Milk Tea 10 Bags", "7.06 oz", 1, 599, 1),
        ("Choco Pie 12 Pcs", "0.98 oz", 1, 509, 12),
        ("Ice Bar", "2.37 fl oz", 8, 799, 8),
        # Nobody sells 30 of these together, or 9 for $4.99.
        ("Custard", "24.3 oz", 30, 1299, 1),
        ("Biscuit Sticks", "4.57 oz", 9, 499, 1),
    ],
)
def test_what_one_can_weigh_says_if_a_size_is_for_all(name, size, pack, cents, expected):
    [settled] = settle([Product(HM, name, cents, sku="1", size=size, pack=pack)])
    assert (settled.pack, settled.size) == (expected, size)


def test_other_stores_labels_are_clear():
    product = Product(TJ, "Yogurt 4 Pack", 449, sku="1", size="21 Oz")
    assert settle([product]) == [product]


def test_products_join_the_aisle_of_others_like_them():
    shelf = [
        Product(WF, f"{kind} Oat Bread, 20 OZ", 499, sku=kind, aisle="bakery")
        for kind in ("Seeded", "Sliced", "Honey", "Soft")
    ]
    bread = Product(WF, "Brown Oat Bread, 20 OZ", 499, sku="new")
    eggs = Product(WF, "Brown Eggs, 12 CT", 399, sku="eggs")
    odd = Product(WF, "Gadget", 399, sku="odd")
    aisles = {product.sku: product.aisle for product in clean([*shelf, bread, eggs, odd], [])}
    assert (aisles["new"], aisles["eggs"], aisles["odd"]) == ("bakery", "dairy", "")
    # Once known, it stays known.
    old = [Product(WF, "Gadget", 399, sku="odd", aisle="home")]
    assert clean([odd], old)[0].aisle == "home"


@pytest.mark.parametrize(
    ("aisle", "size", "expected"),
    [
        ("alcohol", "16 oz", "pantry"),
        ("home", "16 oz", "pantry"),
        # That's a whiskey.
        ("alcohol", "25 fl oz", "alcohol"),
        # Close enough, and the store may have a reason.
        ("bakery", "16 oz", "bakery"),
    ],
)
def test_food_in_the_wrong_aisle_is_moved(aisle, size, expected):
    shelf = [
        Product(LD, f"{kind} peanut butter", 299, sku=kind, size="16 oz", aisle="pantry")
        for kind in ("Creamy", "Crunchy", "Natural")
    ]
    odd = Product(LD, "Smooth peanut butter", 199, sku="odd", size=size, aisle=aisle)
    aisles = {product.sku: product.aisle for product in clean([*shelf, odd], [])}
    assert aisles["odd"] == expected


def test_cleaning_twice_changes_nothing(catalogs):
    for store in (WF, LD):
        products = catalogs[store].products[:400]
        once = clean(products, products)
        assert clean(once, once) == once
