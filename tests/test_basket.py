import csv

import pytest

from pricepal.basket import Basket, Line
from pricepal.models import TJ, WF, Product, money, parse_size, to_cents


def tj(cents, sku="1"):
    return Product(TJ, "Joe's thing", cents, sku=sku)


def wf(cents, **kwargs):
    return Product(WF, "Whole thing, 16 oz", cents, **kwargs)


def test_money_is_exact():
    assert [to_cents(x) for x in ("0.29", "4.99", "19.99", "5")] == [29, 499, 1999, 500]
    assert [money(x) for x in (5, 499, 123456, -250)] == ["$0.05", "$4.99", "$1,234.56", "-$2.50"]


@pytest.mark.parametrize(
    ("name", "size"),
    [
        ("Beans, 15.5 oz", (15.5, "oz")),
        ("Carrots (5 Pound)", (80, "oz")),
        ("Milk, 1 gallon", (128, "fl oz")),
        ("Almondmilk (64 Fl Oz)", (64, "fl oz")),
        ("Eggs 18 Count", (18, "ct")),
        ("12 Doz", (144, "ct")),
        ("Broth, 32 FZ", (32, "fl oz")),
        ("Carrots 5lb Bag", (80, "oz")),
        ("Lemons", None),
        ("Soda, 4PK, 12 fl oz", (48, "fl oz")),
        ("Water, 12 Fl Oz (pack of 12)", (144, "fl oz")),
        ("Rose Wine, 4 X 250 Ml Cans", (pytest.approx(33.814, abs=0.001), "fl oz")),
        ("Apple Sauce Cups, 6 x 4oz (Pack of 1)", (24, "oz")),
        ("Soda 12-pack, 144 fl oz", None),
        ("Yogurt 4 Pack, 16 oz", None),
        ("Bars 4 Count, 5 OZ", None),
        ("Powder - 5g Fiber", None),
        ("Chocolate, 100 g", (100 / 28.3495, "oz")),
        ("Nothing, 0 oz", None),
    ],
)
def test_parse_size(name, size):
    assert parse_size(name) == size


def test_one_store_items_do_not_skew_the_comparison():
    basket = Basket([Line("a", tj(300), wf(500)), Line("b", tj(400), wf(200), 2)])
    basket.lines += [Line("c", tj(9900), None), Line("d", None, wf(150))]
    summary = basket.summary()
    assert (summary.tj, summary.wf, summary.compared) == (1100, 900, 2)
    assert (summary.tj_only, summary.wf_only) == (9900, 150)
    assert summary.split == 300 + 400
    assert summary.cheaper == WF


def test_a_tie_has_no_winner():
    assert Basket([Line("a", tj(300), wf(300))]).summary().cheaper is None
    assert Basket().summary().cheaper is None


def test_prime_prices_apply_only_where_they_exist():
    basket = Basket([Line("a", tj(300), wf(400, prime_cents=250)), Line("b", tj(300), wf(400))])
    assert basket.summary().wf == 800
    assert basket.summary(prime=True).wf == 650


def test_lines_must_make_sense():
    with pytest.raises(ValueError):
        Line("a", None, None)
    with pytest.raises(ValueError):
        Line("a", tj(1), None, 0)


def test_reprice():
    basket = Basket([Line("a", tj(300, "1"), wf(500, sku="x")), Line("b", tj(300, "2"), None)])
    assert basket.reprice([tj(350, "1")]) == 1
    assert basket.reprice([wf(450, sku="x")]) == 0
    assert [line.tj.cents for line in basket.lines] == [350, 300]
    assert basket.lines[0].wf.cents == 450


def test_unit_prices():
    assert Product(TJ, "Nuts", 499, size="16 Oz").unit_price_text() == "31.2¢/oz"
    assert Product(WF, "Nuts, 8 oz", 400, prime_cents=200).unit_price_text(prime=True) == "25.0¢/oz"
    assert Product(WF, "Beef", 800, per_lb=True).unit_price_text() == "50.0¢/oz"
    assert Product(TJ, "Saffron", 899, size="0.02 Oz").unit_price_text() == "$449.50/oz"
    assert Product(TJ, "Mango", 100, size="1 Each").unit_price_text() == ""


def test_save_and_load(tmp_path):
    path = tmp_path / "new" / "basket.json"
    basket = Basket([Line("a", tj(300), wf(400, prime_cents=250, per_lb=True), 3)])
    basket.lines.append(Line("b", None, wf(1)))
    basket.save(path)
    assert Basket.load(path) == basket
    assert [p.name for p in path.parent.iterdir()] == ["basket.json"]


@pytest.mark.parametrize(
    "text",
    [
        "",
        "[]",
        "{}",
        '{"lines": [{}]}',
        "nonsense",
        '{"lines": [{"label": "a", "quantity": 1, '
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
    Basket([Line("a", tj(300), wf(400), 2), Line("b", tj(1), None)]).export_csv(path)
    rows = list(csv.DictReader(path.open()))
    assert (rows[0]["tj_total"], rows[0]["wf_total"], rows[0]["cheaper"]) == ("6.00", "8.00", "TJ")
    assert (rows[1]["whole_foods"], rows[1]["wf_total"], rows[1]["cheaper"]) == ("", "", "")
