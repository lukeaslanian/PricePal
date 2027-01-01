"""Whole Foods prices, from the store's own website."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date
from html import unescape
from typing import Any

from pricepal.catalog import Catalog
from pricepal.models import WF, Product, to_cents
from pricepal.sizes import PACK, measures, parse_size
from pricepal.sources.download import (
    WORKERS,
    Progress,
    UpdateError,
    fetch_json,
    fetch_text,
    no_progress,
)

WF_SITE = "https://www.wholefoodsmarket.com"
# Its categories, and what PricePal calls them. Drinks start out as coffee, and the ones that
# are ready to drink are moved later.
_AISLES = {
    "baby-child": "baby",
    "beauty": "health",
    "beverages": "coffee",
    "body-care": "health",
    "breads-rolls-bakery": "bakery",
    "dairy-eggs": "dairy",
    "desserts": "bakery",
    "floral": "home",
    "frozen-foods": "frozen",
    "household": "home",
    "lifestyle": "home",
    "meat": "meat",
    "pantry-essentials": "pantry",
    "pet": "pet",
    "prepared-foods": "deli",
    "produce": "produce",
    "seafood": "seafood",
    "snacks-chips-salsas-dips": "snacks",
    "supplements": "health",
    "wine-beer-spirits": "alcohol",
}

_PAGE = 60  # The most Whole Foods returns at once.
# Its usual order changes between requests, so ask for orders that mostly don't.
_ORDERS = ("brandaz", "priceasc", "pricedesc", "brandaz")
_ENOUGH = 0.98
_MIN_COMPLETE = 0.9


def _find_whole_foods(slug: str) -> tuple[str, str]:
    """Look up a store by the last part of its web address. Returns its ID and name."""
    if not re.fullmatch(r"[a-z0-9-]+", slug):
        raise UpdateError(
            f"{slug!r} isn't a Whole Foods store. Use the last part of its page address: "
            f"for {WF_SITE}/stores/hstreet, that's hstreet."
        )
    page = fetch_text(f"{WF_SITE}/stores/{slug}")
    codes = set(re.findall(r'"storeCode":"(\d+)"', page))
    name = re.search(r'aplf-detail-store-name">([^<]+)<', page)
    if len(codes) != 1 or not name:
        raise UpdateError(f"Couldn't find a Whole Foods store at {WF_SITE}/stores/{slug}")
    return codes.pop(), unescape(name[1]).strip()


def _whole_foods_product(raw: dict[str, Any], category: str = "") -> Product | None:
    if not raw.get("regularPrice"):  # Gift cards.
        return None

    def cents(key: str, multiple: str) -> int | None:
        # "2 for $7" arrives as a price of 7 and a multiple of 2.
        value = raw.get(key)
        return round(to_cents(str(value)) / (raw.get(multiple) or 1)) if value else None

    regular = to_cents(str(raw["regularPrice"]))
    sale = cents("salePrice", "saleMultiple")
    brand = raw.get("brand") or ""
    # Loose fruit, meat and fish have their aisle for a brand.
    aisle = _AISLES.get(category) or _AISLES.get(brand.lower(), "")
    if aisle == "coffee" and _MIXED_DRINK.search(raw["name"]):
        aisle = "drinks"
    return Product(
        store=WF,
        sku=raw["slug"].rsplit("-", 1)[-1],
        # Some names carry a sales pitch: "Yellow Rice, 8.8 OZ | non GMO, gluten free".
        name=" ".join(raw["name"].split(" | ")[0].split()),
        brand=brand,
        aisle=aisle,
        cents=sale or regular,
        regular_cents=regular if sale else None,
        prime_cents=cents("incrementalSalePrice", "primeMultiple"),
        sale_ends=(raw.get("saleEndDate") or "")[:10] if sale else "",
        per_lb=raw.get("uom") == "lb",
    )


_MIXED_DRINK = re.compile(r"\b(?:electrolytes?|energy|hydration|lemonade|protein)\b", re.IGNORECASE)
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


def _count(text: str) -> int:
    """How many the text says there are, or 0 if it doesn't say."""
    found = (int(each.amount) for each in measures(text.lower()) if each.unit in (PACK, "ct"))
    return next(found, 0)


def _may_be_multipack(product: Product) -> bool:
    """Spot drinks like "Sparkling Water, 12 FZ" at $5.49, which is the price of twelve cans."""
    size = parse_size(_SAYS_PACK.sub(" ", product.name))
    if not size or size[1] != "fl oz" or size[0] > 17:
        return False
    if _count(product.name) or _NOT_A_DRINK.search(product.name):
        return False
    pricey = (product.regular_cents or product.cents) >= 450 and _DRINK.search(product.name)
    return bool(pricey or _SAYS_PACK.search(product.name))


def _pack_count(slug: str, sku: str) -> int:
    """Read the pack size from a product's own page, or 1 if it doesn't say.

    The page gives it as a size option, "8 Fl Oz (Pack of 6)", or in one of the product's longer
    names, "Chocolate Milk Box, 6ct 8oz". Each is followed by the ID of the product it's about.
    """
    try:
        page = fetch_text(f"{WF_SITE}/product/{slug}")
    except UpdateError:
        return 1  # Worth knowing, but not worth failing the update over.
    for field in ("dimensionValue", "name", "veryShortName"):
        pattern = rf'"{field}":"([^"]*)","asin":"{re.escape(sku)}"'
        for text in re.findall(pattern, page, re.IGNORECASE):
            if count := _count(text):
                return count
    return 1


def download(
    slug: str, progress: Progress = no_progress, packs: Mapping[str, int] | None = None
) -> Catalog:
    """Fetch every product a store lists. ``packs`` has the pack sizes already looked up.

    Products can move between pages from one request to the next, so going through them once
    misses some. Each category is read again until nearly everything it promised has turned up.
    Products outside every category are then picked up from the full listing.
    """
    store_id, name = _find_whole_foods(slug)
    found: dict[str, dict[str, Any]] = {}
    categories: dict[str, str] = {}

    def page(category: str, offset: int, order: str) -> dict[str, Any]:
        return fetch_json(
            f"{WF_SITE}/api/products/category/{category}?leafCategory={category}"
            f"&store={store_id}&limit={_PAGE}&offset={offset}&sort={order}"
        )

    def passes(category: str, count: int) -> Iterator[int]:
        """Read a category repeatedly, yielding how many of its products have turned up."""
        seen: set[str] = set()
        for order in _ORDERS:
            offsets = range(0, count, _PAGE)
            for result in pool.map(lambda at, order=order: page(category, at, order), offsets):
                for raw in result["results"]:
                    found[raw["slug"]] = raw
                    categories.setdefault(raw["slug"], category)
                    seen.add(raw["slug"])
                progress(min(len(found), total), total)
            yield len(seen)

    try:
        facets = page("all-products", 0, _ORDERS[0])["facets"][0]["refinements"]
        counts = {facet["slug"]: facet["count"] for facet in facets}
        total = counts.pop("all-products")
        with ThreadPoolExecutor(WORKERS) as pool:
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
            product = _whole_foods_product(raw, categories[raw["slug"]])
            if product and _may_be_multipack(product):
                unclear.append((product, raw["slug"]))
            elif product:
                products.append(product)
    except (ArithmeticError, AttributeError, IndexError, KeyError, TypeError) as error:
        raise UpdateError("The Whole Foods site has changed format.") from error

    if not (products or unclear) or len(found) < total * _MIN_COMPLETE:
        raise UpdateError(f"Whole Foods lists {total:,} products but only {len(found):,} arrived.")

    def pack(item: tuple[Product, str]) -> Product:
        product, slug = item
        known = (packs or {}).get(product.sku)
        return replace(product, pack=known or _pack_count(slug, product.sku))

    with ThreadPoolExecutor(WORKERS) as pool:
        products += pool.map(pack, unclear)
    products.sort(key=lambda product: (product.name, product.sku))
    return Catalog(WF, slug, name, date.today().isoformat(), products)
