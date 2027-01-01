"""Lidl prices, from the grocery aisles of lidl.com."""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from html import unescape
from string import capwords
from typing import Any

from pricepal.catalog import Catalog
from pricepal.models import LD, Product, to_cents
from pricepal.sources.download import WORKERS, Progress, UpdateError, fetch_text, no_progress

SITE = "https://www.lidl.com"
# Its aisles, and what PricePal calls them.
AISLES = {
    "alcohol/h10096268": "alcohol",
    "baby-kids/h10096283": "baby",
    "bakery/h10096086": "bakery",
    "cereal-spreads/h10096153": "pantry",
    "cheese-dairy-eggs/h10095761": "dairy",
    "coffee-tea-cocoa/h10071683": "coffee",
    "drinks/h10071022": "drinks",
    "fish-seafood/h10071050": "seafood",
    "frozen-food-frozen-food/h10071049": "frozen",
    "fruit-vegetables/h10071012": "produce",
    "health-beauty/h10096275": "health",
    "household/h10096287": "home",
    "meat-poultry/h10095752": "meat",
    "oils-condiments-seasonings/h10096110": "pantry",
    "pantry-staples/h10096095": "pantry",
    "pet-food/h10071025": "pet",
    "ready-meals/h10071020": "deli",
    "snacks-candy/h10096205": "snacks",
}

_PAGE = 48
_MOST_PAGES = 60
_SAYS_LITTLE = re.compile(
    r"\b(?:classic|diet|family|grain|large|mini|multi|original|pack|party|size|sugar|zero)\b",
    re.IGNORECASE,
)
_TRADEMARK = re.compile(r"^([^®™]+)[®™]")
# A few names start with one of Lidl's own brands without saying that it's the brand.
_OWN = re.compile(r"(?:Cien|Milbona|Solevita)(?= )")
_TILE = re.compile(r'data-grid-data="([^"]*)"')
# The prices shown to someone who hasn't picked a store are this one's.
WEBSITE = "1001"
# The numbers of a city's stores are in the data its page loads, such as /s/en-US/stores/washington.
_NAMES = {WEBSITE: "website prices", "1542": "14th St NW"}


def _clean(text: str) -> str:
    return " ".join(re.sub("[®™]", "", text).split())


def _price(raw: dict[str, Any], store: str) -> dict[str, Any]:
    """Each product lists every price it's sold for, and which stores charge which."""
    if store == WEBSITE:
        return raw.get("price") or {}
    region = raw["regionsV2"].get(store)
    prices = raw["regionsPrices"].get(region["regionPriceId"]) if region else None
    return (prices or {}).get("currentPrice") or {}


def _product(raw: dict[str, Any], aisle: str, store: str) -> Product | None:
    price = _price(raw, store)
    if not price.get("price"):
        return None
    name = _clean(raw["keyfacts"]["title"]).strip(" /,-")
    full = _clean(raw["fullTitle"])
    # The full title is the brand followed by the title: "MILBONA Milbona whole milk".
    brand = capwords(full.removesuffix(name)) if full.endswith(name) else ""
    if not brand and (marked := _TRADEMARK.search(raw["keyfacts"]["title"])):
        brand = marked[1]
    if not brand and (own := _OWN.match(name)):
        brand = own[0]
    rest = name[len(brand) + 1 :]
    # "Milbona whole milk" is whole milk, but "Cheerios family size" needs its brand.
    if name.lower().startswith(f"{brand.lower()} ") and _SAYS_LITTLE.sub("", rest).strip(" ,-"):
        name = rest
    size = _clean((price.get("packaging") or {}).get("text") or "").rstrip(".")
    size = re.sub(r" Pieces?$", " ct", size)
    rate = _clean((price.get("basePrice") or {}).get("text") or "")
    cents = to_cents(str(price["price"]))
    was = to_cents(str(price.get("oldPrice") or 0))
    return Product(
        store=LD,
        sku=str(raw["productId"]),
        name=name[:1].upper() + name[1:],
        brand=brand,
        size=size,
        aisle=aisle,
        cents=cents,
        regular_cents=was if was > cents else None,
        per_lb=not size and rate.endswith("per lb."),
    )


def download(store: str = WEBSITE, progress: Progress = no_progress) -> Catalog:
    if not store.isdecimal():
        raise UpdateError(f"{store!r} isn't a Lidl store number, such as 1449.")
    found: dict[str, tuple[dict[str, Any], str]] = {}

    def read(aisle: str) -> list[dict[str, Any]]:
        """Read an aisle until its pages run out.

        It says how long it is, but overstates it, and pages before the last can be short.
        """
        tiles: list[dict[str, Any]] = []
        for number in range(_MOST_PAGES):
            text = fetch_text(f"{SITE}/h/{aisle}?offset={number * _PAGE}")
            page = [json.loads(unescape(tile)) for tile in _TILE.findall(text)]
            if not page:
                break
            tiles += page
        return tiles

    try:
        with ThreadPoolExecutor(WORKERS) as pool:
            for done, (aisle, tiles) in enumerate(
                zip(AISLES, pool.map(read, AISLES), strict=True), 1
            ):
                if not tiles:
                    raise UpdateError(f"Lidl's {aisle.split('/')[0]} aisle came back empty.")
                found.update({str(tile["productId"]): (tile, AISLES[aisle]) for tile in tiles})
                progress(done, len(AISLES))
        products = [
            product for raw, aisle in found.values() if (product := _product(raw, aisle, store))
        ]
    except (ArithmeticError, AttributeError, KeyError, TypeError, ValueError) as error:
        raise UpdateError("The Lidl site has changed format.") from error
    if not products:
        raise UpdateError(f"There's no Lidl store {store}.")
    products.sort(key=lambda product: (product.name, product.sku))
    location = _NAMES.get(store, f"store {store}")
    return Catalog(LD, store, location, date.today().isoformat(), products)
