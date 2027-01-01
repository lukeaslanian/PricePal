"""H Mart prices, from its online shop. Shelf prices in the stores can differ."""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Any

from pricepal.catalog import Catalog
from pricepal.models import HM, Product, to_cents
from pricepal.sizes import parse_size, same_size
from pricepal.sources.download import Progress, UpdateError, fetch_json, no_progress

API = "https://www.hmart.com/api/catalog_system/pub"
# Its aisles, and the shelves in them that hold something else. Gifts, books, music and regional
# promotions are left out, because they repeat other products.
AISLES = {
    "Baby & Kids": "baby",
    "Baby & Kids/Baby & Kids Food": "snacks",
    "Beverage & Coffee & Tea & Honey": "drinks",
    "Beverage & Coffee & Tea & Honey/Coffee": "coffee",
    "Beverage & Coffee & Tea & Honey/Honey": "pantry",
    "Beverage & Coffee & Tea & Honey/Soy Milk & Packaged Milk": "dairy",
    "Beverage & Coffee & Tea & Honey/Tea": "coffee",
    "Dairy & Egg": "dairy",
    "Flour & Baking": "pantry",
    "Household & Home": "home",
    "Instant & Quick Food": "deli",
    "Instant & Quick Food/Tteokbokki & Dumpling & Katsu": "frozen",
    "Kimchi & SideDish & Deli": "deli",
    "Kimchi & SideDish & Deli/Ham & Sausage": "meat",
    "Meat": "meat",
    "Oil & Seasoning & Canned Food": "pantry",
    "Paste & Marinade & Sauce": "pantry",
    "Produce": "produce",
    "Ramen & Noodle": "pantry",
    "Rice & Grain": "pantry",
    "Seafood": "seafood",
    "Seaweed & Dried Produce": "pantry",
    "Snacks & Candy & Nuts": "snacks",
    "Snacks & Candy & Nuts/Bread & Dessert": "bakery",
    "Snacks & Candy & Nuts/Ice Cream": "frozen",
}

_PAGE = 50
_DEEPEST = 2500  # The shop won't list further into one aisle than this.
_FEWEST_AISLES = 8


# Names end with a size in both systems, then often a count: "Ramen 4.23 Oz (120g) 5 Packs".
_SIZE = re.compile(
    r"(?<![\d.])(\d+(?:\.\d+)?) ?(fl\.? ?oz|oz|lbs?)\b\.?(?: ?\(([^)]*)\))?", re.IGNORECASE
)
_COUNT = re.compile(
    r"^ ?(?:[x*] ?(?P<times>\d+) ?[a-z]+"
    r"|(?:/ ?)?(?P<many>\d+) ?-?(?:packs?|pk|ea|bars|bottles?|cans?|cones|cups?|pouches))\b",
    re.IGNORECASE,
)
_ANY_COUNT = re.compile(r"\b\d+ ?-?(?:packs?|pk)\b", re.IGNORECASE)
_UNKNOWN = (0.0, "")


def _split_name(text: str) -> tuple[str, str, int]:
    """Separate a product's name, size and number of packs."""
    text = " ".join(text.split())
    found = _SIZE.search(text)
    if not found or not found.start():
        return text, "", 1
    name, rest = text[: found.start()].strip(" ,"), text[found.end() :]
    size = f"{found[1]} {'fl oz' if found[2][0] in 'fF' else found[2].lower()}"
    amount, unit = parse_size(size) or _UNKNOWN
    metric, metric_unit = parse_size(found[3] or "") or _UNKNOWN
    if unit == "oz" and metric_unit == "fl oz" and same_size(amount, metric):
        size = f"{metric:.3g} fl oz"  # "Tea 17 oz (500ml)" means fluid ounces.
    if count := _COUNT.search(rest):
        name, pack = f"{name}{rest[count.end() :]}", int(count["times"] or count["many"])
        if pack > 1 and same_size(amount, metric * pack):
            pack = 1  # "Custard 9.73 oz (23g) 12 Packs" weighs 9.73 oz in all.
    elif _ANY_COUNT.search(name):
        # "Choco Pie 6 Pack 5.93 Oz" could mean one or all six, so leave the name to say it.
        return f"{name}, {size}{rest}", "", 1
    else:
        name, pack = f"{name}{rest}", 1
    return name, size, max(1, pack)


def _aisle(raw: dict[str, Any]) -> str:
    # The shelf comes before the aisle it's in: "/Produce/Fruit/", then "/Produce/".
    shelves = (shelf.strip("/") for shelf in raw.get("categories") or [])
    return next((AISLES[shelf] for shelf in shelves if shelf in AISLES), "")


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
        aisle=_aisle(raw),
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
    if len(aisles) < _FEWEST_AISLES or not found:
        raise UpdateError("The H Mart shop's aisles have changed.")
    products = sorted(found.values(), key=lambda product: (product.name, product.sku))
    return Catalog(HM, "online", "online shop", date.today().isoformat(), products)
