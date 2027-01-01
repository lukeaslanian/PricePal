import json
import random
import sys
from email.message import Message
from html import escape
from io import BytesIO
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlparse

import pytest

from pricepal.models import HM, HT, LD, TJ, WF, WG, Product
from pricepal.sources import (
    UpdateError,
    h_mart,
    harris_teeter,
    lidl,
    trader_joes,
    wegmans,
    whole_foods,
)
from pricepal.sources.download import Missing, fetch


@pytest.fixture
def site(monkeypatch):
    """Serve pages from a dict instead of the internet."""
    pages = {}

    def fetch(url, attempts=6, request=None):
        for start, page in pages.items():
            if url.startswith(start):
                body = page(url) if callable(page) else page
                return body if isinstance(body, bytes) else json.dumps(body).encode()
        raise Missing(f"nothing at {url}")

    monkeypatch.setattr(sys.modules["pricepal.sources.download"], "fetch", fetch)
    return pages


@pytest.mark.parametrize(
    ("asked", "breaks"),
    [
        ("7", [7, 7]),
        ("86400", [600, 600]),
        (None, [30, 60]),
        ("Fri, 31 Dec 2027 23:59:59 GMT", [30, 60]),
    ],
)
def test_waits_when_asked_to_slow_down(monkeypatch, asked, breaks):
    download = sys.modules["pricepal.sources.download"]
    slept, busy = [], len(breaks)

    def urlopen(request, timeout):
        nonlocal busy
        if not busy:
            return BytesIO(b"milk")
        busy -= 1
        headers = Message()
        if asked:
            headers["Retry-After"] = asked
        raise HTTPError(request.full_url, 429, "Too Many Requests", headers, None)

    monkeypatch.setattr(download, "urlopen", urlopen)
    monkeypatch.setattr(download, "_queues", {})
    monkeypatch.setattr(download.time, "sleep", slept.append)
    monkeypatch.setattr(download.time, "monotonic", lambda: sum(slept))
    assert fetch("https://store.example/milk") == b"milk"
    assert slept == breaks


def test_requests_to_whole_foods_are_spaced_out(monkeypatch):
    download = sys.modules["pricepal.sources.download"]
    slept = []
    monkeypatch.setattr(download, "urlopen", lambda request, timeout: BytesIO(b"milk"))
    monkeypatch.setattr(download, "_queues", {})
    monkeypatch.setattr(download.time, "sleep", slept.append)
    monkeypatch.setattr(download.time, "monotonic", lambda: sum(slept))
    for _ in range(3):
        fetch(f"{whole_foods.WF_SITE}/stores/hstreet")
        fetch(f"{lidl.SITE}/h/drinks")
    assert slept == [0.6, 0.6]


def test_trader_joes(site):
    site[f"{trader_joes.TJ_DATA}/stores.json"] = [
        {"code": "621", "name": "Union Market (621)", "address": "350 Florida Ave"}
    ]
    site[f"{trader_joes.TJ_DATA}/items.json"] = {
        "items": {
            "1": {"title": "Organic  Kale", "size": "10 Oz", "imageUrl": "/products/M20702/1"},
            "2": {"title": "Placeholder", "size": None},
        }
    }
    site[f"{trader_joes.TJ_DATA}/stores/621.json"] = {
        "fetchedAt": "2030-01-02T07:51:43.355Z",
        "items": [["1", 2.29, False, False], ["2", 0.01, True, False], ["3", 5, True, False]],
    }
    catalog = trader_joes.download("621")
    assert (catalog.title, catalog.as_of) == ("Trader Joe's, Union Market", "2030-01-02")
    assert catalog.products == [
        Product(TJ, "Organic Kale", 229, sku="1", size="10 Oz", aisle="produce", in_stock=False)
    ]
    assert trader_joes._aisle("/content/products/m20803/5.png") == "seafood"
    assert trader_joes._aisle("/content/products/m99999/5.png") == ""
    with pytest.raises(UpdateError, match="no Trader Joe's 9"):
        trader_joes.download("9")


def imitate_whole_foods(site, listings, promised=None):
    """Imitate the site: categories overlap, some products have none, and order is random."""
    site[f"{whole_foods.WF_SITE}/stores/hstreet"] = (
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

    site[f"{whole_foods.WF_SITE}/api/products/category/"] = category


def test_whole_foods_collects_shuffled_pages(site):
    random.seed(1)
    imitate_whole_foods(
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
    catalog = whole_foods.download("hstreet", lambda done, total: seen.append((done, total)))
    assert catalog.title == "Whole Foods, H & Street"
    assert len(catalog.products) >= 392
    assert seen[-1] == (len(catalog.products), 400)


def test_whole_foods_prices(site):
    raw = {"slug": "x-b01", "name": "Chips, 14 OZ | Vegan, crunchy", "brand": "365"}
    sale = {"salePrice": 5, "saleMultiple": 2, "incrementalSalePrice": 4.5, "primeMultiple": 2}
    imitate_whole_foods(
        site,
        [
            raw
            | {"regularPrice": 2.69, "saleEndDate": "2030-01-05T23:59:59Z", "category": "produce"}
            | sale,
            {"slug": "beef-b02", "name": "Beef", "brand": "MEAT", "regularPrice": 8, "uom": "lb"},
            {"slug": "gift-b03", "name": "Gift Card", "brand": "Cards"},
        ],
    )
    beef, chips = whole_foods.download("hstreet").products
    assert beef == Product(WF, "Beef", 800, sku="b02", brand="MEAT", aisle="meat", per_lb=True)
    assert chips == Product(
        WF,
        "Chips, 14 OZ",
        250,
        sku="b01",
        brand="365",
        aisle="produce",
        regular_cents=269,
        prime_cents=225,
        sale_ends="2030-01-05",
    )


def test_unlabeled_multipacks_are_looked_up(site):
    water = {"name": "Sparkling Water, 12 FZ", "brand": "365", "regularPrice": 5.49}
    imitate_whole_foods(
        site,
        [
            water | {"slug": "water-b01"},
            water | {"slug": "water-b02"},  # Its page is missing.
            water | {"slug": "water-b03", "regularPrice": 1.29},  # Clearly a single can.
        ],
    )
    site[f"{whole_foods.WF_SITE}/product/water-b01"] = (
        b'"dimensionValue":"12 Fl Oz (Pack of 12)","asin":"B01"'
    )
    twelve, unknown, single = whole_foods.download("hstreet").products
    assert twelve.full_name == "Sparkling Water, 12 FZ (12-pack)"
    assert twelve.unit_price_text() == "3.8¢/fl oz"
    assert (unknown.pack, single.pack) == (1, 1)

    del site[f"{whole_foods.WF_SITE}/product/water-b01"]
    assert whole_foods.download("hstreet", packs={"b01": 12}).products[0].pack == 12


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
    site[f"{whole_foods.WF_SITE}/product/milk-b01"] = page.encode()
    assert whole_foods._pack_count("milk-b01", "b01") == pack


def test_only_likely_multipacks_are_looked_up():
    def unclear(name, cents):
        return whole_foods._may_be_multipack(Product(WF, name, cents))

    assert unclear("Organic Chocolate Milk, 8 FZ", 1099)
    assert unclear("Organic Lemonade Multipack, 6.75 FZ", 419)
    assert not unclear("Coconut Water, 16 FZ", 399)
    assert not unclear("Milk & Cookies Ice Cream, 1 PT", 503)
    assert not unclear("Trappist Ale Single, 11.2 FZ", 599)
    assert not unclear("Lager 6pk, 12 FZ", 1099)


def test_whole_foods_failures(site):
    listing = [{"slug": "a-b01", "name": "A", "brand": "", "regularPrice": 1}]
    imitate_whole_foods(site, listing, promised=100)
    with pytest.raises(UpdateError, match="only 1 arrived"):
        whole_foods.download("hstreet")
    with pytest.raises(UpdateError, match="isn't a Whole Foods store"):
        whole_foods.download("../account")
    site[f"{whole_foods.WF_SITE}/stores/nowhere"] = b"<title>Store Name Store</title>"
    with pytest.raises(UpdateError, match="Couldn't find"):
        whole_foods.download("nowhere")
    site[f"{whole_foods.WF_SITE}/api/products/category/"] = b"<html>blocked</html>"
    site.pop(f"{whole_foods.WF_SITE}/stores/nowhere")
    with pytest.raises(UpdateError, match="didn't return the data"):
        whole_foods.download("hstreet")


def tile(**changes):
    raw = {
        "productId": 11,
        "keyfacts": {"title": "Milbona whole milk"},
        "fullTitle": "MILBONA Milbona whole milk",
        "price": {"price": 1.97, "oldPrice": 2.09, "packaging": {"text": "64 fl.oz."}},
        "regionsV2": {"1449": {"regionPriceId": "2"}, "1542": {"regionPriceId": "2"}},
        "regionsPrices": {"2": {"currentPrice": {"price": 2.5}}},
    }
    return f'<div data-grid-data="{escape(json.dumps(raw | changes))}">'


def test_lidl(site):
    loose = {"price": 0.47, "basePrice": {"text": "$ 0.47 per lb."}}
    eggs = {"price": 2.55, "packaging": {"text": "12 Piece"}}
    named = {"title": "Cheerios® family size"}
    pages = {
        "?offset=0": tile() * lidl._PAGE,
        "?offset=48": tile(productId=12, keyfacts={"title": "bananas"}, fullTitle="", price=loose)
        + tile(productId=13, keyfacts={"title": "eggs"}, fullTitle="eggs", price=eggs)
        + tile(productId=14, keyfacts=named, fullTitle="Cheerios® family size")
        + tile(productId=16, keyfacts={"title": "Cien soap"}, fullTitle="Cien soap"),
        # The page before was short, but wasn't the last.
        "?offset=96": tile(productId=15),
        "?offset=144": "",
    }
    site[lidl.SITE] = lambda url: pages[url[url.index("?") :]].encode()
    products = {product.sku: product for product in lidl.download().products}
    assert products["11"] == Product(
        LD,
        "Whole milk",
        197,
        sku="11",
        brand="Milbona",
        size="64 fl.oz",
        aisle="snacks",  # It's in every aisle here, and the last one counts.
        regular_cents=209,
    )
    assert products["12"].per_lb
    assert products["13"].amount == (12, "ct")
    assert (products["14"].name, products["14"].brand) == ("Cheerios family size", "Cheerios")
    assert (products["16"].name, products["16"].brand) == ("Soap", "Cien")
    assert "15" in products

    catalog = lidl.download("1449")
    assert (catalog.location, catalog.products[0].cents) == ("store 1449", 250)
    assert lidl.download("1542").location == "14th St NW"
    with pytest.raises(UpdateError, match="no Lidl store 9"):
        lidl.download("9")
    site[lidl.SITE] = b"<html></html>"
    with pytest.raises(UpdateError, match="came back empty"):
        lidl.download()


@pytest.mark.parametrize(
    ("name", "parts"),
    [
        ("Ramen 4.23 Oz (120g) 5 Packs", ("Ramen", "4.23 oz", 5)),
        ("Drink 5.07 Fl Oz (150ml) X 4ea", ("Drink", "5.07 fl oz", 4)),
        ("Sweet Rice 4.4lb(2kg)", ("Sweet Rice", "4.4 lb", 1)),
        ("Choco Pie 6 Pack 5.93 OZ", ("Choco Pie 6 Pack, 5.93 oz", "", 1)),
        ("Ramen Cup 2.29 Oz (65g) 6 Cup", ("Ramen Cup", "2.29 oz", 6)),
        ("Vitamin Drink 3.38oz *10 Bottles", ("Vitamin Drink", "3.38 oz", 10)),
        # Milliliters mean that it's fluid ounces.
        ("Soy Milk 6.5oz(190ml)/24pk", ("Soy Milk", "6.42 fl oz", 24)),
        ("Rice Punch 4.4lbs(2l)", ("Rice Punch", "67.6 fl oz", 1)),
        # Each weighs 23 g, so that's what all of them weigh.
        ("Custard 9.73oz(23g) 12 Packs", ("Custard", "9.73 oz", 1)),
        ("Corn Tea 50 Tea Bags2.65 Oz (75g)", ("Corn Tea 50 Tea Bags", "2.65 oz", 1)),
        ("Rice Paddle", ("Rice Paddle", "", 1)),
    ],
)
def test_h_mart_names(name, parts):
    assert h_mart._split_name(name) == parts


def test_h_mart(site):
    def raw(number, price):
        offer = {"Price": price, "ListPrice": 5.99, "AvailableQuantity": 0}
        return {
            "productId": str(number),
            "productName": f"Kimchi {number} 16 Oz (453g)",
            "brand": "Jongga",
            "categories": ["/Kimchi & SideDish & Deli/Kimchi/", "/Kimchi & SideDish & Deli/"],
            "items": [{"sellers": [{"commertialOffer": offer}]}],
        }

    site[f"{h_mart.API}/category/tree/1"] = [
        {"id": number, "name": name} for number, name in enumerate([*h_mart.AISLES, "Gift Meat"])
    ]
    site[f"{h_mart.API}/products/search"] = [raw(1, 4.99), raw(2, 0)]
    assert h_mart.download().products == [
        Product(
            HM,
            "Kimchi 1",
            499,
            sku="1",
            brand="Jongga",
            size="16 oz",
            aisle="deli",
            regular_cents=599,
            in_stock=False,
        )
    ]


def test_wegmans(site):
    site[f"{wegmans.SITE}/api/stores"] = [{"storeNumber": 143, "name": "Wisconsin Ave"}]
    site[f"{wegmans.SITE}/sitemap_index.xml"] = (
        f"<loc>{wegmans.SITE}/sitemap-1.xml</loc><loc>{wegmans.SITE}/sitemap_recipes.xml</loc>"
    ).encode()
    site[f"{wegmans.SITE}/sitemap-1.xml"] = b"".join(
        f"<loc>{wegmans.SITE}/shop/product/{sku}-{name}</loc>".encode()
        for sku, name in [(1, "Milk-Whole"), (2, "Pork-Tenderloin"), (3, "Kale"), (4, "Lawn-Chair")]
    )
    milk = {
        "skuId": "1",
        "isSoldAtStore": True,
        "isAvailable": True,
        "productName": "Wegmans Organic Whole Milk",
        "webProductDescription": "Whole Milk",
        "consumerBrandName": "Wegmans",
        "packSize": "0.5 gallon",
        "category": [{"name": "Milk", "level": 2}, {"name": "Dairy", "level": 1}],
        "price_inStore": {"amount": 3.99},
        "price_inStoreLoyalty": {"amount": 3.5},
    }
    pork = milk | {
        "skuId": "2",
        "productName": "Pork Tenderloin",
        "webProductDescription": "Pork Tenderloin",
        "isSoldByWeight": True,
        "category": [],
        "price_inStore": {"amount": 8.09, "unitPrice": "$5.99/lb."},
        "price_inStoreLoyalty": {},
    }
    site[f"{wegmans.SITE}/api/products/143/1"] = milk
    site[f"{wegmans.SITE}/api/products/143/2"] = pork
    site[f"{wegmans.SITE}/api/products/143/4"] = lambda url: pytest.fail("not a grocery")

    found_milk, found_pork = wegmans.download("143").products
    assert found_milk == Product(
        WG,
        "Organic Whole Milk",
        350,
        sku="1",
        brand="Wegmans",
        size="0.5 gallon",
        aisle="dairy",
        regular_cents=399,
    )
    assert (found_pork.price_text(), found_pork.size, found_pork.aisle) == ("$5.99/lb", "", "")
    assert [p.sku for p in wegmans.download("143", known=["2"]).products] == ["2"]
    with pytest.raises(UpdateError, match="no Wegmans 9"):
        wegmans.download("9")


def test_harris_teeter(site, monkeypatch):
    monkeypatch.delenv("KROGER_CLIENT_ID", raising=False)
    with pytest.raises(UpdateError, match="free Kroger API key"):
        harris_teeter.download("20001")
    monkeypatch.setenv("KROGER_CLIENT_ID", "someone")
    monkeypatch.setenv("KROGER_CLIENT_SECRET", "something")
    site[f"{harris_teeter.API}/connect/oauth2/token"] = {"access_token": "token"}
    store = {"locationId": "09700123", "name": "Harris Teeter - Navy Yard"}
    site[f"{harris_teeter.API}/locations"] = {"data": [{"name": "Kroger - Elsewhere"}, store]}
    butter = {"price": {"regular": 4.99, "promo": 3.99}, "size": "16 oz", "soldBy": "UNIT"}
    site[f"{harris_teeter.API}/products"] = {
        "data": [
            {
                "productId": "1",
                "brand": "Harris Teeter",
                "description": "Harris Teeter™ Salted Butter",
                "items": [butter],
            },
            {"productId": "2", "description": "Not sold here", "items": [{"size": "1 ct"}]},
        ]
    }
    catalog = harris_teeter.download("20001")
    assert (catalog.title, catalog.location_id) == ("Harris Teeter, Navy Yard", "09700123")
    assert catalog.products == [
        Product(
            HT,
            "Salted Butter",
            399,
            sku="1",
            brand="Harris Teeter",
            size="16 oz",
            regular_cents=499,
        )
    ]
