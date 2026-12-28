"""Download today's prices."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date
from html import unescape
from http.client import HTTPException
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from pricepal.catalog import Catalog
from pricepal.models import MULTIPACK, TJ, WF, Product, to_cents

# Daily prices for every Trader Joe's, published at https://github.com/spencerrego/tjsprices-data
TJ_DATA = "https://raw.githubusercontent.com/spencerrego/tjsprices-data/HEAD"
WF_SITE = "https://www.wholefoodsmarket.com"

_PAGE = 60  # The most Whole Foods returns at once.
_WORKERS = 4  # Few enough to be polite.
_MAX_PASSES = 4
_ENOUGH = 0.98
_MIN_COMPLETE = 0.9

Progress = Callable[[int, int], None]


class UpdateError(Exception):
    """Prices couldn't be downloaded. Existing catalogs are left as they were."""


def _fetch(url: str, attempts: int = 4) -> bytes:
    request = Request(url, headers={"User-Agent": "grocery-price-compare/1.0"})
    for attempt in range(attempts):
        try:
            with urlopen(request, timeout=30) as response:
                return response.read()
        except (OSError, HTTPException) as error:
            refused = isinstance(error, HTTPError) and error.code < 500 and error.code != 429
            if refused or attempt == attempts - 1:
                raise UpdateError(f"Couldn't download {url}: {error}") from error
            time.sleep(2**attempt)
    raise AssertionError("unreachable")


def _fetch_json(url: str) -> Any:
    try:
        return json.loads(_fetch(url))
    except ValueError as error:
        raise UpdateError(f"{url} didn't return the data PricePal expected.") from error


# --- Trader Joe's ----------------------------------------------------------------------------


def trader_joes_stores() -> dict[str, tuple[str, str]]:
    """Return every store's name and address by its code."""
    try:
        return {
            store["code"]: (re.sub(r"\s*\(\d+\)$", "", store["name"]), store["address"])
            for store in _fetch_json(f"{TJ_DATA}/stores.json")
        }
    except (KeyError, TypeError) as error:
        raise UpdateError("The Trader Joe's store list has changed format.") from error


def download_trader_joes(code: str) -> Catalog:
    stores = trader_joes_stores()
    if code not in stores:
        raise UpdateError(f"There's no Trader Joe's {code}. Find codes with 'pricepal stores'.")
    names = _fetch_json(f"{TJ_DATA}/items.json")
    prices = _fetch_json(f"{TJ_DATA}/stores/{code}.json")
    try:
        products = [
            Product(
                store=TJ,
                sku=sku,
                name=" ".join(names["items"][sku]["title"].split()),
                size=names["items"][sku]["size"] or "",
                cents=to_cents(str(price)),
                in_stock=bool(in_stock),
            )
            for sku, price, in_stock, *_ in prices["items"]
            # Prices of a cent or less are placeholders.
            if sku in names["items"] and price and price > 0.01
        ]
        as_of = prices["fetchedAt"][:10]
    except (ArithmeticError, KeyError, TypeError, ValueError) as error:
        raise UpdateError("The Trader Joe's prices have changed format.") from error
    if not products:
        raise UpdateError(f"No prices are listed for Trader Joe's {code}.")
    products.sort(key=lambda product: (product.name, product.sku))
    return Catalog(TJ, code, stores[code][0], as_of, products)


# --- Whole Foods -----------------------------------------------------------------------------


def _find_whole_foods(slug: str) -> tuple[str, str]:
    """Look up a store by the last part of its web address. Returns its ID and name."""
    if not re.fullmatch(r"[a-z0-9-]+", slug):
        raise UpdateError(
            f"{slug!r} isn't a Whole Foods store. Use the last part of its page address: "
            f"for {WF_SITE}/stores/hstreet, that's hstreet."
        )
    page = _fetch(f"{WF_SITE}/stores/{slug}").decode("utf-8", "replace")
    codes = set(re.findall(r'"storeCode":"(\d+)"', page))
    name = re.search(r'aplf-detail-store-name">([^<]+)<', page)
    if len(codes) != 1 or not name:
        raise UpdateError(f"Couldn't find a Whole Foods store at {WF_SITE}/stores/{slug}")
    return codes.pop(), unescape(name[1]).strip()


def _whole_foods_product(raw: dict[str, Any]) -> Product | None:
    if not raw.get("regularPrice"):  # Gift cards.
        return None

    def cents(key: str, multiple: str) -> int | None:
        # "2 for $7" arrives as a price of 7 and a multiple of 2.
        value = raw.get(key)
        return round(to_cents(str(value)) / (raw.get(multiple) or 1)) if value else None

    regular = to_cents(str(raw["regularPrice"]))
    sale = cents("salePrice", "saleMultiple")
    return Product(
        store=WF,
        sku=raw["slug"].rsplit("-", 1)[-1],
        # Some names carry a sales pitch: "Yellow Rice, 8.8 OZ | non GMO, gluten free".
        name=" ".join(raw["name"].split(" | ")[0].split()),
        brand=raw.get("brand") or "",
        cents=sale or regular,
        regular_cents=regular if sale else None,
        prime_cents=cents("incrementalSalePrice", "primeMultiple"),
        sale_ends=(raw.get("saleEndDate") or "")[:10] if sale else "",
        per_lb=raw.get("uom") == "lb",
    )


_DRINK = re.compile(
    r"\b(?:water|soda|seltzer|cola|tonic|sparkling|beer|ale|lager|ipa|pilsner|stout|cider"
    r"|kombucha|juice|lemonade|tea|coffee|milk|drink|spritz)\b",
    re.IGNORECASE,
)
_NOT_A_DRINK = re.compile(
    r"\b(?:ice cream|gelato|dessert|pops|popsicles|bars|vinegar|vinaigrette|shampoo|conditioner"
    r"|soap|wash|lotion|cleanser|cleaner|moisturizer|toner|oil|extract|hair|hand|face"
    r"|facial|body|mask|collagen|sgl|single)\b",
    re.IGNORECASE,
)
_SAYS_PACK = re.compile(r"\b(?:multipack|pack|duo)\b", re.IGNORECASE)
_COUNT = re.compile(rf"{MULTIPACK.pattern}|\b(\d+) ?-?(?:ct|count)\b", re.IGNORECASE)


def _may_be_multipack(product: Product) -> bool:
    """Spot drinks like "Sparkling Water, 12 FZ" at $5.49, which is the price of twelve cans."""
    size = product.amount
    if not size or size[1] != "fl oz" or size[0] > 17:
        return False
    if MULTIPACK.search(product.name) or _NOT_A_DRINK.search(product.name):
        return False
    pricey = (product.regular_cents or product.cents) >= 450 and _DRINK.search(product.name)
    return bool(pricey or _SAYS_PACK.search(product.name))


def _pack_count(slug: str, sku: str) -> int:
    """Read the pack size from a product's own page, or 1 if it doesn't say.

    The page gives it as a size option, "8 Fl Oz (Pack of 6)", or in one of the product's longer
    names, "Chocolate Milk Box, 6ct 8oz". Each is followed by the ID of the product it's about.
    """
    try:
        page = _fetch(f"{WF_SITE}/product/{slug}").decode("utf-8", "replace")
    except UpdateError:
        return 1  # Worth knowing, but not worth failing the update over.
    for field in ("dimensionValue", "name", "veryShortName"):
        pattern = rf'"{field}":"([^"]*)","asin":"{re.escape(sku)}"'
        for text in re.findall(pattern, page, re.IGNORECASE):
            if found := _COUNT.search(text):
                return max(1, int(found[1] or found[2] or found[3]))
    return 1


def download_whole_foods(slug: str, progress: Progress = lambda done, total: None) -> Catalog:
    """Fetch every product a store lists.

    The site shuffles products between requests, so going through its pages once misses some.
    Each category is read again until nearly everything it promised has turned up. Products
    outside every category are then picked up from the full listing.
    """
    store_id, name = _find_whole_foods(slug)
    found: dict[str, dict[str, Any]] = {}

    def page(category: str, offset: int) -> dict[str, Any]:
        return _fetch_json(
            f"{WF_SITE}/api/products/category/{category}"
            f"?leafCategory={category}&store={store_id}&limit={_PAGE}&offset={offset}"
        )

    def passes(category: str, count: int) -> Iterator[int]:
        """Read a category repeatedly, yielding how many of its products have turned up."""
        seen: set[str] = set()
        for _ in range(_MAX_PASSES):
            for result in pool.map(lambda at: page(category, at), range(0, count, _PAGE)):
                for raw in result["results"]:
                    found[raw["slug"]] = raw
                    seen.add(raw["slug"])
                progress(min(len(found), total), total)
            yield len(seen)

    try:
        facets = page("all-products", 0)["facets"][0]["refinements"]
        counts = {facet["slug"]: facet["count"] for facet in facets}
        total = counts.pop("all-products")
        with ThreadPoolExecutor(_WORKERS) as pool:
            for category, count in counts.items():
                for seen in passes(category, count):
                    if seen >= count * _ENOUGH:
                        break
            # The full listing only goes 10,000 products deep.
            for _ in passes("all-products", min(total, 10_000)):
                if len(found) >= total * _ENOUGH:
                    break
        products = []
        unclear: list[tuple[Product, str]] = []
        for raw in found.values():
            product = _whole_foods_product(raw)
            if product and _may_be_multipack(product):
                unclear.append((product, raw["slug"]))
            elif product:
                products.append(product)
    except (ArithmeticError, AttributeError, IndexError, KeyError, TypeError) as error:
        raise UpdateError("The Whole Foods site has changed format.") from error

    if not (products or unclear) or len(found) < total * _MIN_COMPLETE:
        raise UpdateError(f"Whole Foods lists {total:,} products but only {len(found):,} arrived.")
    with ThreadPoolExecutor(_WORKERS) as pool:
        packs = pool.map(lambda item: _pack_count(item[1], item[0].sku), unclear)
        products += [replace(item[0], pack=n) for item, n in zip(unclear, packs, strict=True)]
    products.sort(key=lambda product: (product.name, product.sku))
    return Catalog(WF, slug, name, date.today().isoformat(), products)
