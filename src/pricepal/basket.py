"""The shopping basket: matched product pairs, totals, saving and exporting."""

from __future__ import annotations

import csv
import json
import os
from dataclasses import dataclass, field, replace
from pathlib import Path

from pricepal.models import TJ, WF, Product


@dataclass(frozen=True)
class Line:
    """One thing on the shopping list, with the product chosen at each store."""

    label: str
    tj: Product | None
    wf: Product | None
    quantity: int = 1

    def __post_init__(self) -> None:
        if self.tj is None and self.wf is None:
            raise ValueError("a line needs a product from at least one store")
        if self.quantity < 1:
            raise ValueError("quantity must be at least 1")

    def tj_total(self) -> int | None:
        return self.tj.price() * self.quantity if self.tj else None

    def wf_total(self, prime: bool = False) -> int | None:
        return self.wf.price(prime) * self.quantity if self.wf else None

    def difference(self, prime: bool = False) -> int | None:
        """Whole Foods minus Trader Joe's, so positive means Trader Joe's is cheaper."""
        tj, wf = self.tj_total(), self.wf_total(prime)
        return None if tj is None or wf is None else wf - tj


@dataclass(frozen=True)
class Summary:
    """Basket totals.

    ``tj`` and ``wf`` only count lines found at both stores. Adding a one-store item to a
    single side would make the other store look cheaper just for not stocking it.
    """

    tj: int
    wf: int
    split: int
    compared: int
    tj_only: int
    wf_only: int

    @property
    def cheaper(self) -> str | None:
        if self.tj == self.wf:
            return None
        return TJ if self.tj < self.wf else WF


@dataclass
class Basket:
    lines: list[Line] = field(default_factory=list)

    def summary(self, prime: bool = False) -> Summary:
        pairs = [
            (line.tj_total(), line.wf_total(prime)) for line in self.lines if line.tj and line.wf
        ]
        return Summary(
            tj=sum(tj for tj, _ in pairs),
            wf=sum(wf for _, wf in pairs),
            split=sum(min(pair) for pair in pairs),
            compared=len(pairs),
            tj_only=sum(line.tj_total() for line in self.lines if not line.wf),
            wf_only=sum(line.wf_total(prime) for line in self.lines if not line.tj),
        )

    def change_quantity(self, index: int, change: int) -> None:
        line = self.lines[index]
        self.lines[index] = replace(line, quantity=max(1, line.quantity + change))

    def reprice(self, products: list[Product]) -> int:
        """Swap in current prices from one store. Returns how many lines it no longer sells."""
        by_sku = {product.sku: product for product in products if product.sku}
        side = "tj" if products and products[0].store == TJ else "wf"
        missing = 0
        for index, line in enumerate(self.lines):
            old = getattr(line, side)
            if old is None:
                continue
            if old.sku in by_sku:
                self.lines[index] = replace(line, **{side: by_sku[old.sku]})
            else:
                missing += 1
        return missing

    def save(self, path: Path) -> None:
        data = [
            {
                "label": line.label,
                "quantity": line.quantity,
                "tj": line.tj.to_dict() if line.tj else None,
                "wf": line.wf.to_dict() if line.wf else None,
            }
            for line in self.lines
        ]
        path.parent.mkdir(parents=True, exist_ok=True)
        # Write then rename, so an interrupted save can't leave half a file behind.
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps({"version": 1, "lines": data}, indent=2), encoding="utf-8")
        os.replace(temporary, path)

    @classmethod
    def load(cls, path: Path) -> Basket:
        """Read a saved basket. Raises ``ValueError`` if the file isn't one."""
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return cls(
                [
                    Line(
                        label=item["label"],
                        quantity=item["quantity"],
                        tj=Product.from_dict(item["tj"]) if item["tj"] else None,
                        wf=Product.from_dict(item["wf"]) if item["wf"] else None,
                    )
                    for item in data["lines"]
                ]
            )
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            raise ValueError(f"{path} is not a PricePal basket") from error

    def export_csv(self, path: Path, prime: bool = False) -> None:
        def dollars(cents: int | None) -> str:
            return "" if cents is None else f"{cents / 100:.2f}"

        with path.open("w", newline="", encoding="utf-8") as file:
            writer = csv.writer(file)
            writer.writerow(
                [
                    "item",
                    "quantity",
                    "trader_joes",
                    "tj_total",
                    "whole_foods",
                    "wf_total",
                    "cheaper",
                ]
            )
            for line in self.lines:
                difference = line.difference(prime)
                if difference is None:
                    cheaper = ""
                elif difference == 0:
                    cheaper = "same"
                else:
                    cheaper = TJ if difference > 0 else WF
                writer.writerow(
                    [
                        line.label,
                        line.quantity,
                        line.tj.full_name if line.tj else "",
                        dollars(line.tj_total()),
                        line.wf.full_name if line.wf else "",
                        dollars(line.wf_total(prime)),
                        cheaper,
                    ]
                )
