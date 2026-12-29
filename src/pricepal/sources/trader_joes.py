"""Trader Joe's prices, published daily at https://github.com/spencerrego/tjsprices-data."""

from __future__ import annotations

import re

from pricepal.catalog import Catalog
from pricepal.models import TJ, Product, to_cents
from pricepal.sources.download import Progress, UpdateError, fetch_json, no_progress

TJ_DATA = "https://raw.githubusercontent.com/spencerrego/tjsprices-data/HEAD"


def stores() -> dict[str, tuple[str, str]]:
    """Return every store's name and address by its code."""
    try:
        return {
            store["code"]: (re.sub(r"\s*\(\d+\)$", "", store["name"]), store["address"])
            for store in fetch_json(f"{TJ_DATA}/stores.json")
        }
    except (KeyError, TypeError) as error:
        raise UpdateError("The Trader Joe's store list has changed format.") from error


def download(code: str, progress: Progress = no_progress) -> Catalog:
    known = stores()
    if code not in known:
        raise UpdateError(f"There's no Trader Joe's {code}. Find codes with 'pricepal stores'.")
    names = fetch_json(f"{TJ_DATA}/items.json")
    prices = fetch_json(f"{TJ_DATA}/stores/{code}.json")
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
    return Catalog(TJ, code, known[code][0], as_of, products)
