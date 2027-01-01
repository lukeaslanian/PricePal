import csv
import json
from dataclasses import replace

import pytest

from pricepal.basket import Basket, Line, Plan, match
from pricepal.models import LD, TJ, WF, Product, money, to_cents
from pricepal.search import SearchIndex


def tj(cents, sku="1"):
    return Product(TJ, "Joe's thing", cents, sku=sku)


def wf(cents, **kwargs):
    return Product(WF, "Whole thing, 16 oz", cents, **kwargs)


def test_money_is_exact():
    assert [to_cents(x) for x in ("0.29", "4.99", "19.99", "5")] == [29, 499, 1999, 500]
    assert [money(x) for x in (5, 499, 123456, -250)] == ["$0.05", "$4.99", "$1,234.56", "-$2.50"]


def line(label="thing", quantity=1, **cents):
    products = {store: Product(store, "Thing", price) for store, price in cents.items()}
    return Line(label, products, quantity)


def test_advice_ranks_stores_pairs_and_trios():
    basket = Basket([line(TJ=300, WF=500, LD=400), line(TJ=900, WF=200, LD=400), line(LD=100)])
    basket.lines.append(line("nowhere"))
    advice = basket.advice([TJ, WF, LD])
    # Lidl has the most of the list, so it comes before stores with a lower total.
    assert advice.singles == [Plan((LD,), 900, 1), Plan((WF,), 700, 2), Plan((TJ,), 1200, 2)]
    assert advice.pair == Plan((WF, LD), 700, 1)
    assert advice.trio == Plan((TJ, WF, LD), 600, 1)
    assert advice.best == advice.trio


@pytest.mark.parametrize(("trip", "stops"), [(0, 3), (99, 3), (100, 2), (199, 2), (200, 1)])
def test_another_stop_must_save_more_than_the_trip_costs(trip, stops):
    basket = Basket([line(TJ=300, WF=500, LD=400), line(TJ=900, WF=200, LD=400), line(LD=100)])
    assert len(basket.advice([TJ, WF, LD], trip=trip).best.stores) == stops


def test_a_stop_for_something_no_other_store_has_is_always_worth_it():
    basket = Basket([line(TJ=300), line(LD=100)])
    assert basket.advice([TJ, LD], trip=100_000).best.stores == (TJ, LD)


def test_advice_without_anything_to_buy():
    assert Basket().advice([TJ, WF]).best is None
    assert Basket([line("nowhere")]).advice([TJ]).best is None


def test_more_stores_are_only_offered_when_that_costs_less():
    # Whole Foods is never cheaper.
    assert Basket([line(TJ=1, WF=2)]).advice([TJ, WF]).pair is None
    # Lidl is the cheapest place for both things, and a third store has nothing to add.
    basket = Basket([line(TJ=300, WF=400, LD=100), line(TJ=500, WF=400, LD=200)])
    advice = basket.advice([TJ, WF, LD])
    assert (advice.best, advice.pair, advice.trio) == (Plan((LD,), 300, 0), None, None)


def test_prime_prices_apply_only_where_they_exist():
    products = {TJ: tj(300), WF: wf(400, prime_cents=250)}
    assert Line("a", products).cheapest([TJ, WF]) == (300, TJ)
    assert Line("a", products).cheapest([TJ, WF], prime=True) == (250, WF)


def test_different_sizes_are_compared_by_amount():
    def milk(store, size):
        return Product(store, "Milk", 100, size=size)

    sizes = {TJ: milk(TJ, "8 oz"), WF: milk(WF, "16 oz"), LD: milk(LD, "64 oz")}
    middle = Line("milk", sizes)
    assert [middle.packs(store) for store in sizes] == [2, 1, 1]
    assert middle.total(TJ) == 200
    asked = Line("4 lb milk", sizes, quantity=2)
    assert [asked.packs(store) for store in sizes] == [8, 4, 1]
    assert asked.total(WF) == 800
    # Weight and count can't be compared, so buy one of each.
    unlike = Line("milk", {TJ: milk(TJ, "8 oz"), WF: milk(WF, "12 ct")})
    assert (unlike.packs(TJ), unlike.packs(WF)) == (1, 1)


def test_single_fruit_is_compared_with_fruit_by_the_pound():
    single = Product(TJ, "Bananas", 23, size="1 Each")
    pound = Product(WF, "Banana", 59, per_lb=True)
    bananas = Line("1 lb bananas", {TJ: single, WF: pound})
    assert (bananas.packs(TJ), bananas.packs(WF)) == (3, 1)
    six = replace(bananas, label="6 bananas")
    assert (six.packs(TJ), six.packs(WF)) == (6, 2)


def test_bags_of_fruit_are_compared_with_single_ones():
    avocados = Line(
        "avocados",
        {
            TJ: Product(TJ, "Avocados", 449, size="4 ct", aisle="produce"),
            LD: Product(LD, "Avocado", 89, size="1 each", aisle="produce"),
        },
    )
    assert (avocados.packs(TJ), avocados.packs(LD)) == (1, 4)
    assert avocados.cheapest([TJ, LD]) == (356, LD)


def test_a_pack_of_unknown_size_counts_as_one():
    yogurts = {
        TJ: Product(TJ, "Yogurt", 100, size="5.3 oz"),
        WF: Product(WF, "Yogurt Multipack", 499, size="5.3 oz", pack=0),
    }
    line = Line("32 oz yogurt", yogurts)
    assert (line.packs(TJ), line.packs(WF)) == (6, 1)
    assert yogurts[WF].unit_price_text() == ""


def test_lines_must_make_sense():
    with pytest.raises(ValueError):
        Line("a", {TJ: tj(1)}, 0)


def test_saved_baskets_get_current_products():
    def butter(store, name, cents, brand=""):
        return Product(store, name, cents, brand=brand, sku=name, size="8 oz")

    shelves = {
        TJ: [butter(TJ, "Salted Butter", 350)],
        WF: [butter(WF, "Salted Butter", 400, "365"), butter(WF, "Irish Butter", 600, "Kerrygold")],
    }
    indexes = {store: SearchIndex(products) for store, products in shelves.items()}
    old_tj = butter(TJ, "Old Butter", 200)
    old_wf = butter(WF, "Irish Butter Sticks", 500, "Kerrygold")
    elsewhere = butter(LD, "Lidl Butter", 100)
    repriced = Line("butter", {TJ: butter(TJ, "Salted Butter", 300)}, 2)
    matched = Line("butter", {TJ: old_tj, WF: old_wf, LD: elsewhere})
    picked = replace(matched, picked=frozenset({WF}))
    nothing = Line("zzzz", {TJ: old_tj}, picked=frozenset({TJ}))
    basket = Basket([repriced, matched, picked, nothing])

    salted, irish = shelves[WF]
    assert basket.refresh(indexes) == [(old_wf, irish), (old_tj, None)]
    assert basket.lines == [
        replace(repriced, products={TJ: shelves[TJ][0]}),
        # Stores that aren't loaded keep what they had.
        replace(matched, products={TJ: shelves[TJ][0], WF: salted, LD: elsewhere}),
        # What was picked by hand gives way to what's most like it.
        replace(picked, products={TJ: shelves[TJ][0], WF: irish, LD: elsewhere}),
        Line("zzzz", {}),
    ]
    assert basket.refresh(indexes) == []


def test_matching_keeps_what_was_picked_by_hand():
    def butter(store, name, brand="", cents=300):
        return Product(store, name, cents, brand=brand, sku=name, size="8 oz")

    shelves = {
        TJ: [butter(TJ, "Salted Butter"), butter(TJ, "Peanut Butter")],
        WF: [butter(WF, "Salted Butter", "365"), butter(WF, "Irish Butter", "Kerrygold")],
        LD: [butter(LD, "Irish Butter", "Kerrygold"), butter(LD, "Organic Salted Butter", "Lidl")],
    }
    indexes = {store: SearchIndex(products) for store, products in shelves.items()}

    def names(prefer):
        found = match(Line("butter", {}, prefer=prefer), indexes)
        return {store: product.name for store, product in found.products.items()}

    assert names("") == {TJ: "Salted Butter", WF: "Salted Butter", LD: "Organic Salted Butter"}
    assert names("kerrygold") == {WF: "Irish Butter", LD: "Irish Butter"}
    assert names("organic") == {LD: "Organic Salted Butter"}
    assert names("store brand")[WF] == "Salted Butter"
    irish = Line("butter", {WF: shelves[WF][1]}, picked=frozenset({WF}))
    assert match(irish, indexes).products[WF].name == "Irish Butter"


def test_unit_prices():
    assert Product(TJ, "Nuts", 499, size="16 Oz").unit_price_text() == "31.2¢/oz"
    assert Product(WF, "Nuts, 8 oz", 400, prime_cents=200).unit_price_text(prime=True) == "25.0¢/oz"
    assert Product(WF, "Beef", 800, per_lb=True).unit_price_text() == "50.0¢/oz"
    assert Product(TJ, "Saffron", 899, size="0.02 Oz").unit_price_text() == "$449.50/oz"
    assert Product(TJ, "Mango", 100, size="1 Each").unit_price_text() == ""


def test_save_and_load(tmp_path):
    path = tmp_path / "new" / "basket.json"
    both = {TJ: tj(300), WF: wf(400, prime_cents=250, per_lb=True)}
    basket = Basket([Line("a", both, 3, "organic", frozenset({WF})), Line("b", {})])
    basket.save(path)
    assert Basket.load(path) == basket
    assert [p.name for p in path.parent.iterdir()] == ["basket.json"]


def test_baskets_from_the_two_store_version_still_open(tmp_path):
    path = tmp_path / "basket.json"
    saved = {"label": "a", "quantity": 2, "tj": tj(300).to_dict(), "wf": None}
    path.write_text(json.dumps({"version": 1, "lines": [saved]}))
    assert Basket.load(path).lines == [Line("a", {TJ: tj(300)}, 2, picked=frozenset({TJ}))]


@pytest.mark.parametrize(
    "text",
    [
        "",
        "[]",
        "{}",
        '{"version": 2, "lines": [{}]}',
        "nonsense",
        '{"version": 1, "lines": [{"label": "a", "quantity": 1, '
        '"tj": {"store": "TJ", "name": "x", "cents": "1"}, "wf": null}]}',
    ],
)
def test_load_rejects_other_files(tmp_path, text):
    path = tmp_path / "basket.json"
    path.write_text(text)
    with pytest.raises(ValueError, match="not a PricePal basket"):
        Basket.load(path)


def test_export(tmp_path):
    path = tmp_path / "out.csv"
    basket = Basket([Line("a", {TJ: tj(300), WF: wf(400)}, 2), Line("b", {TJ: tj(1)})])
    basket.export_csv(path, [TJ, WF])
    first, second = csv.DictReader(path.open())
    assert (first["TJ total"], first["WF total"], first["cheapest"]) == (
        "6.00",
        "8.00",
        "Trader Joe's",
    )
    assert (second["Whole Foods"], second["WF total"]) == ("", "")
