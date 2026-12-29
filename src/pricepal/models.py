"""Core data types. All money is held as whole cents so totals never drift."""

from __future__ import annotations

import re
from dataclasses import dataclass, fields
from decimal import ROUND_HALF_UP, Decimal
from functools import cache
from typing import Any

TJ = "TJ"
WF = "WF"
LD = "LD"
HM = "HM"
WG = "WG"
HT = "HT"
# Every store PricePal knows, in the order they're shown.
STORE_NAMES = {
    TJ: "Trader Joe's",
    WF: "Whole Foods",
    LD: "Lidl",
    WG: "Wegmans",
    HT: "Harris Teeter",
    HM: "H Mart",
}


# Brands each store owns, by how the brand starts. Trader Joe's sells little else. "Produce" and
# the like are how Whole Foods labels loose fruit, vegetables, meat and fish.
_HOUSE_BRANDS = {
    WF: ("365", "whole foods", "produce", "meat", "seafood"),
    LD: (
        "lidl",
        "alesto",
        "bellarom",
        "bon gelati",
        "butcher's specialty",
        "chef's corner",
        "cien",
        "combino",
        "coshida",
        "dentalux",
        "dulano",
        "fish market",
        "freshona",
        "furtrition",
        "gelatelli",
        "italiamo",
        "lupilu",
        "milbona",
        "nixe",
        "ocean sea",
        "peak harvest",
        "snack day",
        "sol&mar",
        "solevita",
        "sondey",
        "trattoria alfredo",
    ),
    WG: ("wegmans",),
    HT: (
        "harris teeter",
        "ht traders",
        "kroger",
        "private selection",
        "simple truth",
        "smart way",
    ),
    HM: ("h mart", "haio", "choripdong"),
}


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
MULTIPACK = re.compile(r"(\d+) ?-?(?:pk|packs?)\b|\bpack of (\d+)\b", re.IGNORECASE)
_TIMES = re.compile(r"\b(\d+) ?x ?[\d.]+ ?(?:fl|oz|fz|ml)\b", re.IGNORECASE)
_BIGGEST_CAN = 20  # fl oz


@cache
def parse_size(name: str) -> tuple[float, str] | None:
    """Return ``(amount, base unit)`` for the package size in a product name.

    "Soda 4PK, 12 fl oz" is four 12 fl oz cans. Returns None when there is no size, or when it's
    unclear: in "Yogurt 4 Pack, 16 oz" the 16 oz could be one tub or all four.
    """
    # A set, because "Eggs 12 Count, 12 ct" only says it twice.
    sizes = {
        (float(amount) * factor, base)
        for pattern, base, factor in _SIZES
        for amount in pattern.findall(name)
    }
    if len(sizes) != 1:
        return None
    [(amount, unit)] = sizes
    if times := _TIMES.search(name):  # "4 x 250 ml"
        amount *= int(times[1])
    elif pack := MULTIPACK.search(name):
        if unit != "fl oz" or amount > _BIGGEST_CAN:
            return None
        amount *= int(pack[1] or pack[2])
    return (amount, unit) if amount else None


# About how many ounces one weighs, for things sold both singly and by the pound.
ONE_WEIGHS = {
    "apple": 7,
    "avocado": 6,
    "banana": 6,
    "cucumber": 11,
    "grapefruit": 14,
    "lemon": 4,
    "lime": 3,
    "mango": 11,
    "nectarine": 6,
    "onion": 9,
    "orange": 8,
    "peach": 6,
    "pear": 7,
    "pepper": 6,
    "potato": 9,
    "tomato": 6,
    "zucchini": 7,
}


@dataclass(frozen=True)
class Product:
    store: str
    name: str
    cents: int
    sku: str = ""
    brand: str = ""
    size: str = ""
    pack: int = 1  # For multipacks whose name gives only the size of one can.
    per_lb: bool = False
    in_stock: bool = True
    # What it costs off sale and, at Whole Foods, what Prime members pay and the sale's last day.
    regular_cents: int | None = None
    prime_cents: int | None = None
    sale_ends: str = ""

    @property
    def house(self) -> bool:
        """Whether this is the store's own brand, or has no brand at all, like loose carrots."""
        if self.store == TJ or not self.brand:
            return self.store != HM
        return self.brand.lower().startswith(_HOUSE_BRANDS[self.store])

    @property
    def full_name(self) -> str:
        """The name with its size, when the size says something the name doesn't."""
        name = self.name
        if self.size and self.size.lower() != "1 each" and self.size.lower() not in name.lower():
            name = f"{name}, {self.size}"
        return f"{name} ({self.pack}-pack)" if self.pack > 1 else name

    @property
    def amount(self) -> tuple[float, str] | None:
        """How much one unit of the price buys, or None if that isn't known."""
        size = (16.0, "oz") if self.per_lb else parse_size(self.size or self.name)
        return (size[0] * self.pack, size[1]) if size else None

    def price(self, prime: bool = False) -> int:
        if prime and self.prime_cents is not None:
            return self.prime_cents
        return self.cents

    def price_text(self, prime: bool = False) -> str:
        return money(self.price(prime)) + ("/lb" if self.per_lb else "")

    def unit_price_text(self, prime: bool = False) -> str:
        """Price per ounce, fluid ounce or item, or nothing when the size isn't known."""
        if self.amount is None or self.amount == (1, "ct"):
            return ""
        amount, unit = self.amount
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
