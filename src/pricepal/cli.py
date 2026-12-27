"""Command line entry point."""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from platformdirs import user_data_path
from rich.console import Console
from rich.table import Table
from rich.text import Text

from pricepal import __version__
from pricepal.catalog import (
    DEFAULT_TJ,
    DEFAULT_TJ_LOCATION,
    DEFAULT_WF,
    TJ_LOCATIONS,
    CatalogError,
    load_trader_joes,
    load_whole_foods,
)
from pricepal.importers import import_trader_joes, import_whole_foods
from pricepal.models import STORE_NAMES, TJ, WF, Product
from pricepal.search import SearchIndex


def _iso_date(value: str) -> str:
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} is not a YYYY-MM-DD date") from None


def _positive(value: str) -> int:
    if not value.isdecimal() or int(value) < 1:
        raise argparse.ArgumentTypeError("must be a whole number of at least 1")
    return int(value)


def _catalog_options(suppress_defaults: bool = False) -> argparse.ArgumentParser:
    catalogs = argparse.ArgumentParser(add_help=False)
    catalogs.add_argument(
        "--tj", type=Path, default=DEFAULT_TJ, metavar="CSV", help="Trader Joe's catalog to use"
    )
    catalogs.add_argument(
        "--wf", type=Path, default=DEFAULT_WF, metavar="CSV", help="Whole Foods catalog to use"
    )
    catalogs.add_argument(
        "--location",
        choices=TJ_LOCATIONS,
        default=DEFAULT_TJ_LOCATION,
        help="Trader Joe's location: "
        + ", ".join(f"{code} {name}" for code, name in TJ_LOCATIONS.items())
        + " (default: "
        + DEFAULT_TJ_LOCATION
        + ")",
    )
    catalogs.add_argument("--prime", action="store_true", help="use Prime member prices")
    if suppress_defaults:
        # A subcommand's defaults would otherwise overwrite options given before its name.
        for action in catalogs._actions:
            action.default = argparse.SUPPRESS
    return catalogs


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pricepal",
        description="Compare Trader Joe's and Whole Foods prices. Run with no command for the app.",
        parents=[_catalog_options()],
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--basket",
        type=Path,
        default=user_data_path("pricepal", appauthor=False) / "basket.json",
        metavar="FILE",
        help="where the basket is saved (default: %(default)s)",
    )
    commands = parser.add_subparsers(dest="command", metavar="command")

    search = commands.add_parser(
        "search",
        parents=[_catalog_options(suppress_defaults=True)],
        help="print matches from both stores and exit",
    )
    search.add_argument("query", nargs="+")
    search.add_argument("-n", "--limit", type=_positive, default=5, help="matches per store")

    tj = commands.add_parser("import-tj", help="condense a traderjoesprices.com dump.csv")
    tj.add_argument("source", type=Path)
    tj.add_argument("destination", type=Path)

    wf = commands.add_parser("import-wf", help="convert text copied from a Whole Foods listing")
    wf.add_argument("source", type=Path)
    wf.add_argument("destination", type=Path)
    wf.add_argument(
        "--date",
        type=_iso_date,
        default=date.today().isoformat(),
        help="when the text was copied, as YYYY-MM-DD (default: today)",
    )
    return parser


def _print_matches(console: Console, store: str, products: list[Product], prime: bool) -> None:
    if not products:
        console.print(f"{STORE_NAMES[store]}: no matches")
        return
    table = Table(title=STORE_NAMES[store], title_justify="left", title_style="bold")
    table.add_column("Price", justify="right")
    table.add_column("Per unit", justify="right")
    table.add_column("Product")
    for product in products:
        table.add_row(
            product.price_text(prime),
            product.unit_price_text(prime) or "",
            Text(product.name + ("" if product.in_stock else " (out of stock)")),
        )
    console.print(table)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    console = Console()
    try:
        if args.command == "import-tj":
            rows = import_trader_joes(args.source, args.destination)
            console.print(f"Wrote {rows:,} Trader Joe's prices to {args.destination}")
            return 0
        if args.command == "import-wf":
            count = import_whole_foods(args.source, args.destination, args.date)
            console.print(f"Wrote {count:,} Whole Foods products to {args.destination}")
            return 0

        tj_products, tj_date = load_trader_joes(args.tj, args.location)
        wf_products, wf_date = load_whole_foods(args.wf)
        if args.command == "search":
            query = " ".join(args.query)
            tj_matches = SearchIndex(tj_products).search(query, limit=args.limit)
            wf_matches = SearchIndex(wf_products).search(query, limit=args.limit)
            _print_matches(console, TJ, tj_matches, args.prime)
            _print_matches(console, WF, wf_matches, args.prime)
            console.print(f"Prices from {tj_date} (Trader Joe's) and {wf_date} (Whole Foods).")
            return 0 if tj_matches or wf_matches else 1
    except (CatalogError, OSError, UnicodeDecodeError) as error:
        print(f"pricepal: {error}", file=sys.stderr)
        return 2

    from pricepal.app import PricePalApp

    app = PricePalApp(
        tj_products=tj_products,
        wf_products=wf_products,
        tj_date=tj_date,
        wf_date=wf_date,
        tj_path=args.tj,
        location=args.location,
        prime=args.prime,
        basket_path=args.basket,
    )
    app.run()
    return app.return_code or 0
