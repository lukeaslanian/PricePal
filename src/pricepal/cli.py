"""Command line entry point."""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from rich.console import Console
from rich.progress import BarColumn, Progress, TextColumn, TimeElapsedColumn
from rich.table import Table
from rich.text import Text

from pricepal import __version__, shopping_list, sources
from pricepal.basket import Basket, Plan
from pricepal.catalog import (
    BUNDLED,
    USER_DATA,
    Catalog,
    CatalogError,
    load_catalog,
    load_catalogs,
    load_history,
    save_update,
)
from pricepal.models import STORE_NAMES, Product, money, to_cents
from pricepal.search import SearchIndex
from pricepal.sources import trader_joes

DEFAULT_TRIP = 500  # Cents another stop should save.


def _positive(value: str) -> int:
    if not value.isdecimal() or int(value) < 1:
        raise argparse.ArgumentTypeError("must be a whole number of at least 1")
    return int(value)


def _dollars(value: str) -> int:
    try:
        cents = to_cents(value.lstrip("$"))
    except ArithmeticError:
        cents = -1
    if cents < 0:
        raise argparse.ArgumentTypeError("must be an amount of dollars, such as 5")
    return cents


def _store(value: str) -> str:
    if value.upper() not in STORE_NAMES:
        codes = ", ".join(f"{code.lower()} ({name})" for code, name in STORE_NAMES.items())
        raise argparse.ArgumentTypeError(f"there's no store {value!r}. The stores are {codes}")
    return value.upper()


def _stores(value: str) -> list[str]:
    return [_store(each.strip()) for each in value.split(",")]


def _store_at(value: str) -> tuple[str, str]:
    store, _, location = value.partition("=")
    return _store(store), location


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pricepal",
        description="Compare grocery prices across stores. Run with no command for the app.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--prime", action="store_true", help="use Prime member prices")
    parser.add_argument(
        "--stores", type=_stores, metavar="CODES", help="only these stores, such as tj,wf,ld"
    )
    parser.add_argument(
        "--trip",
        type=_dollars,
        default=DEFAULT_TRIP,
        metavar="DOLLARS",
        help="how much another stop must save to be worth it (default: 5)",
    )
    parser.add_argument(
        "--basket",
        type=Path,
        default=USER_DATA / "basket.json",
        metavar="FILE",
        help="where the basket is saved (default: %(default)s)",
    )
    commands = parser.add_subparsers(dest="command", metavar="command")

    listing = commands.add_parser(
        "list",
        help="find the cheapest stores for a shopping list",
        description="Find the cheapest store for a shopping list, and the best two or three.",
    )
    listing.add_argument(
        "items", nargs="*", help='such as "2 whole milk" "butter [Kerrygold]" "kale [organic]"'
    )
    listing.add_argument("--file", type=Path, help="read the list from a file, one item per line")
    listing.add_argument("--open", metavar="NAME", help="use a list you saved")
    listing.add_argument("--link", metavar="ADDRESS", help="use a list shared by link")
    listing.add_argument("--save", metavar="NAME", help="save the list for next time")
    listing.add_argument("--share", action="store_true", help="print a link to the list")

    refresh = commands.add_parser("update", help="download today's prices")
    refresh.add_argument(
        "where",
        nargs="*",
        type=_store_at,
        metavar="STORE[=LOCATION]",
        help="update only these stores, and optionally change location, as in tj=300",
    )
    refresh.add_argument("--to", type=Path, default=USER_DATA, help=argparse.SUPPRESS)

    stores = commands.add_parser("stores", help="find a Trader Joe's store code")
    stores.add_argument("place", nargs="+", help="part of a store's name or address")

    search = commands.add_parser("search", help="print matches from every store and exit")
    search.add_argument("query", nargs="+")
    search.add_argument("-n", "--limit", type=_positive, default=5, help="matches per store")
    # Suppressed so that leaving them out here doesn't undo "pricepal --prime search".
    for command in (listing, search):
        command.add_argument(
            "--prime",
            action="store_true",
            default=argparse.SUPPRESS,
            help="use Prime member prices",
        )
        command.add_argument(
            "--stores",
            type=_stores,
            metavar="CODES",
            default=argparse.SUPPRESS,
            help="only these stores, such as tj,wf,ld",
        )
    listing.add_argument(
        "--trip",
        type=_dollars,
        metavar="DOLLARS",
        default=argparse.SUPPRESS,
        help="how much another stop must save to be worth it",
    )
    return parser


def _update(console: Console, args: argparse.Namespace) -> int:
    failed = False
    everywhere = [(store, "") for store in STORE_NAMES if not sources.needs_key(store)]
    for store, chosen in args.where or everywhere:
        try:
            # The folder being updated may already have this store, or else use the one in use.
            path = args.to / f"{store.lower()}.json"
            old = Catalog.load(path) if path.exists() else _current(store)
        except CatalogError:
            old = None
        # Without a location named, stay with the one in use.
        location = chosen or (old.location_id if old else sources.DEFAULTS[store])
        try:
            with Progress(
                TextColumn("{task.description}"),
                BarColumn(),
                TimeElapsedColumn(),
                console=console,
                transient=True,
            ) as progress:
                task = progress.add_task(f"Downloading {STORE_NAMES[store]}", total=None)
                catalog = sources.download(
                    store,
                    location,
                    old,
                    lambda done, total, task=task, progress=progress: progress.update(
                        task, completed=done, total=total
                    ),
                )
            save_update(catalog, old, args.to)
        except (sources.UpdateError, OSError) as error:
            print(f"pricepal: {error}", file=sys.stderr)
            failed = True
            continue
        console.print(
            f"{catalog.title}: {len(catalog.products):,} products, prices from {catalog.as_of}",
            highlight=False,
        )
    return 2 if failed else 0


def _current(store: str) -> Catalog | None:
    exists = any((folder / f"{store.lower()}.json").exists() for folder in (USER_DATA, BUNDLED))
    return load_catalog(store) if exists else None


def _find_stores(console: Console, place: str) -> int:
    table = Table("Code", "Store", "Address")
    for code, (name, address) in sorted(trader_joes.stores().items(), key=lambda s: s[1]):
        if place.lower() in f"{name} {address}".lower():
            table.add_row(code, Text(name), Text(address))
    if not table.row_count:
        console.print(f"No Trader Joe's stores match {place!r}.", markup=False)
        return 1
    console.print(table)
    return 0


def _name(product: Product) -> Text:
    return Text(product.full_name + ("" if product.in_stock else " (out of stock)"))


def _search(console: Console, catalogs: list[Catalog], query: str, limit: int, prime: bool) -> int:
    found = False
    for catalog in catalogs:
        products = SearchIndex(catalog.products).search(query, limit=limit)
        if not products:
            console.print(f"{catalog.title}: no matches")
            continue
        found = True
        history = load_history(catalog)
        table = Table(
            title=f"{catalog.title} ({catalog.as_of})", title_justify="left", title_style="bold"
        )
        table.add_column("Price", justify="right")
        table.add_column("Per unit", justify="right")
        table.add_column("Product")
        for product in products:
            name = _name(product)
            if bargain := history.bargain(product, date.today()):
                name.append(f"  {bargain}", style="bold green")
            table.add_row(product.price_text(prime), product.unit_price_text(prime), name)
        console.print(table)
    return 0 if found else 1


def _saved_list(name: str) -> Path:
    if not name.strip() or any(c in name for c in '/\\:*?"<>|') or name.startswith("."):
        raise OSError(f"{name!r} can't be used as a list's name")
    return USER_DATA / "lists" / f"{name.strip()}.txt"


def plan_text(plan: Plan, count: int) -> str:
    """Describe a plan: its stores, cost and anything it's missing."""
    names = " + ".join(STORE_NAMES[store] for store in plan.stores)
    missing = f", missing {plan.missing} of {count}" if plan.missing else ""
    return f"{names} {money(plan.cents)}{missing}"


def _list(console: Console, catalogs: dict[str, Catalog], args: argparse.Namespace) -> int:
    text = "\n".join(args.items)
    if args.file:
        text += "\n" + args.file.read_text(encoding="utf-8")
    if args.open:
        text += "\n" + _saved_list(args.open).read_text(encoding="utf-8")
    if args.link:
        text += "\n" + shopping_list.from_link(args.link)
    items = shopping_list.parse(text)
    if not items:
        print('pricepal: the list is empty. Try: pricepal list "whole milk" eggs', file=sys.stderr)
        return 1
    indexes = {store: SearchIndex(catalog.products) for store, catalog in catalogs.items()}
    products = {store: catalog.products for store, catalog in catalogs.items()}
    basket = Basket(shopping_list.to_lines(items, indexes, products))
    if args.save:
        path = _saved_list(args.save)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(shopping_list.write(basket.lines) + "\n", encoding="utf-8")

    advice = basket.advice(list(catalogs), args.prime, args.trip)
    if advice.best is None:
        console.print("No store sells anything on this list.")
        return 1
    count = len(basket.lines)
    summary = Table("Where", "Total", "Has", title="Shopping list", title_justify="left")
    rows = [(STORE_NAMES[plan.stores[0]], plan) for plan in advice.singles]
    for kind, plan in (("Best two", advice.pair), ("Best three", advice.trio)):
        if plan:
            rows.append((f"{kind}: {' + '.join(STORE_NAMES[s] for s in plan.stores)}", plan))
    for name, plan in rows:
        style = "bold" if plan == advice.best else ""
        summary.add_row(name, money(plan.cents), f"{count - plan.missing} of {count}", style=style)
    console.print(summary)

    many = "stop" if len(advice.best.stores) == 1 else "stops"
    console.print(
        f"Best plan, with {len(advice.best.stores)} {many}: {plan_text(advice.best, count)}",
        style="bold",
        markup=False,
        highlight=False,
    )
    for store in advice.best.stores:
        table = Table(title=STORE_NAMES[store], title_justify="left", title_style="bold")
        table.add_column("Item")
        table.add_column("Buy", justify="right")
        table.add_column("Product")
        table.add_column("Total", justify="right")
        for line in basket.lines:
            cheapest = line.cheapest(advice.best.stores, args.prime)
            if cheapest and cheapest[1] == store:
                amount = line.packs(store) * line.quantity
                product: Product = line.products[store]
                table.add_row(
                    Text(line.label),
                    f"{amount} lb" if product.per_lb else str(amount),
                    _name(product),
                    money(cheapest[0]),
                )
        console.print(table)
    missing = [line.label for line in basket.lines if not line.cheapest(advice.best.stores)]
    if missing:
        console.print("Not found: " + ", ".join(missing), markup=False, highlight=False)
    if args.share:
        console.print(shopping_list.share_link(basket.lines), soft_wrap=True, highlight=False)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    console = Console()
    try:
        if args.command == "update":
            return _update(console, args)
        if args.command == "stores":
            return _find_stores(console, " ".join(args.place))
        catalogs = load_catalogs()
        if args.stores:
            catalogs = {store: catalogs[store] for store in catalogs if store in args.stores}
            if not catalogs:
                raise CatalogError("There are no prices for those stores. Run 'pricepal update'.")
        if args.command == "search":
            query = " ".join(args.query)
            return _search(console, list(catalogs.values()), query, args.limit, args.prime)
        if args.command == "list":
            return _list(console, catalogs, args)
    except (CatalogError, sources.UpdateError, OSError) as error:
        print(f"pricepal: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130

    from pricepal.app import PricePalApp

    app = PricePalApp(catalogs=catalogs, prime=args.prime, trip=args.trip, basket_path=args.basket)
    app.run()
    return app.return_code or 0
