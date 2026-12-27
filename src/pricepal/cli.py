"""Command line entry point."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from rich.console import Console
from rich.progress import BarColumn, Progress, TextColumn, TimeElapsedColumn
from rich.table import Table
from rich.text import Text

from pricepal import __version__, update
from pricepal.catalog import USER_DATA, Catalog, CatalogError, load_catalog
from pricepal.models import STORE_NAMES, TJ, WF
from pricepal.search import SearchIndex


def _positive(value: str) -> int:
    if not value.isdecimal() or int(value) < 1:
        raise argparse.ArgumentTypeError("must be a whole number of at least 1")
    return int(value)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pricepal",
        description="Compare Trader Joe's and Whole Foods prices. Run with no command for the app.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--prime", action="store_true", help="use Prime member prices")
    parser.add_argument(
        "--basket",
        type=Path,
        default=USER_DATA / "basket.json",
        metavar="FILE",
        help="where the basket is saved (default: %(default)s)",
    )
    commands = parser.add_subparsers(dest="command", metavar="command")

    refresh = commands.add_parser("update", help="download today's prices")
    refresh.add_argument(
        "--tj-store", metavar="CODE", help="Trader Joe's store code; see 'pricepal stores'"
    )
    refresh.add_argument(
        "--wf-store",
        metavar="NAME",
        help="last part of the store's address on wholefoodsmarket.com/stores, such as hstreet",
    )
    refresh.add_argument("--only", choices=("tj", "wf"), help="update one store (default: both)")
    refresh.add_argument("--to", type=Path, default=USER_DATA, help=argparse.SUPPRESS)

    stores = commands.add_parser("stores", help="find a Trader Joe's store code")
    stores.add_argument("place", nargs="+", help="part of a store's name or address")

    search = commands.add_parser("search", help="print matches from both stores and exit")
    search.add_argument("query", nargs="+")
    search.add_argument("-n", "--limit", type=_positive, default=5, help="matches per store")
    # Suppressed so that leaving it out here doesn't undo "pricepal --prime search".
    search.add_argument(
        "--prime", action="store_true", default=argparse.SUPPRESS, help="use Prime member prices"
    )
    return parser


def _update(console: Console, args: argparse.Namespace) -> int:
    failed = False
    for store, chosen in ((TJ, args.tj_store), (WF, args.wf_store)):
        if args.only and args.only != store.lower():
            continue
        try:
            # Without a store named, stay with the one in use.
            location = chosen or load_catalog(store).location_id
            with Progress(
                TextColumn("{task.description}"),
                BarColumn(),
                TimeElapsedColumn(),
                console=console,
                transient=True,
            ) as progress:
                task = progress.add_task(f"Downloading {STORE_NAMES[store]}", total=None)
                if store == TJ:
                    catalog = update.download_trader_joes(location)
                else:
                    catalog = update.download_whole_foods(
                        location,
                        lambda done, total, task=task, progress=progress: progress.update(
                            task, completed=done, total=total
                        ),
                    )
            catalog.save(args.to)
        except (CatalogError, update.UpdateError, OSError) as error:
            print(f"pricepal: {error}", file=sys.stderr)
            failed = True
            continue
        console.print(
            f"{catalog.title}: {len(catalog.products):,} products, prices from {catalog.as_of}",
            highlight=False,
        )
    return 2 if failed else 0


def _stores(console: Console, place: str) -> int:
    table = Table("Code", "Store", "Address")
    for code, (name, address) in sorted(update.trader_joes_stores().items(), key=lambda s: s[1]):
        if place.lower() in f"{name} {address}".lower():
            table.add_row(code, Text(name), Text(address))
    if not table.row_count:
        console.print(f"No Trader Joe's stores match {place!r}.", markup=False)
        return 1
    console.print(table)
    return 0


def _search(console: Console, catalogs: list[Catalog], query: str, limit: int, prime: bool) -> int:
    found = False
    for catalog in catalogs:
        products = SearchIndex(catalog.products).search(query, limit=limit)
        if not products:
            console.print(f"{catalog.title}: no matches")
            continue
        found = True
        table = Table(
            title=f"{catalog.title} ({catalog.as_of})", title_justify="left", title_style="bold"
        )
        table.add_column("Price", justify="right")
        table.add_column("Per unit", justify="right")
        table.add_column("Product")
        for product in products:
            table.add_row(
                product.price_text(prime),
                product.unit_price_text(prime),
                Text(product.full_name + ("" if product.in_stock else " (out of stock)")),
            )
        console.print(table)
    return 0 if found else 1


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    console = Console()
    try:
        if args.command == "update":
            return _update(console, args)
        if args.command == "stores":
            return _stores(console, " ".join(args.place))
        tj, wf = load_catalog(TJ), load_catalog(WF)
        if args.command == "search":
            return _search(console, [tj, wf], " ".join(args.query), args.limit, args.prime)
    except (CatalogError, update.UpdateError) as error:
        print(f"pricepal: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130

    from pricepal.app import PricePalApp

    app = PricePalApp(tj=tj, wf=wf, prime=args.prime, basket_path=args.basket)
    app.run()
    return app.return_code or 0
