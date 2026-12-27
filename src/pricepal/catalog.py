"""Load the price catalogs that ship with PricePal, or ones you imported yourself."""

from __future__ import annotations

import csv
from collections import defaultdict
from collections.abc import Iterator
from datetime import date, timedelta
from importlib.resources import files
from pathlib import Path

from pricepal.models import TJ, WF, PricePoint, Product, to_cents

DATA = Path(str(files("pricepal") / "data"))
DEFAULT_TJ = DATA / "trader_joes.csv"
DEFAULT_WF = DATA / "whole_foods.csv"

# The locations tracked by traderjoesprices.com.
TJ_LOCATIONS = {
    "546": "NYC East Village",
    "701": "Chicago South Loop",
    "31": "Los Angeles",
    "452": "Austin Seaholm",
}
DEFAULT_TJ_LOCATION = "546"

TJ_FIELDS = [
    "sku",
    "item_title",
    "store_code",
    "retail_price",
    "first_seen",
    "last_seen",
    "in_stock",
]
WF_FIELDS = ["item_title", "retail_price", "regular_price", "prime_price", "per_lb", "as_of"]

# A product missing from the newest month of data is treated as discontinued.
STALE_AFTER = timedelta(days=30)


class CatalogError(Exception):
    """A catalog file is missing, unreadable or in the wrong format."""


def _rows(path: Path, fields: list[str]) -> Iterator[dict[str, str]]:
    try:
        with path.open(newline="", encoding="utf-8") as file:
            reader = csv.DictReader(file)
            missing = set(fields) - set(reader.fieldnames or [])
            if missing:
                raise CatalogError(
                    f"{path} is missing columns: {', '.join(sorted(missing))}. "
                    "Create catalogs with 'pricepal import-tj' or 'pricepal import-wf'."
                )
            yield from reader
    except (OSError, UnicodeDecodeError) as error:
        raise CatalogError(f"Could not read {path}: {error}") from error


def load_trader_joes(
    path: Path = DEFAULT_TJ, location: str = DEFAULT_TJ_LOCATION
) -> tuple[list[Product], str]:
    """Return the current products at one location, and the date of the newest price."""
    points: dict[str, list[PricePoint]] = defaultdict(list)
    latest: dict[str, dict[str, str]] = {}
    try:
        for row in _rows(path, TJ_FIELDS):
            if row["store_code"] != location:
                continue
            sku = row["sku"]
            points[sku].append(
                PricePoint(to_cents(row["retail_price"]), row["first_seen"], row["last_seen"])
            )
            if sku not in latest or row["last_seen"] >= latest[sku]["last_seen"]:
                latest[sku] = row
        if not latest:
            raise CatalogError(f"{path} has no prices for Trader Joe's location {location}")
        as_of = max(row["last_seen"] for row in latest.values())
        cutoff = (date.fromisoformat(as_of) - STALE_AFTER).isoformat()
    except (ArithmeticError, ValueError) as error:
        raise CatalogError(f"{path} contains an invalid price or date") from error

    products = []
    for sku, row in latest.items():
        if row["last_seen"] < cutoff:
            continue
        *earlier, current = sorted(points[sku], key=lambda point: point.last_seen)
        products.append(
            Product(
                store=TJ,
                sku=sku,
                name=row["item_title"],
                cents=current.cents,
                in_stock=row["in_stock"] != "0",
                history=tuple(earlier),
            )
        )
    return products, as_of


def load_whole_foods(path: Path = DEFAULT_WF) -> tuple[list[Product], str]:
    """Return every Whole Foods product, and the date the prices were captured."""
    products = []
    as_of = ""
    try:
        for row in _rows(path, WF_FIELDS):
            as_of = max(as_of, row["as_of"])
            products.append(
                Product(
                    store=WF,
                    name=row["item_title"],
                    cents=to_cents(row["retail_price"]),
                    regular_cents=to_cents(row["regular_price"]) if row["regular_price"] else None,
                    prime_cents=to_cents(row["prime_price"]) if row["prime_price"] else None,
                    per_lb=row["per_lb"] == "1",
                )
            )
    except ArithmeticError as error:
        raise CatalogError(f"{path} contains an invalid price") from error
    if not products:
        raise CatalogError(f"{path} has no products")
    return products, as_of
