"""Shopping lists as plain text, for typing, saving and sharing.

Each line is an item: "2 whole milk", "eggs x3" or "1 lb ground beef". What to match goes in
square brackets, as in "butter [Kerrygold]", "kale [organic]" or "rice [store brand]". Products
picked by hand follow in braces, by store and product number, or a dash for none:
"bread {TJ:12345 LD:67890 HM:-}".
"""

from __future__ import annotations

import re
from dataclasses import replace
from urllib.parse import parse_qs, quote_plus

from pricepal.basket import Line, match
from pricepal.models import STORE_NAMES, Product
from pricepal.search import SearchIndex, asked_size

WEB_APP = "https://lukeaslanian.com/pricepal/"

_BULLET = re.compile(r"^(?:(?:[-*•–]|\[[ xX]?\]|\d+[.)](?= ))\s*)+")
_PICKED = re.compile(r"\{([^}]*)\}\s*$")
_PREFER = re.compile(r"\[([^\]]*)\]\s*$")
_TIMES_AFTER = re.compile(r"\s+[x×]\s?(\d{1,3})$", re.IGNORECASE)
_TIMES_BEFORE = re.compile(r"^(\d{1,3})(?:\s?[x×]\s+|\s+)(.+)$", re.IGNORECASE)
_EGGS = re.compile(r"\beggs?$", re.IGNORECASE)
_DOZEN = re.compile(r"^(?:(?:a|one|1) )?dozen (?=.*\beggs?$)", re.IGNORECASE)

_NONE = "-"  # In place of a product number, when a store was left out by hand.

Items = list[tuple[Line, dict[str, str]]]


def _parse_item(text: str) -> tuple[Line, dict[str, str]] | None:
    text = _BULLET.sub("", text.strip()).strip()
    picked: dict[str, str] = {}
    if found := _PICKED.search(text):
        text = text[: found.start()].strip()
        for each in found[1].split():
            store, _, sku = each.partition(":")
            if store in STORE_NAMES and sku:
                picked[store] = sku
    prefer = ""
    if found := _PREFER.search(text):
        text, prefer = text[: found.start()].strip(), " ".join(found[1].split())
        if prefer.lower() in ("organic", "store brand"):
            prefer = prefer.lower()
    quantity = 1
    if found := _TIMES_AFTER.search(text):
        text, quantity = text[: found.start()].strip(), int(found[1])
    elif (found := _TIMES_BEFORE.search(text)) and not asked_size(text)[0]:
        text, quantity = found[2].strip(), int(found[1])
        if _EGGS.search(text) and quantity >= 6:  # "12 eggs" is one carton.
            quantity = (quantity + 11) // 12
    text = _DOZEN.sub("", text)
    if not text:
        return None
    return Line(text, {}, max(1, quantity), prefer), picked


def parse(text: str) -> Items:
    """Read a list, one item to a line, or separated by commas if it's all on one line."""
    lines = text.splitlines()
    if len([line for line in lines if line.strip()]) == 1:
        lines = text.split(",")
    return [item for line in lines if (item := _parse_item(line))]


def to_lines(
    items: Items, indexes: dict[str, SearchIndex], catalogs: dict[str, list[Product]]
) -> list[Line]:
    """Match every item on a list at every store."""
    lines = []
    for line, picked in items:
        products = {
            store: product
            for store, sku in picked.items()
            if (product := next((p for p in catalogs.get(store, []) if p.sku == sku), None))
        }
        left_out = {store for store, sku in picked.items() if sku == _NONE}
        chosen = replace(line, products=products, picked=frozenset(left_out | set(products)))
        lines.append(match(chosen, indexes))
    return lines


def write(lines: list[Line]) -> str:
    """Write lines as a list that ``parse`` reads back."""
    result = []
    for line in lines:
        text = re.sub(r"[\[\]{},\n]", " ", line.label).strip()
        if line.quantity > 1:
            text = f"{text} x{line.quantity}"
        if line.prefer:
            text += f" [{line.prefer}]"
        picked = [
            f"{store}:{line.products[store].sku if store in line.products else _NONE}"
            for store in STORE_NAMES
            if store in line.picked
        ]
        if picked:
            text += f" {{{' '.join(picked)}}}"
        result.append(text)
    return "\n".join(result)


def share_link(lines: list[Line]) -> str:
    """A web address that opens this list in the web app."""
    # Labels never hold commas, so those can separate the items. They keep the address short.
    return f"{WEB_APP}#list={quote_plus(write(lines).replace(chr(10), ','), safe=',:')}"


def from_link(link: str) -> str:
    """The list in an address made by ``share_link``."""
    return parse_qs(link.partition("#")[2]).get("list", [""])[0]
