"""Core data types. All money is held as whole cents so totals never drift."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

TJ = "TJ"
WF = "WF"
STORE_NAMES = {TJ: "Trader Joe's", WF: "Whole Foods"}


def to_cents(dollars: str) -> int:
    """Convert a decimal dollar string such as ``"4.99"`` to cents."""
    return int((Decimal(dollars) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def money(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    return f"{sign}${abs(cents) // 100:,}.{abs(cents) % 100:02d}"


_SIZE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(fl\.? oz|ounces?|oz|pounds?|lbs?|gallons?|count|ct)\b", re.IGNORECASE
)
# Every size is expressed in one of three base units: fl oz, oz or ct.
_BASE_UNITS = {
    "fl oz": ("fl oz", 1),
    "ounce": ("oz", 1),
    "oz": ("oz", 1),
    "pound": ("oz", 16),
    "lb": ("oz", 16),
    "gallon": ("fl oz", 128),
    "count": ("ct", 1),
    "ct": ("ct", 1),
}


def parse_size(name: str) -> tuple[float, str] | None:
    """Return ``(amount, base unit)`` for the package size in a product name, if it has one."""
    found = _SIZE.search(name)
    if not found:
        return None
    unit = found[2].lower().replace(".", "").removesuffix("s")
    base, factor = _BASE_UNITS[unit]
    amount = float(found[1]) * factor
    return (amount, base) if amount else None


@dataclass(frozen=True)
class PricePoint:
    """A price and the dates (YYYY-MM-DD) between which it was observed."""

    cents: int
    first_seen: str
    last_seen: str


@dataclass(frozen=True)
class Product:
    store: str
    name: str
    cents: int
    sku: str = ""
    per_lb: bool = False
    in_stock: bool = True
    # Whole Foods only: what it costs off sale, and what Prime members pay.
    regular_cents: int | None = None
    prime_cents: int | None = None
    # Trader Joe's only: earlier prices, oldest first.
    history: tuple[PricePoint, ...] = field(default=(), compare=False)

    def price(self, prime: bool = False) -> int:
        if prime and self.prime_cents is not None:
            return self.prime_cents
        return self.cents

    def price_text(self, prime: bool = False) -> str:
        return money(self.price(prime)) + ("/lb" if self.per_lb else "")

    def unit_price_text(self, prime: bool = False) -> str | None:
        """Price per ounce, fluid ounce or item, when the name states a size."""
        size = None if self.per_lb else parse_size(self.name)
        if size is None:
            return None
        amount, unit = size
        return f"{self.price(prime) / amount:.1f}¢/{unit}"

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        del data["history"]
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Product:
        product = cls(**data)
        if product.store not in STORE_NAMES or type(product.cents) is not int:
            raise ValueError("not a valid product")
        return product
