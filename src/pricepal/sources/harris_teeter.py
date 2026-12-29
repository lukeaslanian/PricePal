"""Harris Teeter prices for everyday items, from the official Kroger API.

Kroger owns Harris Teeter. Its API needs a free key from https://developer.kroger.com, read from
the KROGER_CLIENT_ID and KROGER_CLIENT_SECRET environment variables.
"""

from __future__ import annotations

import os
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request

from pricepal.catalog import Catalog
from pricepal.models import HT, Product, to_cents
from pricepal.sources.download import WORKERS, Progress, UpdateError, fetch_json, no_progress
from pricepal.sources.everyday import EVERYDAY

API = "https://api.kroger.com/v1"
_PER_ITEM = 50  # The most Kroger returns at once.


def has_key() -> bool:
    return bool(os.environ.get("KROGER_CLIENT_ID") and os.environ.get("KROGER_CLIENT_SECRET"))


def _sign_in() -> str:
    if not has_key():
        raise UpdateError(
            "Harris Teeter prices need a free Kroger API key. Get one at "
            "https://developer.kroger.com, then set KROGER_CLIENT_ID and KROGER_CLIENT_SECRET."
        )
    pair = f"{os.environ['KROGER_CLIENT_ID']}:{os.environ['KROGER_CLIENT_SECRET']}"
    url = f"{API}/connect/oauth2/token"
    request = Request(
        url,
        data=urlencode({"grant_type": "client_credentials", "scope": "product.compact"}).encode(),
        headers={"Authorization": f"Basic {b64encode(pair.encode()).decode()}"},
    )
    return fetch_json(url, request)["access_token"]


def _product(raw: dict[str, Any]) -> Product | None:
    item = raw["items"][0]
    price = item.get("price") or {}
    if not price.get("regular"):  # Not sold at this store.
        return None
    regular = to_cents(str(price["regular"]))
    sale = to_cents(str(price.get("promo") or 0))
    on_sale = 0 < sale < regular
    brand = raw.get("brand") or ""
    name = " ".join(raw["description"].replace("®", "").replace("™", "").split())
    by_weight = item.get("soldBy") == "WEIGHT"
    return Product(
        store=HT,
        sku=str(raw["productId"]),
        name=name[len(brand) + 1 :] if name.lower().startswith(f"{brand.lower()} ") else name,
        brand=brand,
        size="" if by_weight else item.get("size") or "",
        cents=sale if on_sale else regular,
        regular_cents=regular if on_sale else None,
        per_lb=by_weight,
        in_stock=(item.get("inventory") or {}).get("stockLevel") != "TEMPORARILY_OUT_OF_STOCK",
    )


def download(place: str, progress: Progress = no_progress) -> Catalog:
    """Download a store's prices, given its location ID or a ZIP code near it."""

    def ask(path: str, **query: str | int) -> Any:
        url = f"{API}/{path}" + (f"?{urlencode(query)}" if query else "")
        return fetch_json(url, Request(url, headers={"Authorization": f"Bearer {token}"}))["data"]

    try:
        token = _sign_in()
        if len(place) == 5 and place.isdecimal():
            near = ask(
                "locations",
                **{"filter.zipCode.near": place, "filter.radiusInMiles": 25, "filter.limit": 200},
            )
            store = next((each for each in near if "harris teeter" in each["name"].lower()), None)
            if not store:
                raise UpdateError(f"There's no Harris Teeter within 25 miles of {place}.")
        else:
            store = ask(f"locations/{place}")

        def look_up(term: str) -> list[Product | None]:
            query = {
                "filter.term": term,
                "filter.locationId": store["locationId"],
                "filter.limit": _PER_ITEM,
            }
            return [_product(raw) for raw in ask("products", **query)]

        found: dict[str, Product] = {}
        with ThreadPoolExecutor(WORKERS) as pool:
            for done, products in enumerate(pool.map(look_up, EVERYDAY), 1):
                found.update({product.sku: product for product in products if product})
                progress(done, len(EVERYDAY))
    except (ArithmeticError, AttributeError, IndexError, KeyError, TypeError) as error:
        raise UpdateError("The Kroger API has changed format.") from error
    if not found:
        raise UpdateError(f"No prices are listed for {store['name']}.")
    products = sorted(found.values(), key=lambda product: (product.name, product.sku))
    location = store["name"].split(" - ")[-1].strip()
    return Catalog(HT, store["locationId"], location, date.today().isoformat(), products)
