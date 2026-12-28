import json
import random
from urllib.parse import parse_qs, urlparse

import pytest

from pricepal import update
from pricepal.models import TJ, WF, Product
from pricepal.update import UpdateError, download_trader_joes, download_whole_foods


@pytest.fixture
def site(monkeypatch):
    """Serve pages from a dict instead of the internet."""
    pages = {}

    def fetch(url, attempts=4):
        for start, page in pages.items():
            if url.startswith(start):
                body = page(url) if callable(page) else page
                return body if isinstance(body, bytes) else json.dumps(body).encode()
        raise UpdateError(f"nothing at {url}")

    monkeypatch.setattr(update, "_fetch", fetch)
    return pages


def test_trader_joes(site):
    site[f"{update.TJ_DATA}/stores.json"] = [
        {"code": "621", "name": "Union Market (621)", "address": "350 Florida Ave"}
    ]
    site[f"{update.TJ_DATA}/items.json"] = {
        "items": {
            "1": {"title": "Organic  Kale", "size": "10 Oz"},
            "2": {"title": "Placeholder", "size": None},
        }
    }
    site[f"{update.TJ_DATA}/stores/621.json"] = {
        "fetchedAt": "2030-01-02T07:51:43.355Z",
        "items": [["1", 2.29, False, False], ["2", 0.01, True, False], ["3", 5, True, False]],
    }
    catalog = download_trader_joes("621")
    assert (catalog.title, catalog.as_of) == ("Trader Joe's, Union Market", "2030-01-02")
    assert catalog.products == [
        Product(TJ, "Organic Kale", 229, sku="1", size="10 Oz", in_stock=False)
    ]
    with pytest.raises(UpdateError, match="no Trader Joe's 9"):
        download_trader_joes("9")


def whole_foods(site, listings, promised=None):
    """Imitate the site: categories overlap, some products have none, and order is random."""
    site[f"{update.WF_SITE}/stores/hstreet"] = (
        b'<h1 class="aplf-detail-store-name">H &amp; Street</h1> "storeCode":"10565"'
    )

    def category(url):
        query = parse_qs(urlparse(url).query)
        assert query["store"] == ["10565"]
        slug = query["leafCategory"][0]
        rows = [raw for raw in listings if slug in ("all-products", raw.get("category"))]
        random.shuffle(rows)
        offset = int(query["offset"][0])
        counts = {"all-products": promised or len(listings), "produce": 0}
        counts["produce"] = sum(raw.get("category") == "produce" for raw in listings)
        return {
            "facets": [{"refinements": [{"slug": s, "count": n} for s, n in counts.items()]}],
            "results": rows[offset : offset + 60],
        }

    site[f"{update.WF_SITE}/api/products/category/"] = category


def test_whole_foods_collects_shuffled_pages(site):
    random.seed(1)
    whole_foods(
        site,
        [
            {
                "slug": f"brand-thing-{n}-b{n:04}",
                "name": f"Thing {n}",
                "brand": "Brand",
                "regularPrice": 1.99,
                "category": "produce" if n % 2 else None,
            }
            for n in range(400)
        ],
    )
    seen = []
    catalog = download_whole_foods("hstreet", lambda done, total: seen.append((done, total)))
    assert catalog.title == "Whole Foods, H & Street"
    assert len(catalog.products) >= 392
    assert seen[-1] == (len(catalog.products), 400)


def test_whole_foods_prices(site):
    raw = {"slug": "x-b01", "name": "Chips, 14 OZ | Vegan, crunchy", "brand": "365"}
    sale = {"salePrice": 5, "saleMultiple": 2, "incrementalSalePrice": 4.5, "primeMultiple": 2}
    whole_foods(
        site,
        [
            raw | {"regularPrice": 2.69, "saleEndDate": "2030-01-05T23:59:59Z"} | sale,
            {"slug": "beef-b02", "name": "Beef", "brand": "MEAT", "regularPrice": 8, "uom": "lb"},
            {"slug": "gift-b03", "name": "Gift Card", "brand": "Cards"},
        ],
    )
    beef, chips = download_whole_foods("hstreet").products
    assert beef == Product(WF, "Beef", 800, sku="b02", brand="MEAT", per_lb=True)
    assert chips == Product(
        WF,
        "Chips, 14 OZ",
        250,
        sku="b01",
        brand="365",
        regular_cents=269,
        prime_cents=225,
        sale_ends="2030-01-05",
    )


def test_unlabeled_multipacks_are_looked_up(site):
    water = {"name": "Sparkling Water, 12 FZ", "brand": "365", "regularPrice": 5.49}
    whole_foods(
        site,
        [
            water | {"slug": "water-b01"},
            water | {"slug": "water-b02"},  # Its page is missing.
            water | {"slug": "water-b03", "regularPrice": 1.29},  # Clearly a single can.
        ],
    )
    site[f"{update.WF_SITE}/product/water-b01"] = (
        b'"dimensionValue":"12 Fl Oz (Pack of 12)","asin":"B01"'
    )
    twelve, unknown, single = download_whole_foods("hstreet").products
    assert twelve.full_name == "Sparkling Water, 12 FZ (12-pack)"
    assert twelve.unit_price_text() == "3.8¢/fl oz"
    assert (unknown.pack, single.pack) == (1, 1)


@pytest.mark.parametrize(
    ("page", "pack"),
    [
        ('"dimensionValue":"8 Fl Oz (Pack of 6)","asin":"B01"', 6),
        ('"name":"Bitters & Soda - 12oz Cans (Pack of 4) - Zero Sugar","asin":"B01"', 4),
        ('"veryShortName":"1% Chocolate Milk Box, 6ct 8oz","asin":"B01"', 6),
        ('"dimensionValue":"12 Fl Oz (Pack of 1)","asin":"B01","name":"12 Pack","asin":"B02"', 1),
        ('"name":"Cold Brew","asin":"B01"', 1),
    ],
)
def test_pack_count(site, page, pack):
    site[f"{update.WF_SITE}/product/milk-b01"] = page.encode()
    assert update._pack_count("milk-b01", "b01") == pack


def test_only_likely_multipacks_are_looked_up():
    def unclear(name, cents):
        return update._may_be_multipack(Product(WF, name, cents))

    assert unclear("Organic Chocolate Milk, 8 FZ", 1099)
    assert unclear("Organic Lemonade Multipack, 6.75 FZ", 419)
    assert not unclear("Coconut Water, 16 FZ", 399)
    assert not unclear("Milk & Cookies Ice Cream, 1 PT", 503)
    assert not unclear("Trappist Ale Single, 11.2 FZ", 599)
    assert not unclear("Lager 6pk, 12 FZ", 1099)


def test_whole_foods_failures(site):
    listing = [{"slug": "a-b01", "name": "A", "brand": "", "regularPrice": 1}]
    whole_foods(site, listing, promised=100)
    with pytest.raises(UpdateError, match="only 1 arrived"):
        download_whole_foods("hstreet")
    with pytest.raises(UpdateError, match="isn't a Whole Foods store"):
        download_whole_foods("../account")
    site[f"{update.WF_SITE}/stores/nowhere"] = b"<title>Store Name Store</title>"
    with pytest.raises(UpdateError, match="Couldn't find"):
        download_whole_foods("nowhere")
    site[f"{update.WF_SITE}/api/products/category/"] = b"<html>blocked</html>"
    site.pop(f"{update.WF_SITE}/stores/nowhere")
    with pytest.raises(UpdateError, match="didn't return the data"):
        download_whole_foods("hstreet")
