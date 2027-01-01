"""Core data types. All money is held as whole cents so totals never drift."""

from __future__ import annotations

from dataclasses import dataclass, fields
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from pricepal.sizes import Amount, parse_size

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

# Where stores shelve things. Coffee and tea to drink right away are with the drinks.
AISLES = (
    "produce",
    "meat",
    "seafood",
    "dairy",
    "deli",
    "bakery",
    "frozen",
    "pantry",
    "snacks",
    "coffee",
    "drinks",
    "alcohol",
    "health",
    "home",
    "baby",
    "pet",
)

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


@dataclass(frozen=True)
class Product:
    store: str
    name: str
    cents: int
    sku: str = ""
    brand: str = ""
    size: str = ""
    aisle: str = ""  # One of AISLES, or nothing if the store doesn't say.
    # For multipacks whose name gives only the size of one can. 0 if it doesn't say how many.
    pack: int = 1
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
    def amount(self) -> Amount | None:
        """How much one unit of the price buys, or None if that isn't known."""
        size = (16.0, "oz") if self.per_lb else parse_size(self.size or self.name)
        return (size[0] * self.pack, size[1]) if size and self.pack else None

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
