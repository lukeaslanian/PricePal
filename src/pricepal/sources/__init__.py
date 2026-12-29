"""Where each store's prices come from."""

from __future__ import annotations

from datetime import date

from pricepal.catalog import Catalog
from pricepal.models import HM, HT, LD, TJ, WF, WG
from pricepal.sources import (
    h_mart,
    harris_teeter,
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
# Locations to use until others are chosen. All but Lidl's and H Mart's are in Washington, DC.
DEFAULTS = {TJ: "621", WF: "hstreet", LD: lidl.DEFAULT_STORE, WG: "143", HT: "20001", HM: "online"}

_SUNDAY = 6


def needs_key(store: str) -> bool:
    """Whether a store's prices need an API key that hasn't been set."""
    return store == HT and not harris_teeter.has_key()


def download(
    store: str, location: str, old: Catalog | None = None, progress: Progress = no_progress
) -> Catalog:
    if store == WG and old and old.location_id == location and date.today().weekday() != _SUNDAY:
        # Wegmans answers for one product at a time, so ask only about those it's known to
        # sell, and look for new ones on Sundays.
        return wegmans.download(location, progress, [product.sku for product in old.products])
    return _DOWNLOADS[store](location, progress)
