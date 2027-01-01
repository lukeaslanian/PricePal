"""Wegmans prices for everyday items at one store.

Wegmans documents the price lookup used here at https://www.wegmans.com/llms.txt. It answers for
one product at a time, so this looks up common groceries rather than everything on the shelves.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Any

from pricepal.catalog import Catalog
from pricepal.models import WG, Product, to_cents
from pricepal.search import SearchIndex
from pricepal.sources.download import (
    WORKERS,
    Missing,
    Progress,
    UpdateError,
    fetch_json,
    fetch_text,
    no_progress,
)
from pricepal.sources.everyday import EVERYDAY

SITE = "https://www.wegmans.com"

_PER_ITEM = 12
_SITEMAP = re.compile(r"<loc>([^<]+/sitemap-\d+\.xml)</loc>")
_PER_LB = re.compile(r"\$([\d.]+)/lb")
_PRODUCT = re.compile(r"/shop/product/(\d+)-([^<]+)</loc>")
# Its departments, and the shelves in them that hold something else.
_AISLES = {
    "Bakery": "bakery",
    "Cheese": "dairy",
    "Cheese/Feta, Olives and Antipasti/Olives, Pesto, & Mediterranean Add Ons": "deli",
    "Dairy": "dairy",
    "Dairy/Biscuits & Pie Crusts/Yeast": "pantry",
    "Dairy/Dressings & Condiments": "pantry",
    "Dairy/Hot Dogs & Cold Cuts": "meat",
    "Dairy/Milk, Juice and Refrigerated Beverage/Juice": "drinks",
    "Dairy/Milk, Juice and Refrigerated Beverage/Kombucha & Wellness Shots": "drinks",
    "Dairy/Milk, Juice and Refrigerated Beverage/Tea & Lemonades": "drinks",
    "Dairy/Pickles & Fermented Foods": "deli",
    "Dairy/Plant Based Protein": "deli",
    "Dairy/Refrigerated Bars": "snacks",
    "Dairy/Refrigerated Pasta & Entrees": "deli",
    "Frozen": "frozen",
    "Grocery": "pantry",
    "Grocery/Beverages": "drinks",
    "Grocery/Beverages/Coffee & Creamers": "coffee",
    "Grocery/Beverages/Tea": "coffee",
    "Grocery/Candy": "snacks",
    "Grocery/Chips & Snack Foods": "snacks",
    "Grocery/Pet": "pet",
    "Grocery/Protein & Snack Bars": "snacks",
    "Meat": "meat",
    "More Departments": "home",
    "More Departments/Baby & Toddler": "baby",
    "More Departments/Bulk Foods": "snacks",
    "More Departments/Deli": "deli",
    "More Departments/Health and Wellness": "health",
    "More Departments/Personal Care and Makeup": "health",
    "Prepared Foods": "deli",
    "Produce & Floral": "produce",
    "Produce & Floral/Juice & Ciders": "drinks",
    "Seafood": "seafood",
    "Wine, Beer & Spirits": "alcohol",
}


def _everyday_items() -> list[str]:
    """Pick the products whose names best match each everyday item, from the public sitemap."""
    maps = _SITEMAP.findall(fetch_text(f"{SITE}/sitemap_index.xml"))
    with ThreadPoolExecutor(WORKERS) as pool:
        names = dict(pair for page in pool.map(fetch_text, maps) for pair in _PRODUCT.findall(page))
    index = SearchIndex(
        [Product(WG, slug.replace("-", " "), 0, sku=sku) for sku, slug in sorted(names.items())]
    )
    return sorted({p.sku for term in EVERYDAY for p in index.search(term, limit=_PER_ITEM)})


def _aisle(raw: dict[str, Any]) -> str:
    """Find the closest shelf that's known, such as Grocery/Beverages/Tea or else Grocery."""
    shelves = sorted(raw.get("category") or [], key=lambda shelf: shelf["level"])
    names = [shelf["name"] for shelf in shelves]
    paths = ("/".join(names[:end]) for end in range(len(names), 0, -1))
    return next((_AISLES[path] for path in paths if path in _AISLES), "")


def _product(raw: dict[str, Any]) -> Product | None:
    by_weight = bool(raw.get("isSoldByWeight"))

    def cents(kind: str) -> int:
        price = raw.get(kind) or {}
        if not by_weight:
            return to_cents(str(price.get("amount") or 0))
        # The amount is for a typical piece, and the unit price is "$5.99/lb."
        per_lb = _PER_LB.match(price.get("unitPrice") or "")
        return to_cents(per_lb[1]) if per_lb else 0

    regular, member = cents("price_inStore"), cents("price_inStoreLoyalty")
    if not raw.get("isSoldAtStore") or not regular:
        return None
    # A Shoppers Club card is free, so its prices count as the sale price.
    on_sale = 0 < member < regular
    organic = "organic" in raw["productName"].lower()
    name = " ".join(raw["webProductDescription"].split())
    return Product(
        store=WG,
        sku=str(raw["skuId"]),
        # The short name leaves out "Organic", which matters.
        name=f"Organic {name}" if organic and "organic" not in name.lower() else name,
        brand=raw.get("consumerBrandName") or "",
        size="" if by_weight else raw.get("packSize") or "",
        aisle=_aisle(raw),
        cents=member if on_sale else regular,
        regular_cents=regular if on_sale else None,
        per_lb=by_weight,
        in_stock=bool(raw.get("isAvailable")),
    )


def download(store: str, progress: Progress = no_progress, known: Collection[str] = ()) -> Catalog:
    """Look up everyday items, or only the ``known`` products when they're given."""
    names = {
        str(each["storeNumber"]): each["name"].strip() for each in fetch_json(f"{SITE}/api/stores")
    }
    if store not in names:
        raise UpdateError(f"There's no Wegmans {store}. {SITE}/api/stores lists their numbers.")
    skus = sorted(known) or _everyday_items()

    def look_up(sku: str) -> Product | None:
        try:
            return _product(fetch_json(f"{SITE}/api/products/{store}/{sku}"))
        except Missing:
            return None

    products = []
    try:
        with ThreadPoolExecutor(WORKERS) as pool:
            for done, product in enumerate(pool.map(look_up, skus), 1):
                if product:
                    products.append(product)
                progress(done, len(skus))
    except (ArithmeticError, AttributeError, KeyError, TypeError) as error:
        raise UpdateError("The Wegmans price lookup has changed format.") from error
    if not products:
        raise UpdateError(f"No prices are listed for Wegmans {names[store]}.")
    products.sort(key=lambda product: (product.name, product.sku))
    return Catalog(WG, store, names[store], date.today().isoformat(), products)
