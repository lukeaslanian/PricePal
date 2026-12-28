"""Core data types. All money is held as whole cents so totals never drift."""

from __future__ import annotations

import re
from dataclasses import dataclass, fields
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


_NUMBER = r"(\d+(?:\.\d+)?)"
# Each size becomes an amount in one of three base units: fl oz, oz or ct.
_UNITS = [
    (r"fl\.? ?oz|fz", "fl oz", 1),
    (r"ounces?|oz", "oz", 1),
    (r"pounds?|lbs?", "oz", 16),
    (r"gallons?|gl|gal", "fl oz", 128),
    (r"quarts?|qt", "fl oz", 32),
    (r"pints?|pt", "fl oz", 16),
    (r"ml", "fl oz", 1 / 29.5735),
    (r"liters?|lt|l", "fl oz", 33.814),
    # Only at the end of a phrase, because "20g Protein" is nutrition rather than size.
    (r"(?:grams?|gr|g)(?= ?(?:$|[,)]))", "oz", 1 / 28.3495),
    (r"count|ct|each", "ct", 1),
    (r"doz(?:en)?", "ct", 12),
]
_SIZES = [
    (re.compile(rf"{_NUMBER}[ -]?(?:{names})\b", re.IGNORECASE), base, factor)
    for names, base, factor in _UNITS
]
_MULTIPACK = re.compile(r"\d ?-?(?:pk|pack)\b", re.IGNORECASE)


def parse_size(name: str) -> tuple[float, str] | None:
    """Return ``(amount, base unit)`` for the package size in a product name.

    Returns None when there is no size, or when the name gives several. In "4PK, 12 fl oz" the
    12 fl oz could be one can or all four, so any price per ounce would be a guess.
    """
    sizes = [
        (float(amount) * factor, base)
        for pattern, base, factor in _SIZES
        for amount in pattern.findall(name)
    ]
    if len(sizes) != 1 or not sizes[0][0] or _MULTIPACK.search(name):
        return None
    return sizes[0]


@dataclass(frozen=True)
class Product:
    store: str
    name: str
    cents: int
    sku: str = ""
    brand: str = ""
    size: str = ""
    per_lb: bool = False
    in_stock: bool = True
    # Whole Foods only: what it costs off sale, what Prime members pay, and the sale's last day.
    regular_cents: int | None = None
    prime_cents: int | None = None
    sale_ends: str = ""

    @property
    def full_name(self) -> str:
        """The name with its size, when the size says something the name doesn't."""
        if not self.size or self.size == "1 Each" or self.size.lower() in self.name.lower():
            return self.name
        return f"{self.name}, {self.size}"

    def price(self, prime: bool = False) -> int:
        if prime and self.prime_cents is not None:
            return self.prime_cents
        return self.cents

    def price_text(self, prime: bool = False) -> str:
        return money(self.price(prime)) + ("/lb" if self.per_lb else "")

    def unit_price_text(self, prime: bool = False) -> str:
        """Price per ounce, fluid ounce or item, or nothing when the size isn't known."""
        size = (16.0, "oz") if self.per_lb else parse_size(self.size or self.name)
        if size is None or size == (1, "ct"):
            return ""
        amount, unit = size
        cents = self.price(prime) / amount
        return f"{cents:.1f}¢/{unit}" if cents < 99.95 else f"{money(round(cents))}/{unit}"

    def to_dict(self) -> dict[str, Any]:
        """Return the product as plain data, leaving out anything at its default."""
        return {
            item.name: value
            for item in fields(self)
            if (value := getattr(self, item.name)) != item.default
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Product:
        # Baskets saved by other versions may hold fields this one doesn't know.
        known = {item.name for item in fields(cls)}
        product = cls(**{key: value for key, value in data.items() if key in known})
        if product.store not in STORE_NAMES or type(product.cents) is not int:
            raise ValueError("not a valid product")
        return product
