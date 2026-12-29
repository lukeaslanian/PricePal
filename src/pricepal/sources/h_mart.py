"""H Mart prices, from its online shop. Shelf prices in the stores can differ."""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Any

from pricepal.catalog import Catalog
from pricepal.models import HM, Product, to_cents
from pricepal.sources.download import Progress, UpdateError, fetch_json, no_progress

API = "https://www.hmart.com/api/catalog_system/pub"
# Everything but gifts, books, music and regional promotions, which repeat other products.
AISLES = {
    "Baby & Kids",
    "Beverage & Coffee & Tea & Honey",
    "Dairy & Egg",
    "Flour & Baking",
    "Household & Home",
    "Instant & Quick Food",
    "Kimchi & SideDish & Deli",
    "Meat",
    "Oil & Seasoning & Canned Food",
    "Paste & Marinade & Sauce",
    "Produce",
    "Ramen & Noodle",
    "Rice & Grain",
    "Seafood",
    "Seaweed & Dried Produce",
    "Snacks & Candy & Nuts",
}

_PAGE = 50
_DEEPEST = 2500  # The shop won't list further into one aisle than this.


# Names end with a size in both systems, then often a count: "Ramen 4.23 Oz (120g) 5 Packs".
_SIZE = re.compile(r"\b(\d+(?:\.\d+)?) ?(fl\.? ?oz|oz|lbs?)\b\.?(?: ?\([^)]*\))?", re.IGNORECASE)
_COUNT = re.compile(r"^ ?(?:x ?)?(\d+) ?-?(?:packs?|pk|ea|bags?|cans?|bottles?)\b", re.IGNORECASE)
_ANY_COUNT = re.compile(r"\b\d+ ?-?(?:packs?|pk)\b", re.IGNORECASE)


def _split_name(text: str) -> tuple[str, str, int]:
    """Separate a product's name, size and number of packs."""
    text = " ".join(text.split())
    found = _SIZE.search(text)
    if not found or not found.start():
        return text, "", 1
    name, rest = text[: found.start()].strip(" ,"), text[found.end() :]
    size = f"{found[1]} {'fl oz' if found[2][0] in 'fF' else found[2].lower()}"
    if count := _COUNT.search(rest):
        name, pack = f"{name}{rest[count.end() :]}", int(count[1])
    elif _ANY_COUNT.search(name):
        # "Choco Pie 6 Pack 5.93 Oz" could mean one or all six, so leave the name to say it.
        return f"{name}, {size}{rest}", "", 1
    else:
        name, pack = f"{name}{rest}", 1
    return name, size, max(1, pack)


def _product(raw: dict[str, Any]) -> Product | None:
    item = raw["items"][0]
    offer = item["sellers"][0]["commertialOffer"]
    if not offer["Price"]:  # Not sold right now.
        return None
    cents, regular = to_cents(str(offer["Price"])), to_cents(str(offer["ListPrice"]))
    name, size, pack = _split_name(raw["productName"])
    return Product(
        store=HM,
        sku=str(raw["productId"]),
        name=name,
        brand=raw.get("brand") or "",
        size=size,
        pack=pack,
        cents=cents,
        regular_cents=regular if regular > cents else None,
        in_stock=offer["AvailableQuantity"] > 0,
    )


def download(location: str = "", progress: Progress = no_progress) -> Catalog:
    found: dict[str, Product] = {}

    def aisle(number: int) -> list[Product | None]:
        products: list[Product | None] = []
        for start in range(0, _DEEPEST, _PAGE):
            page = fetch_json(
                f"{API}/products/search?fq=C:/{number}/&_from={start}&_to={start + _PAGE - 1}"
            )
            products += map(_product, page)
            if len(page) < _PAGE:
                break
        return products

    try:
        aisles = [
            each["id"] for each in fetch_json(f"{API}/category/tree/1") if each["name"] in AISLES
        ]
        with ThreadPoolExecutor(2) as pool:
            for done, products in enumerate(pool.map(aisle, aisles), 1):
                found.update({product.sku: product for product in products if product})
                progress(done, len(aisles))
    except (ArithmeticError, IndexError, KeyError, TypeError) as error:
        raise UpdateError("The H Mart shop has changed format.") from error
    if len(aisles) < len(AISLES) / 2 or not found:
        raise UpdateError("The H Mart shop's aisles have changed.")
    products = sorted(found.values(), key=lambda product: (product.name, product.sku))
    return Catalog(HM, "online", "online shop", date.today().isoformat(), products)
