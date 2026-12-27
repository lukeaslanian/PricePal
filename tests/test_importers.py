from pathlib import Path

import pytest

from pricepal.catalog import DEFAULT_WF, CatalogError, load_trader_joes, load_whole_foods
from pricepal.importers import (
    WholeFoodsItem,
    import_trader_joes,
    import_whole_foods,
    parse_whole_foods,
)

RAW_WF = Path(__file__).parent.parent / "data/raw/whole_foods_2024-12-13.txt"


def block(*lines):
    return "\n".join([*lines, "Add to list", ""])


@pytest.mark.parametrize(
    ("prices", "expected"),
    [
        (["$5.99"], WholeFoodsItem("Kale", 599)),
        (["99¢"], WholeFoodsItem("Kale", 99)),
        (["$7.99/lb"], WholeFoodsItem("Kale", 799, per_lb=True)),
        (["$4.49with Prime", "$4.99$5.29"], WholeFoodsItem("Kale", 499, 529, 449)),
        (["2 for $4.50with Prime", "2 for $5$2.69"], WholeFoodsItem("Kale", 250, 269, 225)),
    ],
)
def test_parses_every_price_format(prices, expected):
    assert parse_whole_foods(block("Kale", "365 by Whole Foods Market", "Kale", *prices)) == [
        expected
    ]


def test_ignores_page_chrome_repeats_and_unpriced_items():
    page = "My Store - H Street\n600 H St NE, 20002\n\nAll Products\n"
    kale = block("Kale", "365 by Whole Foods Market", "Kale", "$2.99")
    unpriced = block("Leeks", "365 by Whole Foods Market", "Leeks")
    assert parse_whole_foods(page + kale + unpriced + kale) == [WholeFoodsItem("Kale", 299)]


def test_every_listing_in_the_raw_capture_is_parsed():
    text = RAW_WF.read_text(encoding="utf-8")
    blocks = text.split("Add to list")[:-1]
    assert all(parse_whole_foods(part + "Add to list") for part in blocks)
    names = [item.name for item in parse_whole_foods(text)]
    assert not [name for name in names if "Prime" in name or "Add to" in name or "$" in name]


def test_bundled_catalog_matches_the_raw_capture(tmp_path):
    import_whole_foods(RAW_WF, tmp_path / "wf.csv", "2024-12-13")
    assert (tmp_path / "wf.csv").read_text("utf-8") == DEFAULT_WF.read_text("utf-8")
    products, as_of = load_whole_foods(tmp_path / "wf.csv")
    assert len(products) == 1859
    assert as_of == "2024-12-13"


HEADER = "sku,retail_price,item_title,inserted_at,store_code,availability\n"


def test_trader_joes_dump_keeps_only_price_changes(tmp_path):
    dump = tmp_path / "dump.csv"
    dump.write_text(
        HEADER + HEADER + '1,2.99,"New Name","2024-03-03 10:00:00",546,0\n'
        '1,1.99,"Old Name","2024-03-02 10:00:00",546,1\n'
        '1,1.99,"Old Name","2024-03-01 10:00:00",546,1\n'
        '1,0.01,"Old Name","2024-02-01 10:00:00",546,1\n'
        '1,5.00,"Old Name","2024-03-01 10:00:00",701,1\n'
        '2,4.00,"Gone, Long Ago","2024-01-01 10:00:00",546,1\n'
    )
    out = tmp_path / "tj.csv"
    assert import_trader_joes(dump, out) == 4

    products, as_of = load_trader_joes(out, "546")
    assert as_of == "2024-03-03"
    [product] = products  # SKU 2 hasn't been seen for over a month.
    assert (product.name, product.cents, product.in_stock) == ("New Name", 299, False)
    [earlier] = product.history
    assert (earlier.cents, earlier.first_seen, earlier.last_seen) == (
        199,
        "2024-03-01",
        "2024-03-02",
    )


def test_bad_files_raise_clear_errors(tmp_path):
    bad = tmp_path / "bad.csv"
    bad.write_text("name,cost\nx,1\n")
    with pytest.raises(CatalogError, match="missing columns"):
        load_whole_foods(bad)
    with pytest.raises(CatalogError, match="not a traderjoesprices.com dump"):
        import_trader_joes(bad, tmp_path / "out.csv")
    with pytest.raises(CatalogError, match="No Whole Foods products"):
        import_whole_foods(bad, tmp_path / "out.csv", "2024-01-01")
    with pytest.raises(CatalogError, match="Could not read"):
        load_trader_joes(tmp_path / "absent.csv")
    assert not (tmp_path / "out.csv").exists()
