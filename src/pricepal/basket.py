"""The shopping basket: matching products at every store, totals, saving and exporting."""

from __future__ import annotations

import csv
import json
import os
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

from pricepal.models import ONE_WEIGHS, STORE_NAMES, TJ, WF, Product
from pricepal.search import SearchIndex, asked_size, line_up, tokenize


def _size(product: Product) -> tuple[float, str] | None:
    size = product.amount
    if size == (1, "ct"):
        words = tokenize(product.name)
        if words and words[-1] in ONE_WEIGHS:
            return float(ONE_WEIGHS[words[-1]]), "oz"
    return size


@dataclass(frozen=True)
class Line:
    """One thing on the shopping list, with its match at each store that sells it."""

    label: str
    products: dict[str, Product]
    quantity: int = 1
    # Which version to match: any, "store brand", "organic" or a brand's name.
    prefer: str = ""
    # Stores where the product, or having none, was picked by hand. Matching leaves these alone.
    picked: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if self.quantity < 1:
            raise ValueError("quantity must be at least 1")

    def _wanted(self) -> tuple[float, str] | None:
        """How much of it to buy: what the label says, or else a typical package.

        The typical package is the middle one of those matched, in the commonest unit.
        """
        if asked := asked_size(self.label)[0]:
            return asked
        sizes = [_size(self.products[s]) for s in STORE_NAMES if s in self.products]
        known = [size for size in sizes if size]
        if not known:
            return None
        units = [unit for _, unit in known]
        unit = max(units, key=units.count)  # The first of equally common ones.
        amounts = sorted(amount for amount, each in known if each == unit)
        return amounts[(len(amounts) - 1) // 2], unit

    def packs(self, store: str) -> int:
        """How many packages make up about the same amount as at the other stores."""
        wanted, size = self._wanted(), _size(self.products[store])
        if not wanted or not size or wanted[1] != size[1]:
            return 1
        return max(1, int(wanted[0] / size[0] + 0.5))

    def total(self, store: str, prime: bool = False) -> int | None:
        product = self.products.get(store)
        if product is None:
            return None
        return product.price(prime) * self.packs(store) * self.quantity

    def cheapest(self, stores: Sequence[str], prime: bool = False) -> tuple[int, str] | None:
        """The lowest total among some stores, and where it is."""
        totals = [(total, s) for s in stores if (total := self.total(s, prime)) is not None]
        return min(totals, key=lambda each: each[0]) if totals else None


@dataclass(frozen=True)
class Plan:
    """Buying a basket at one or more stores, each item where it costs less."""

    stores: tuple[str, ...]
    cents: int
    missing: int  # Items that none of these stores sell.


@dataclass(frozen=True)
class Advice:
    singles: list[Plan]  # Every store on its own, best first.
    pair: Plan | None  # The best two stores, if both are worth visiting at all.
    trio: Plan | None
    best: Plan | None  # The one to follow, counting each extra stop as a cost.


@dataclass
class Basket:
    lines: list[Line] = field(default_factory=list)

    def plan(self, stores: tuple[str, ...], prime: bool = False) -> Plan | None:
        """Price a set of stores, or return None if one of them has nothing cheapest."""
        choices = [line.cheapest(stores, prime) for line in self.lines]
        found = [choice for choice in choices if choice]
        if {store for _, store in found} != set(stores):
            return None
        return Plan(stores, sum(cents for cents, _ in found), len(choices) - len(found))

    def advice(self, stores: Sequence[str], prime: bool = False, trip: int = 0) -> Advice:
        """Find the cheapest store, pair and trio.

        A plan that has more of the list always beats a cheaper one that has less. ``trip`` is
        how many cents an extra stop has to save to be worth making.
        """

        def rank(plans: list[Plan | None]) -> list[Plan]:
            return sorted((p for p in plans if p), key=lambda plan: (plan.missing, plan.cents))

        n = len(stores)
        singles = rank([self.plan((a,), prime) for a in stores])
        pairs = rank(
            [self.plan((stores[a], stores[b]), prime) for a in range(n) for b in range(a + 1, n)]
        )
        trios = rank(
            [
                self.plan((stores[a], stores[b], stores[c]), prime)
                for a in range(n)
                for b in range(a + 1, n)
                for c in range(b + 1, n)
            ]
        )
        tops = [plans[0] for plans in (singles, pairs, trios) if plans]
        best = min(
            tops,
            key=lambda plan: (plan.missing, plan.cents + trip * (len(plan.stores) - 1)),
            default=None,
        )
        return Advice(singles, pairs[0] if pairs else None, trios[0] if trios else None, best)

    def refresh(self, indexes: dict[str, SearchIndex]) -> list[tuple[Product, Product | None]]:
        """Swap in current prices, and match again whatever a store no longer lists.

        Returns what was picked by hand and is gone, each with what took its place.
        """
        current = {
            store: {product.sku: product for product in index.products if product.sku}
            for store, index in indexes.items()
        }
        gone = []
        for number, line in enumerate(self.lines):
            now = {
                store: current[store].get(product.sku) if store in current else product
                for store, product in line.products.items()
            }
            lost = [store for store, product in now.items() if not product]
            if not lost:
                self.lines[number] = replace(line, products=now)
                continue
            usual = match(Line(line.label, {}, prefer=line.prefer), indexes).products
            for store in lost:
                now[store] = usual.get(store)
                if store in line.picked:
                    old = line.products[store]
                    like = indexes[store].search(line.label, old, limit=1, prefer=line.prefer)
                    now[store] = like[0] if like else None
                    gone.append((old, now[store]))
            self.lines[number] = replace(
                line,
                products={store: product for store, product in now.items() if product},
                picked=line.picked - {store for store in lost if not now[store]},
            )
        return gone

    def save(self, path: Path) -> None:
        data = [
            {
                "label": line.label,
                "quantity": line.quantity,
                "prefer": line.prefer,
                "picked": [store for store in STORE_NAMES if store in line.picked],
                "products": {store: item.to_dict() for store, item in line.products.items()},
            }
            for line in self.lines
        ]
        path.parent.mkdir(parents=True, exist_ok=True)
        # Write then rename, so an interrupted save can't leave half a file behind.
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps({"version": 2, "lines": data}, indent=2), encoding="utf-8")
        os.replace(temporary, path)

    @classmethod
    def load(cls, path: Path) -> Basket:
        """Read a saved basket. Raises ``ValueError`` if the file isn't one."""
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return cls([_load_line(item, data["version"]) for item in data["lines"]])
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            raise ValueError(f"{path} is not a PricePal basket") from error

    def export_csv(self, path: Path, stores: Sequence[str], prime: bool = False) -> None:
        def dollars(cents: int | None) -> str:
            return "" if cents is None else f"{cents / 100:.2f}"

        with path.open("w", newline="", encoding="utf-8") as file:
            writer = csv.writer(file)
            header = ["item", "quantity"]
            for store in stores:
                header += [STORE_NAMES[store], f"{STORE_NAMES[store]} packs", f"{store} total"]
            writer.writerow([*header, "cheapest"])
            for line in self.lines:
                row = [line.label, line.quantity]
                for store in stores:
                    product = line.products.get(store)
                    row += [
                        product.full_name if product else "",
                        line.packs(store) * line.quantity if product else "",
                        dollars(line.total(store, prime)),
                    ]
                cheapest = line.cheapest(stores, prime)
                writer.writerow([*row, STORE_NAMES[cheapest[1]] if cheapest else ""])


def _load_line(item: dict, version: int) -> Line:
    if version == 1:  # When there were only two stores, both picked by hand.
        products = {TJ: item["tj"], WF: item["wf"]}
        products = {store: product for store, product in products.items() if product}
        return Line(
            label=item["label"],
            quantity=item["quantity"],
            products={store: Product.from_dict(data) for store, data in products.items()},
            picked=frozenset(products),
        )
    return Line(
        label=item["label"],
        quantity=item["quantity"],
        prefer=item["prefer"],
        picked=frozenset(item["picked"]),
        products={store: Product.from_dict(data) for store, data in item["products"].items()},
    )


def match(line: Line, indexes: dict[str, SearchIndex]) -> Line:
    """Choose the likeliest product at each store, keeping what was picked by hand."""
    rows = line_up(indexes, line.label, line.prefer, rows=1, sure=True)
    chosen = rows[0] if rows else {}
    for store in line.picked:
        chosen.pop(store, None)
        if store in line.products:
            chosen[store] = line.products[store]
    products = {store: chosen[store] for store in STORE_NAMES if store in chosen}
    return replace(line, products=products)


def line_from(label: str, row: dict[str, Product], indexes: dict[str, SearchIndex]) -> Line:
    """Make a line from a row of search results.

    Only what matching would have chosen differently counts as picked by hand, which keeps shared
    lists short.
    """
    usual = match(Line(label, {}), indexes).products
    picked = frozenset(store for store in indexes if row.get(store) != usual.get(store))
    return Line(label, row, picked=picked)
