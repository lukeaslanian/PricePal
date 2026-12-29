"""Price history, to tell when something is unusually cheap.

A history starts the day tracking began and holds only the products whose price has changed since,
each with its price on that first day and every change after it.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from pricepal.models import Product

_WINDOW = 180  # Days that count towards the usual price.
_ENOUGH = 14  # Days of tracking before calling anything unusual.
_CHEAP = 90  # Percent of the usual price.


@dataclass
class History:
    since: str  # YYYY-MM-DD
    prices: dict[str, list[tuple[str, int]]] = field(default_factory=dict)

    def record(self, before: list[Product], after: list[Product], day: str) -> None:
        """Note which prices are different on ``day`` from what they were before."""
        old = {product.sku: product.cents for product in before}
        for product in after:
            if not product.sku:
                continue
            was, changes = old.get(product.sku), self.prices.get(product.sku)
            if changes is None:
                if was is None and day > self.since:  # New on the shelves.
                    self.prices[product.sku] = [(day, product.cents)]
                if was is None or was == product.cents:
                    continue
                changes = self.prices[product.sku] = [(self.since, was)]
            if changes[-1][1] != product.cents:
                if changes[-1][0] == day and len(changes) > 1:
                    changes.pop()
                changes.append((day, product.cents))

    def usual(self, product: Product, today: date) -> int | None:
        """The middle price over the last months, or None if it's too soon to say."""
        changes = self.prices.get(product.sku)
        if not changes:
            return None
        start = today - timedelta(days=_WINDOW)
        spans = []
        ends = [date.fromisoformat(day) for day, _ in changes[1:]] + [today + timedelta(days=1)]
        for (day, cents), end in zip(changes, ends, strict=True):
            days = (end - max(start, date.fromisoformat(day))).days
            if days > 0:
                spans.append((cents, days))
        total = sum(days for _, days in spans)
        if total < _ENOUGH:
            return None
        passed = 0
        for cents, days in sorted(spans):
            passed += days
            if passed * 2 >= total:
                return cents
        raise AssertionError("unreachable")

    def bargain(self, product: Product, today: date) -> str:
        """Say so if a price is well below usual, as in "25% below its usual $3.99"."""
        usual = self.usual(product, today)
        if not usual or product.cents * 100 > usual * _CHEAP:
            return ""
        percent = (usual - product.cents) * 100 // usual
        return f"{percent}% below its usual ${usual // 100}.{usual % 100:02d}"

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        # One product per line, so Git stores only what changed.
        lines = ",\n".join(
            f"{json.dumps(sku)}: {json.dumps(changes)}"
            for sku, changes in sorted(self.prices.items())
        )
        temporary = path.with_suffix(".tmp")
        temporary.write_text(
            f'{{"since": {json.dumps(self.since)}, "prices": {{\n{lines}\n}}}}\n', encoding="utf-8"
        )
        os.replace(temporary, path)

    @classmethod
    def load(cls, path: Path, since: str) -> History:
        """Read a history, or start one if there isn't one that can be read."""
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            date.fromisoformat(data["since"])
            prices = {
                sku: [(day, int(cents)) for day, cents in changes]
                for sku, changes in data["prices"].items()
            }
            return cls(data["since"], prices)
        except (OSError, AttributeError, KeyError, TypeError, ValueError):
            return cls(since)
