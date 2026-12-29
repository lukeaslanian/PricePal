"""Price catalogs: one store's products on one day."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace
from datetime import date
from importlib.resources import files
from pathlib import Path

from platformdirs import user_data_path

from pricepal.history import History
from pricepal.models import STORE_NAMES, Product

BUNDLED = Path(str(files("pricepal") / "data"))
# Where "pricepal update" puts newer prices, and where the basket lives.
USER_DATA = user_data_path("pricepal", appauthor=False)


class CatalogError(Exception):
    """A catalog is missing, unreadable or in the wrong format."""


@dataclass(frozen=True)
class Catalog:
    store: str  # One of STORE_NAMES
    location_id: str
    location: str
    as_of: str  # YYYY-MM-DD
    products: list[Product]

    @property
    def title(self) -> str:
        return f"{STORE_NAMES[self.store]}, {self.location}"

    def save(self, folder: Path) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{self.store.lower()}.json"
        header = {
            "store": self.store,
            "location_id": self.location_id,
            "location": self.location,
            "as_of": self.as_of,
        }
        # One product per line keeps the bundled files reviewable in Git.
        lines = ",\n".join(
            json.dumps({k: v for k, v in p.to_dict().items() if k != "store"}, ensure_ascii=False)
            for p in self.products
        )
        text = f'{json.dumps(header, ensure_ascii=False)[:-1]}, "products": [\n{lines}\n]}}\n'
        temporary = path.with_suffix(".tmp")
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, path)
        return path

    @classmethod
    def load(cls, path: Path) -> Catalog:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            products = [Product.from_dict({**p, "store": data["store"]}) for p in data["products"]]
            date.fromisoformat(data["as_of"])
            catalog = cls(
                data["store"], data["location_id"], data["location"], data["as_of"], products
            )
        except OSError as error:
            raise CatalogError(f"Could not read {path}: {error}") from error
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            raise CatalogError(
                f"{path} is damaged. Run 'pricepal update' to replace it."
            ) from error
        if not products:
            raise CatalogError(f"{path} has no products. Run 'pricepal update' to replace it.")
        return catalog


def end_sales(products: list[Product], today: date) -> list[Product]:
    """Put products back to their regular price once their sale is over."""
    return [
        replace(p, cents=p.regular_cents, regular_cents=None, prime_cents=None, sale_ends="")
        if p.regular_cents and p.sale_ends and p.sale_ends < today.isoformat()
        else p
        for p in products
    ]


def _folder(store: str) -> Path:
    """Where a store's prices are: downloaded ones if there are any, or the ones shipped."""
    return USER_DATA if (USER_DATA / f"{store.lower()}.json").exists() else BUNDLED


def load_catalog(store: str, today: date | None = None) -> Catalog:
    """Load the downloaded catalog if there is one, otherwise the one shipped with PricePal."""
    catalog = Catalog.load(_folder(store) / f"{store.lower()}.json")
    return replace(catalog, products=end_sales(catalog.products, today or date.today()))


def load_catalogs() -> dict[str, Catalog]:
    """Load every store that has prices."""
    return {
        store: load_catalog(store)
        for store in STORE_NAMES
        if (_folder(store) / f"{store.lower()}.json").exists()
    }


def load_history(catalog: Catalog) -> History:
    path = _folder(catalog.store) / "history" / f"{catalog.store.lower()}.json"
    return History.load(path, since=catalog.as_of)


def save_update(new: Catalog, old: Catalog | None, folder: Path) -> None:
    """Save new prices, adding any changes to the price history."""
    path = folder / "history" / f"{new.store.lower()}.json"
    if old and old.location_id == new.location_id:
        history = load_history(old)
        if new.as_of > history.since:
            history.record(old.products, new.products, new.as_of)
    else:  # Another location's prices say nothing about this one's.
        history = History(since=new.as_of)
    history.save(path)
    new.save(folder)
    # The web app reads this to know which stores there are.
    stores = [store for store in STORE_NAMES if (folder / f"{store.lower()}.json").exists()]
    (folder / "stores.json").write_text(json.dumps(stores) + "\n", encoding="utf-8")
