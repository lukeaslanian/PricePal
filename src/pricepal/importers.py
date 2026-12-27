"""Turn raw price sources into the compact catalogs PricePal reads."""

from __future__ import annotations

import csv
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from pricepal.catalog import TJ_FIELDS, WF_FIELDS, CatalogError
from pricepal.models import to_cents

# --- Whole Foods -----------------------------------------------------------------------------
#
# Copying the text of a Whole Foods product listing gives blocks like these, each ending in
# "Add to list". Sale items carry a Prime price, then the sale and regular prices run together.
#
#     Organic Spring Mix                    Sale ItemFeta Cheese, 16 ozValid 12/4 - 12/17
#     365 by Whole Foods Market             365 by Whole Foods Market
#     Organic Spring Mix                    Feta Cheese, 16 oz
#     $5.99                                 $4.49with Prime
#     Add to list                           $4.99$5.29
#                                           Add to list

_BLOCK_END = "Add to list"
_AMOUNT = re.compile(r"(?:(\d+) for )?(?:\$(\d+(?:\.\d{1,2})?)|(\d+)¢)(/lb)?")
_PRICE_LINE = re.compile(rf"(?:{_AMOUNT.pattern})+(?:with Prime)?")


@dataclass(frozen=True)
class WholeFoodsItem:
    name: str
    cents: int
    regular_cents: int | None = None
    prime_cents: int | None = None
    per_lb: bool = False


def _amounts(line: str) -> list[int]:
    amounts = []
    for count, dollars, cents, _ in _AMOUNT.findall(line):
        value = to_cents(dollars) if dollars else int(cents)
        amounts.append(round(value / int(count)) if count else value)
    return amounts


def parse_whole_foods(text: str) -> list[WholeFoodsItem]:
    """Extract every priced product from pasted Whole Foods listing text, without repeats."""
    items: dict[WholeFoodsItem, None] = {}
    block: list[str] = []
    for line in (raw.strip() for raw in text.splitlines()):
        if line != _BLOCK_END:
            if line:
                block.append(line)
            continue

        prices = []
        while block and _PRICE_LINE.fullmatch(block[-1]):
            prices.insert(0, block.pop())
        name = block[-1] if block else ""
        block = []
        if not prices or not name:
            continue

        prime = [amount for p in prices if p.endswith("with Prime") for amount in _amounts(p)]
        shelf = [amount for p in prices if not p.endswith("with Prime") for amount in _amounts(p)]
        if not shelf:
            continue
        item = WholeFoodsItem(
            name=name,
            cents=shelf[0],
            regular_cents=shelf[1] if len(shelf) > 1 else None,
            prime_cents=prime[0] if prime else None,
            per_lb=any("/lb" in p for p in prices),
        )
        items[item] = None
    return list(items)


def import_whole_foods(source: Path, destination: Path, as_of: str) -> int:
    """Convert pasted listing text to a catalog. Returns the number of products written."""
    items = parse_whole_foods(source.read_text(encoding="utf-8"))
    if not items:
        raise CatalogError(f"No Whole Foods products found in {source}")

    def dollars(cents: int | None) -> str:
        return "" if cents is None else f"{cents / 100:.2f}"

    with destination.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(WF_FIELDS)
        for item in items:
            writer.writerow(
                [
                    item.name,
                    dollars(item.cents),
                    dollars(item.regular_cents),
                    dollars(item.prime_cents),
                    int(item.per_lb),
                    as_of,
                ]
            )
    return len(items)


# --- Trader Joe's ----------------------------------------------------------------------------

# The dump uses $0.00 and $0.01 where it has no real price.
_PLACEHOLDER_CENTS = 1


def import_trader_joes(source: Path, destination: Path) -> int:
    """Condense a traderjoesprices.com dump. Returns the number of catalog rows written.

    The dump repeats every product every day. The catalog keeps one row per price *change* at
    each location, which holds the same price history in about 1% of the space.
    """
    observations: dict[tuple[str, str], list[tuple[str, int, str]]] = defaultdict(list)
    titles: dict[str, tuple[str, str]] = {}
    required = {"sku", "retail_price", "item_title", "inserted_at", "store_code", "availability"}
    with source.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        if not required <= set(reader.fieldnames or []):
            raise CatalogError(f"{source} is not a traderjoesprices.com dump")
        for row in reader:
            if row["sku"] == "sku":  # The dump repeats its header.
                continue
            try:
                cents = to_cents(row["retail_price"])
            except ArithmeticError:
                continue
            if cents <= _PLACEHOLDER_CENTS:
                continue
            sku, seen = row["sku"], row["inserted_at"]
            observations[sku, row["store_code"]].append((seen, cents, row["availability"]))
            if sku not in titles or seen > titles[sku][0]:
                titles[sku] = (seen, " ".join(row["item_title"].split()))
    if not observations:
        raise CatalogError(f"No Trader Joe's prices found in {source}")

    written = 0
    with destination.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(TJ_FIELDS)
        for (sku, store_code), seen_prices in sorted(observations.items()):
            seen_prices.sort()
            start = 0
            for index, (seen, cents, availability) in enumerate(seen_prices):
                is_last = index + 1 == len(seen_prices)
                if not is_last and seen_prices[index + 1][1] == cents:
                    continue
                writer.writerow(
                    [
                        sku,
                        titles[sku][1],
                        store_code,
                        f"{cents / 100:.2f}",
                        seen_prices[start][0][:10],
                        seen[:10],
                        availability,
                    ]
                )
                written += 1
                start = index + 1
    return written
