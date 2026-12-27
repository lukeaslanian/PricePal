"""The full-screen terminal app."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

from rich.text import Text
from textual import on
from textual.app import App, ComposeResult, SystemCommand
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import Screen
from textual.widgets import DataTable, Footer, Header, Input, Static

from pricepal.basket import Basket, Line
from pricepal.catalog import TJ_LOCATIONS, CatalogError, load_trader_joes
from pricepal.models import STORE_NAMES, TJ, WF, Product, money
from pricepal.search import SearchIndex

HINT = "Type an item, then press Enter to choose a match at each store."


class ResultsTable(DataTable):
    """Search matches from one store."""

    BINDINGS = [
        Binding("enter", "select_cursor", "Choose"),
        Binding("s", "app.skip_store", "Skip store"),
    ]

    def __init__(self, store: str) -> None:
        super().__init__(id=store.lower(), cursor_type="row", zebra_stripes=True)
        self.store = store
        self.products: list[Product] = []

    def on_mount(self) -> None:
        self.add_column("Price", key="price", width=8)
        self.add_column("Product", key="product")

    def show(self, products: list[Product], prime: bool) -> None:
        self.products = products
        self.clear()
        for product in products:
            name = Text(product.name)
            if not product.in_stock:
                name.append(" (out of stock)", style="dim")
            self.add_row(Text(product.price_text(prime), justify="right"), name)

    @property
    def highlighted(self) -> Product | None:
        return self.products[self.cursor_row] if self.products else None


class BasketTable(DataTable):
    BINDINGS = [
        Binding("plus,equals_sign", "app.quantity(1)", "More", key_display="+"),
        Binding("minus", "app.quantity(-1)", "Fewer", key_display="-"),
        Binding("d,delete", "app.remove_line", "Remove", key_display="d"),
        Binding("u", "app.undo", "Undo"),
    ]


class PricePalApp(App[None]):
    TITLE = "PricePal"
    HORIZONTAL_BREAKPOINTS = [(0, "-narrow"), (70, "-wide")]
    VERTICAL_BREAKPOINTS = [(0, "-short"), (32, "-tall")]
    CSS = """
    #search { margin: 0 1; }
    .-short #search { border: none; height: 1; }
    .-short Header { display: none; }
    #results { height: 1fr; min-height: 5; }
    .-narrow #results { layout: vertical; }
    .panel { width: 1fr; height: 1fr; border: round $surface-lighten-2; padding: 0 1; }
    .panel { border-title-color: $text; border-subtitle-color: $text-muted; }
    .panel:focus-within { border: round $accent; }
    .panel DataTable { height: 1fr; background: transparent; overflow-x: hidden; }
    .panel DataTable { scrollbar-size-vertical: 1; }
    #detail { height: 1; margin: 0 2; color: $text-muted; }
    #basket-panel { height: 1fr; min-height: 5; }
    #summary { height: auto; margin: 0 2; }
    """
    BINDINGS = [
        Binding("escape", "new_search", "Search"),
        Binding("ctrl+b", "focus_basket", "Basket"),
        Binding("f2", "toggle_prime", "Prime prices"),
        Binding("f3", "next_location", "TJ location"),
        Binding("f4", "export", "Export CSV"),
        Binding("ctrl+q", "quit", "Quit"),
    ]

    def __init__(
        self,
        *,
        tj_products: list[Product],
        wf_products: list[Product],
        tj_date: str,
        wf_date: str,
        tj_path: Path,
        location: str,
        prime: bool,
        basket_path: Path,
    ) -> None:
        super().__init__()
        self.tj_products = tj_products
        self.indexes = {TJ: SearchIndex(tj_products), WF: SearchIndex(wf_products)}
        self.tj_date = tj_date
        self.wf_date = wf_date
        self.tj_path = tj_path
        self.location = location
        self.prime = prime
        self.basket_path = basket_path
        self.basket = Basket()
        self.chosen_tj: Product | None = None
        self.undo_stack: list[list[Line]] = []

    # --- Layout ------------------------------------------------------------------------------

    def compose(self) -> ComposeResult:
        yield Header()
        yield Input(placeholder="What are you shopping for? Try carrots", id="search")
        with Horizontal(id="results"):
            for store in (TJ, WF):
                with Vertical(classes="panel", id=f"{store.lower()}-panel"):
                    yield ResultsTable(store)
        yield Static(HINT, id="detail", markup=False)
        with Vertical(classes="panel", id="basket-panel"):
            yield BasketTable(id="basket", cursor_type="row", zebra_stripes=True)
        yield Static(id="summary")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#basket-panel").border_title = "Basket"
        table = self.query_one(BasketTable)
        for label in ("Qty", "Item", "Cheaper", "Trader Joe's", "Whole Foods"):
            table.add_column(label)
        self._load_basket()
        self._refresh_titles()
        self._refresh_basket()
        self.query_one(Input).focus()

    def get_system_commands(self, screen: Screen) -> Iterable[SystemCommand]:
        yield from super().get_system_commands(screen)
        yield SystemCommand("Empty basket", "Remove every line (undo with u)", self.action_empty)

    # --- Basket storage ----------------------------------------------------------------------

    def _load_basket(self) -> None:
        if not self.basket_path.exists():
            return
        try:
            self.basket = Basket.load(self.basket_path)
        except (OSError, ValueError):
            aside = self.basket_path.with_suffix(f".unreadable-{datetime.now():%Y%m%d%H%M%S}")
            try:
                self.basket_path.replace(aside)
                message = f"Your saved basket couldn't be read. It was moved to {aside}"
            except OSError:
                message = f"Your saved basket at {self.basket_path} couldn't be read."
            self.notify(message, severity="error", timeout=10, markup=False)
            return
        self._reprice()

    def _save(self) -> None:
        try:
            self.basket.save(self.basket_path)
        except OSError as error:
            self.notify(f"Couldn't save the basket: {error}", severity="error", markup=False)

    def _reprice(self) -> None:
        missing = self.basket.reprice_tj(self.tj_products)
        if missing:
            self.notify(
                f"Not sold at this Trader Joe's, so keeping the old price: {missing}",
                severity="warning",
            )

    def _change_basket(self, lines: list[Line], cursor: int | None = None) -> None:
        self.undo_stack.append(self.basket.lines)
        self._set_lines(lines, cursor)

    def _set_lines(self, lines: list[Line], cursor: int | None = None) -> None:
        self.basket.lines = lines
        self._save()
        self._refresh_basket(cursor)

    # --- Drawing -----------------------------------------------------------------------------

    def _refresh_titles(self) -> None:
        self.sub_title = "Prime prices" if self.prime else "Regular prices"
        place = TJ_LOCATIONS.get(self.location, self.location)
        self.query_one("#tj-panel").border_title = f"Trader Joe's, {place}"
        self.query_one("#tj-panel").border_subtitle = f"prices from {self.tj_date}"
        self.query_one("#wf-panel").border_title = "Whole Foods"
        self.query_one("#wf-panel").border_subtitle = f"prices from {self.wf_date}"

    def _refresh_results(self) -> None:
        query = self.query_one(Input).value
        for table in self.query(ResultsTable):
            like = self.chosen_tj if table.store == WF else None
            table.show(self.indexes[table.store].search(query, like=like), self.prime)
        self._refresh_detail()

    def _refresh_detail(self) -> None:
        detail = self.query_one("#detail", Static)
        focused = self.focused
        if isinstance(focused, BasketTable) and self.basket.lines:
            # Narrow terminals cut off the basket's last columns, so spell the line out here.
            line = self.basket.lines[focused.cursor_row]
            detail.update(
                "  ·  ".join(
                    f"{product.store} {product.price_text(self.prime)} {product.name}"
                    for product in (line.tj, line.wf)
                    if product
                )
            )
            return
        product = focused.highlighted if isinstance(focused, ResultsTable) else None
        if product is None:
            query = self.query_one(Input).value.strip()
            found = any(table.products for table in self.query(ResultsTable))
            detail.update(f"Nothing matches '{query}'." if query and not found else HINT)
            return
        parts = [f"{product.price_text(self.prime)}  {product.name}"]
        if unit_price := product.unit_price_text(self.prime):
            parts.append(unit_price)
        if product.regular_cents and product.regular_cents > product.cents:
            parts.append(f"on sale, was {money(product.regular_cents)}")
        if product.prime_cents and not self.prime:
            parts.append(f"{money(product.prime_cents)} with Prime")
        if product.history:
            last = product.history[-1]
            parts.append(f"was {money(last.cents)} until {last.last_seen}")
        detail.update("  ·  ".join(parts))

    def _refresh_basket(self, cursor: int | None = None) -> None:
        table = self.query_one(BasketTable)
        row = table.cursor_row if cursor is None else cursor
        table.clear()
        for line in self.basket.lines:
            table.add_row(
                Text(str(line.quantity), justify="right"),
                Text(line.label),
                self._cheaper_cell(line),
                self._product_cell(line.tj, line.tj_total()),
                self._product_cell(line.wf, line.wf_total(self.prime)),
            )
        if self.basket.lines:
            table.move_cursor(row=max(0, min(row, len(self.basket.lines) - 1)))
        self.query_one("#summary", Static).update(self._summary())
        self._refresh_detail()

    def _product_cell(self, product: Product | None, total: int | None) -> Text:
        if product is None or total is None:
            return Text("not chosen", style="dim")
        name = product.name if len(product.name) <= 34 else product.name[:33] + "…"
        rate = f" ({product.price_text(self.prime)})" if product.per_lb else ""
        return Text(f"{money(total)}{rate}  {name}")

    def _cheaper_cell(self, line: Line) -> Text:
        difference = line.difference(self.prime)
        if difference is None:
            return Text("-", style="dim")
        if difference == 0:
            return Text("Same")
        store = TJ if difference > 0 else WF
        return Text(f"{store} by {money(abs(difference))}", style="bold")

    def _summary(self) -> Text:
        if not self.basket.lines:
            return Text("Your basket is empty.", style="dim")
        summary = self.basket.summary(self.prime)
        text = Text()
        if summary.compared:
            text.append(f"Trader Joe's {money(summary.tj)}   Whole Foods {money(summary.wf)}   ")
            if summary.cheaper:
                gap = abs(summary.tj - summary.wf)
                text.append(f"{STORE_NAMES[summary.cheaper]} is {money(gap)} cheaper", style="bold")
            else:
                text.append("Both stores cost the same", style="bold")
            if summary.split < min(summary.tj, summary.wf):
                text.append(f"   Best of both {money(summary.split)}")
        else:
            text.append("Nothing to compare yet. Choose a product at both stores.")
        notes = []
        one_store = len(self.basket.lines) - summary.compared
        if one_store:
            cost = money(summary.tj_only + summary.wf_only)
            notes.append(f"{one_store} at one store only, not in the totals ({cost})")
        if any(line.wf and line.wf.per_lb for line in self.basket.lines):
            notes.append("/lb items: set Qty to pounds")
        if notes:
            text.append("\n" + "  ·  ".join(notes), style="dim")
        return text

    # --- Searching and choosing --------------------------------------------------------------

    @on(Input.Changed, "#search")
    def search_changed(self) -> None:
        self.chosen_tj = None
        self._refresh_results()

    @on(Input.Submitted, "#search")
    def search_submitted(self) -> None:
        self.chosen_tj = None
        self._refresh_results()
        for table in self.query(ResultsTable):
            if table.products:
                table.focus()
                return

    @on(DataTable.RowHighlighted)
    def row_highlighted(self) -> None:
        self._refresh_detail()

    def on_descendant_focus(self) -> None:
        self._refresh_detail()

    @on(DataTable.RowSelected, "#tj, #wf")
    def product_chosen(self, event: DataTable.RowSelected) -> None:
        table = event.data_table
        assert isinstance(table, ResultsTable)
        self._choose(table.store, table.highlighted)

    def action_skip_store(self) -> None:
        if isinstance(self.focused, ResultsTable):
            self._choose(self.focused.store, None)

    def _choose(self, store: str, product: Product | None) -> None:
        wf_table = self.query_one("#wf", ResultsTable)
        if store == TJ:
            self.chosen_tj = product
            query = self.query_one(Input).value
            wf_table.show(self.indexes[WF].search(query, like=product), self.prime)
            if wf_table.products:
                wf_table.focus()
                return
            product = None

        if self.chosen_tj is None and product is None:
            self.notify("Skipped at both stores, so nothing was added.")
        else:
            line = Line(self.query_one(Input).value.strip(), self.chosen_tj, product)
            self._change_basket([*self.basket.lines, line], cursor=len(self.basket.lines))
            self.notify(f"Added {line.label}", timeout=2, markup=False)
        self.action_new_search()

    def action_new_search(self) -> None:
        search = self.query_one(Input)
        self.chosen_tj = None
        search.value = ""
        search.focus()

    # --- Editing the basket ------------------------------------------------------------------

    def action_focus_basket(self) -> None:
        self.query_one(BasketTable).focus()

    def action_quantity(self, change: int) -> None:
        if self.basket.lines:
            edited = Basket(list(self.basket.lines))
            edited.change_quantity(self.query_one(BasketTable).cursor_row, change)
            if edited.lines != self.basket.lines:
                self._change_basket(edited.lines)

    def action_remove_line(self) -> None:
        if self.basket.lines:
            row = self.query_one(BasketTable).cursor_row
            self._change_basket(self.basket.lines[:row] + self.basket.lines[row + 1 :])

    def action_empty(self) -> None:
        if self.basket.lines:
            self._change_basket([])

    def action_undo(self) -> None:
        if not self.undo_stack:
            self.notify("Nothing to undo.")
            return
        self.basket.lines = self.undo_stack.pop()
        # The location may have changed since, so bring the restored lines up to date.
        self._reprice()
        self._set_lines(self.basket.lines)

    # --- Settings and export -----------------------------------------------------------------

    def action_toggle_prime(self) -> None:
        self.prime = not self.prime
        self._refresh_titles()
        self._redraw_prices()

    def action_next_location(self) -> None:
        codes = list(TJ_LOCATIONS)
        code = codes[(codes.index(self.location) + 1) % len(codes)]
        try:
            self.tj_products, self.tj_date = load_trader_joes(self.tj_path, code)
        except CatalogError as error:
            self.notify(str(error), severity="error", markup=False)
            return
        self.location = code
        self.indexes[TJ] = SearchIndex(self.tj_products)
        # Lines are immutable, but the undo stack shares this list, so edit a copy.
        self.basket.lines = list(self.basket.lines)
        self._reprice()
        self._save()
        self._refresh_titles()
        self._redraw_prices()

    def _redraw_prices(self) -> None:
        """Redraw everything without losing the place in a half-finished choice."""
        rows = {table: table.cursor_row for table in self.query(ResultsTable)}
        if self.chosen_tj:
            sku = self.chosen_tj.sku
            self.chosen_tj = next((p for p in self.tj_products if p.sku == sku), self.chosen_tj)
        self._refresh_results()
        for table, row in rows.items():
            table.move_cursor(row=row)
        self._refresh_basket()

    def action_export(self) -> None:
        if not self.basket.lines:
            self.notify("Your basket is empty, so there is nothing to export.")
            return
        path = Path.cwd() / f"pricepal-basket-{datetime.now():%Y-%m-%d-%H%M%S}.csv"
        try:
            self.basket.export_csv(path, self.prime)
        except OSError as error:
            self.notify(f"Couldn't export: {error}", severity="error", markup=False)
            return
        self.notify(f"Exported to {path}", markup=False)
