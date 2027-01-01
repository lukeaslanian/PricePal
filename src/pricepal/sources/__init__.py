"""Where each store's prices come from."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

from pricepal.catalog import Catalog
from pricepal.models import HM, HT, LD, TJ, WF, WG
from pricepal.sources import (
    h_mart,
    harris_teeter,
    labels,
    lidl,
    trader_joes,
    wegmans,
    whole_foods,
)
from pricepal.sources.download import Progress, UpdateError, no_progress

__all__ = ["DEFAULTS", "UpdateError", "download", "needs_key"]

_DOWNLOADS = {
    TJ: trader_joes.download,
    WF: whole_foods.download,
    LD: lidl.download,
    WG: wegmans.download,
    HT: harris_teeter.download,
    HM: h_mart.download,
}
# Locations to use until others are chosen. All but H Mart's online shop are in Washington, DC, and
# the web app and the README say so.
DEFAULTS = {TJ: "621", WF: "hstreet", LD: "1542", WG: "143", HT: "20001", HM: "online"}

_SUNDAY = 6


def needs_key(store: str) -> bool:
    """Whether a store's prices need an API key that hasn't been set."""
    return store == HT and not harris_teeter.has_key()


def download(
    store: str, location: str, old: Catalog | None = None, progress: Progress = no_progress
) -> Catalog:
    if old and old.location_id != location:
        old = None
    new = _download(store, location, old, progress)
    return replace(new, products=labels.clean(new.products, old.products if old else []))


def _download(store: str, location: str, old: Catalog | None, progress: Progress) -> Catalog:
    # Some things take a request for each product, and rarely change, so look for them on Sundays.
    if old and date.today().weekday() != _SUNDAY:
        if store == WG:  # Which products it sells.
            return wegmans.download(location, progress, [product.sku for product in old.products])
        if store == WF:  # How many cans are in a pack.
            packs = {product.sku: product.pack for product in old.products}
            return whole_foods.download(location, progress, packs)
    return _DOWNLOADS[store](location, progress)
