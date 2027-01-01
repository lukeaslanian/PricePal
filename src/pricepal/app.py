"""The full-screen terminal app."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

from rich.text import Text
from textual import on
from textual.app import App, ComposeResult, SystemCommand
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, DataTable, Footer, Header, Input, Select, Static, TextArea

from pricepal import shopping_list
from pricepal.basket import Basket, Line, Plan, line_from, match
from pricepal.catalog import USER_DATA, Catalog, load_history
from pricepal.models import STORE_NAMES, Product, money
from pricepal.search import ORGANIC, STORE_BRAND, SearchIndex, line_up

HINT = "Type an item and press Enter, or press Ctrl+L to start from a whole shopping list."
TRIPS = (0, 300, 500, 1000, 2000)
_LOOSE = {"produce", "meat", "seafood"}  # Whole Foods' labels for things without a brand.


def _name(product: Product) -> str:
    brand = product.brand if product.brand.lower() not in _LOOSE else ""
    parts = [product.full_name, brand, "" if product.in_stock else "out of stock"]
    return " · ".join(part for part in parts if part)


class ResultsTable(DataTable):
    """Matches for the search. Each row is the same thing at every store that sells it."""

    BINDINGS = [Binding("enter", "select_cursor", "Add to basket")]

    def __init__(self, stores: list[str]) -> None:
        super().__init__(id="results", cursor_type="row", zebra_stripes=True)
        self.stores = stores
        self.found: list[dict[str, Product]] = []

    def show(self, found: list[dict[str, Product]], prime: bool, notes: dict[str, str]) -> None:
        row, same = self.cursor_row, found == self.found
        self.found = found
        self.clear(columns=True)
        # Share the width out, but leave the names room to be read.
        width = max(20, (self.size.width - 1) // max(1, len(self.stores)) - 2)
        for store in self.stores:
            self.add_column(STORE_NAMES[store], width=width)
        for each in found:
            cells = [self._cell(each.get(store), prime, notes, width) for store in self.stores]
            self.add_row(*cells, height=3)
        if same:
            self.move_cursor(row=row)

    @staticmethod
    def _cell(product: Product | None, prime: bool, notes: dict[str, str], width: int) -> Text:
        if product is None:
            return Text("–", style="dim")
        text = Text(product.price_text(prime), style="bold")
        if unit_price := product.unit_price_text(prime):
            text.append(f"  {unit_price}", style="not bold dim")
        if (product.store, product.sku) in notes:
            text.append(" ↓", style="green")
        name = _name(product)
        room = width * 2 - 4
        text.append("\n" + (name if len(name) <= room else name[: room - 1] + "…"), "not bold")
        return text

    @property
    def highlighted(self) -> dict[str, Product]:
        return self.found[self.cursor_row] if self.found else {}


class BasketTable(DataTable):
    BINDINGS = [
        Binding("plus,equals_sign", "app.quantity(1)", "More", key_display="+"),
        Binding("minus", "app.quantity(-1)", "Fewer", key_display="-"),
        Binding("enter,c", "app.change_line", "Change", key_display="c"),
        Binding("d,delete", "app.remove_line", "Remove", key_display="d"),
        Binding("u", "app.undo", "Undo"),
    ]


class Dialog(ModalScreen):
    BINDINGS = [Binding("escape", "dismiss_nothing", "Close")]
    CSS = """
    Dialog { align: center middle; }
    Dialog > Vertical {
        width: 90%; max-width: 100; height: 90%; max-height: 34;
        border: round $accent; background: $surface; padding: 0 1;
    }
    Dialog .hint { color: $text-muted; }
    Dialog Horizontal { height: 3; }
    Dialog Horizontal > * { width: 1fr; }
    Dialog Horizontal > Button { width: auto; margin-left: 1; }
    Dialog TextArea, Dialog DataTable { height: 1fr; }
    """

    def action_dismiss_nothing(self) -> None:
        self.dismiss(None)


class ListDialog(Dialog):
    """Type or paste a shopping list, or open a saved one."""

    BINDINGS = [Binding("ctrl+s", "use", "Use list", priority=True)]

    def __init__(self, text: str, folder: Path) -> None:
        super().__init__()
        self.text = text
        self.folder = folder

    def compose(self) -> ComposeResult:
        with Vertical() as box:
            box.border_title = "Shopping list"
            yield Static(
                "One item per line, such as: 2 whole milk, butter \\[Kerrygold], kale \\[organic] "
                "or rice \\[store brand].",
                classes="hint",
            )
            yield TextArea(self.text, id="list")
            names = sorted(path.stem for path in self.folder.glob("*.txt"))
            with Horizontal():
                yield Select([(name, name) for name in names], prompt="Open a saved list")
                yield Input(placeholder="Name to save it as", id="list-name")
            with Horizontal():
                yield Static("Ctrl+S compares the list at every store.", classes="hint")
                yield Button("Compare", variant="primary", id="use")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one(TextArea).focus()

    @on(Select.Changed)
    def open_list(self, event: Select.Changed) -> None:
        if not isinstance(event.value, str):
            return
        try:
            text = (self.folder / f"{event.value}.txt").read_text(encoding="utf-8")
        except OSError as error:
            self.notify(f"Couldn't open the list: {error}", severity="error", markup=False)
            return
        self.query_one(TextArea).text = text
        self.query_one("#list-name", Input).value = event.value

    @on(Button.Pressed, "#use")
    def action_use(self) -> None:
        text = self.query_one(TextArea).text
        name = self.query_one("#list-name", Input).value.strip()
        if name:
            if name.startswith(".") or any(c in name for c in '/\\:*?"<>|'):
                self.notify("That name has characters a file can't use.", severity="error")
                return
            try:
                self.folder.mkdir(parents=True, exist_ok=True)
                (self.folder / f"{name}.txt").write_text(text, encoding="utf-8")
            except OSError as error:
                self.notify(f"Couldn't save the list: {error}", severity="error", markup=False)
                return
        self.dismiss(text)


class ChangeDialog(Dialog):
    """Swap one line's products, or say which version to match."""

    BINDINGS = [Binding("ctrl+s", "done", "Done", priority=True)]

    def __init__(self, line: Line, indexes: dict[str, SearchIndex], prime: bool) -> None:
        super().__init__()
        self.line = line
        self.indexes = indexes
        self.prime = prime
        self.choices: list[Product] = []

    def compose(self) -> ComposeResult:
        with Vertical() as box:
            box.border_title = f"Change {self.line.label}"
            yield Static(
                "Match any version, only store brands, only organic, or type an exact brand.",
                classes="hint",
            )
            with Horizontal():
                kinds = [("Store brand", STORE_BRAND), ("Organic", ORGANIC)]
                known = self.line.prefer in (STORE_BRAND, ORGANIC)
                yield Select(
                    kinds,
                    prompt="Any version",
                    value=self.line.prefer if known else Select.NULL,
                )
                yield Input(
                    "" if known else self.line.prefer, placeholder="Exact brand", id="brand"
                )
            yield DataTable(cursor_type="row", zebra_stripes=True, id="choices")
            with Horizontal():
                yield Static("Enter picks a product. ✓ marks the current ones.", classes="hint")
                yield Button("Done", variant="primary", id="done")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one(DataTable)
        for label in ("", "Store", "Price", "Per unit", "Product"):
            table.add_column(label)
        self._refresh()
        table.focus()

    def _refresh(self, row: int = 0) -> None:
        table = self.query_one(DataTable)
        table.clear()
        self.choices = []
        for store, index in self.indexes.items():
            others = [p for s, p in self.line.products.items() if s != store]
            current = self.line.products.get(store)
            found = index.search(self.line.label, others[0] if others else None, 12)
            if current and current not in found:
                found.insert(0, current)
            for product in found:
                self.choices.append(product)
                table.add_row(
                    "✓" if product == current else "",
                    STORE_NAMES[store],
                    Text(product.price_text(self.prime), justify="right"),
                    Text(product.unit_price_text(self.prime), justify="right"),
                    Text(_name(product)),
                )
        table.move_cursor(row=row)

    @on(Select.Changed)
    @on(Input.Submitted)
    def prefer(self, event: Select.Changed | Input.Submitted) -> None:
        chosen = event.value if isinstance(event.value, str) else ""
        if isinstance(event, Select.Changed):
            if chosen:
                self.query_one(Input).value = ""
            elif self.query_one(Input).value:
                return  # Cleared to make way for a brand.
        elif chosen:
            self.query_one(Select).value = Select.NULL
        if chosen != self.line.prefer:
            # A new preference replaces what was picked under the old one.
            line = replace(self.line, prefer=chosen.strip(), picked=frozenset())
            self.line = match(line, self.indexes)
            if not self.line.products:
                self.notify("No store has that version.", severity="warning")
            self._refresh()

    @on(DataTable.RowSelected)
    def pick(self, event: DataTable.RowSelected) -> None:
        product = self.choices[event.cursor_row]
        products = dict(self.line.products)
        if products.get(product.store) == product:  # Choosing it again leaves the store out.
            del products[product.store]
        else:
            products[product.store] = product
        self.line = replace(self.line, products=products, picked=self.line.picked | {product.store})
        self._refresh(event.cursor_row)

    @on(Button.Pressed, "#done")
    def action_done(self) -> None:
        self.dismiss(self.line)


class PricePalApp(App[None]):
    TITLE = "PricePal"
    VERTICAL_BREAKPOINTS = [(0, "-short"), (32, "-tall")]
    CSS = """
    #search { margin: 0 1; }
    .-short #search { border: none; height: 1; }
    .-short Header { display: none; }
    .panel { height: 1fr; min-height: 5; border: round $surface-lighten-2; padding: 0 1; }
    .panel { border-title-color: $text; border-subtitle-color: $text-muted; }
    .panel:focus-within { border: round $accent; }
    .panel DataTable { height: 1fr; background: transparent; scrollbar-size-vertical: 1; }
    #detail { height: 1; margin: 0 2; color: $text-muted; }
    #summary { height: auto; max-height: 5; margin: 0 2; }
    """
    BINDINGS = [
        Binding("escape", "new_search", "Search"),
        Binding("ctrl+l", "shopping_list", "List", priority=True),
        Binding("ctrl+b", "focus_basket", "Basket"),
        Binding("f2", "toggle_prime", "Prime"),
        Binding("f3", "next_trip", "Trip cost"),
        Binding("f4", "export", "Export"),
        Binding("ctrl+q", "quit", "Quit"),
    ]

    def __init__(
        self, *, catalogs: dict[str, Catalog], prime: bool, trip: int, basket_path: Path
    ) -> None:
        super().__init__()
        self.catalogs = catalogs
        self.stores = list(catalogs)
        self.indexes = {s: SearchIndex(catalog.products) for s, catalog in catalogs.items()}
        self.prime = prime
        self.trip = trip
        self.basket_path = basket_path
        self.basket = Basket()
        self.undo_stack: list[list[Line]] = []
        self.bargains: dict[tuple[str, str], str] = {}
        for store, catalog in catalogs.items():
            history = load_history(catalog)
            for product in catalog.products:
                if product.sku in history.prices and (
                    note := history.bargain(product, date.today())
                ):
                    self.bargains[store, product.sku] = note

    # --- Layout ------------------------------------------------------------------------------

    def compose(self) -> ComposeResult:
        yield Header()
        yield Input(placeholder="What are you shopping for? Try flour", id="search")
        with Vertical(classes="panel", id="results-panel"):
            yield ResultsTable(self.stores)
        yield Static(HINT, id="detail", markup=False)
        with Vertical(classes="panel", id="basket-panel"):
            yield BasketTable(id="basket", cursor_type="row", zebra_stripes=True)
        yield Static(id="summary")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#basket-panel").border_title = "Basket"
        dates = {catalog.as_of for catalog in self.catalogs.values()}
        panel = self.query_one("#results-panel")
        panel.border_title = "The same thing at each store"
        panel.border_subtitle = f"prices from {min(dates)}" if dates else ""
        table = self.query_one(BasketTable)
        for label in ("Qty", "Item", *(STORE_NAMES[store] for store in self.stores)):
            table.add_column(label)
        self._load_basket()
        self._refresh_titles()
        self._refresh_basket()
        self.query_one("#search", Input).focus()

    def on_resize(self) -> None:
        self.call_after_refresh(self._refresh_results)

    def get_system_commands(self, screen: Screen) -> Iterable[SystemCommand]:
        yield from super().get_system_commands(screen)
        yield SystemCommand("Empty basket", "Remove every line (undo with u)", self.action_empty)
        yield SystemCommand(
            "Copy a link to this list", "Opens it in the web app", self.action_share
        )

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
        self._refresh_products()

    def _save(self) -> None:
        try:
            self.basket.save(self.basket_path)
        except OSError as error:
            self.notify(f"Couldn't save the basket: {error}", severity="error", markup=False)

    def _refresh_products(self) -> None:
        for old, new in self.basket.refresh(self.indexes):
            instead = f"Your basket has {new.full_name} instead." if new else "Nothing is like it."
            self.notify(
                f"{STORE_NAMES[old.store]} no longer lists {old.full_name}. {instead}",
                timeout=10,
                markup=False,
            )
        self._save()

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

    def _refresh_results(self) -> None:
        query = self.query_one("#search", Input).value
        found = line_up(self.indexes, query)
        self.query_one(ResultsTable).show(found, self.prime, self.bargains)
        self._refresh_detail()

    def _refresh_detail(self) -> None:
        detail = self.query_one("#detail", Static)
        focused = self.focused
        if isinstance(focused, BasketTable) and self.basket.lines:
            line = self.basket.lines[focused.cursor_row]
            chosen = line.cheapest(self.stores, self.prime)
            if not chosen:
                detail.update(f"No store has {line.label}. Press c to change it.")
                return
            store = chosen[1]
            packs = line.packs(store) * line.quantity
            detail.update(
                f"Cheapest at {STORE_NAMES[store]}: {packs} × "
                + self._describe(line.products[store])
            )
            return
        query = self.query_one("#search", Input).value.strip()
        row = self.query_one(ResultsTable).highlighted
        if not row:
            detail.update(f"Nothing matches '{query}'." if query else HINT)
            return
        notes = [
            f"{STORE_NAMES[s]}: {note}"
            for s, p in row.items()
            if (note := self.bargains.get((s, p.sku)))
        ]
        sales = [
            f"{STORE_NAMES[s]}: on sale, was {money(p.regular_cents)}"
            for s, p in row.items()
            if p.regular_cents and p.regular_cents > p.cents
        ]
        detail.update("  ·  ".join(notes + sales) or "Enter adds this row to your basket.")

    def _describe(self, product: Product) -> str:
        parts = [product.price_text(self.prime), _name(product)]
        if unit_price := product.unit_price_text(self.prime):
            parts.append(unit_price)
        if note := self.bargains.get((product.store, product.sku)):
            parts.append(note)
        return "  ·  ".join(parts)

    def _refresh_basket(self, cursor: int | None = None) -> None:
        table = self.query_one(BasketTable)
        row = table.cursor_row if cursor is None else cursor
        table.clear()
        for line in self.basket.lines:
            cheapest = line.cheapest(self.stores, self.prime)
            cells = []
            for store in self.stores:
                total = line.total(store, self.prime)
                if total is None:
                    cells.append(Text("–", style="dim", justify="right"))
                    continue
                best = cheapest is not None and total == cheapest[0]
                style = "bold green" if best else ""
                cells.append(Text(money(total), style=style, justify="right"))
            label = Text(line.label)
            if line.prefer:
                label.append(f" ({line.prefer})", style="dim")
            table.add_row(Text(str(line.quantity), justify="right"), label, *cells)
        if self.basket.lines:
            table.move_cursor(row=max(0, min(row, len(self.basket.lines) - 1)))
        self.query_one("#summary", Static).update(self._summary())
        self._refresh_detail()

    def _summary(self) -> Text:
        if not self.basket.lines:
            return Text("Your basket is empty.", style="dim")
        count = len(self.basket.lines)
        advice = self.basket.advice(self.stores, self.prime, self.trip)
        if advice.best is None:
            return Text("No store has anything in this basket.")

        def describe(plan: Plan) -> str:
            names = " + ".join(STORE_NAMES[store] for store in plan.stores)
            missing = f" (missing {plan.missing} of {count})" if plan.missing else ""
            return f"{names} {money(plan.cents)}{missing}"

        text = Text()
        text.append(f"Go to {describe(advice.best)}", style="bold")
        text.append(f"\nOne store: {'  ·  '.join(map(describe, advice.singles))}")
        more = [
            f"{label}: {describe(plan)}"
            for label, plan in (("Best two", advice.pair), ("Best three", advice.trio))
            if plan
        ]
        text.append("\n" + "   ".join([*more, f"Another stop must save {money(self.trip)} (F3)"]))
        return text

    # --- Searching and adding ----------------------------------------------------------------

    @on(Input.Changed, "#search")
    def search_changed(self) -> None:
        self._refresh_results()

    @on(Input.Submitted, "#search")
    def search_submitted(self) -> None:
        table = self.query_one(ResultsTable)
        if table.found:
            table.focus()

    @on(DataTable.RowHighlighted)
    def row_highlighted(self) -> None:
        if len(self.screen_stack) == 1:
            self._refresh_detail()

    def on_descendant_focus(self) -> None:
        if len(self.screen_stack) == 1:
            self._refresh_detail()

    @on(DataTable.RowSelected, "#results")
    def add_row(self) -> None:
        row = self.query_one(ResultsTable).highlighted
        if not row:
            return
        label = self.query_one("#search", Input).value.strip()
        line = line_from(label, row, self.indexes)
        self._change_basket([*self.basket.lines, line], cursor=len(self.basket.lines))
        self.notify(f"Added {label}", timeout=2, markup=False)
        self.action_new_search()

    def action_new_search(self) -> None:
        search = self.query_one("#search", Input)
        search.value = ""
        search.focus()

    # --- Shopping lists ----------------------------------------------------------------------

    def action_shopping_list(self) -> None:
        if len(self.screen_stack) > 1:
            return

        def use(text: str | None) -> None:
            if text is None:
                return
            products = {store: catalog.products for store, catalog in self.catalogs.items()}
            lines = shopping_list.to_lines(shopping_list.parse(text), self.indexes, products)
            self._change_basket(lines, cursor=0)
            self.action_focus_basket()

        text = shopping_list.write(self.basket.lines)
        self.push_screen(ListDialog(text, USER_DATA / "lists"), use)

    def action_share(self) -> None:
        if not self.basket.lines:
            self.notify("Your basket is empty, so there is nothing to share.")
            return
        self.copy_to_clipboard(shopping_list.share_link(self.basket.lines))
        self.notify("Copied a link that opens this list in the web app.")

    # --- Editing the basket ------------------------------------------------------------------

    def action_focus_basket(self) -> None:
        self.query_one(BasketTable).focus()

    def _edit(self, change: Line) -> None:
        row = self.query_one(BasketTable).cursor_row
        if change != self.basket.lines[row]:
            lines = list(self.basket.lines)
            lines[row] = change
            self._change_basket(lines)

    def action_quantity(self, change: int) -> None:
        if self.basket.lines:
            line = self.basket.lines[self.query_one(BasketTable).cursor_row]
            self._edit(replace(line, quantity=max(1, line.quantity + change)))

    def action_change_line(self) -> None:
        if not self.basket.lines or len(self.screen_stack) > 1:
            return

        def done(line: Line | None) -> None:
            if line:
                self._edit(line)

        line = self.basket.lines[self.query_one(BasketTable).cursor_row]
        self.push_screen(ChangeDialog(line, self.indexes, self.prime), done)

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
        self._set_lines(self.undo_stack.pop())

    # --- Settings and export -----------------------------------------------------------------

    def action_toggle_prime(self) -> None:
        self.prime = not self.prime
        self._refresh_titles()
        self._refresh_results()
        self._refresh_basket()

    def action_next_trip(self) -> None:
        self.trip = next((amount for amount in TRIPS if amount > self.trip), TRIPS[0])
        self._refresh_basket()

    def action_export(self) -> None:
        if not self.basket.lines:
            self.notify("Your basket is empty, so there is nothing to export.")
            return
        path = Path.cwd() / f"pricepal-basket-{datetime.now():%Y-%m-%d-%H%M%S}.csv"
        try:
            self.basket.export_csv(path, self.stores, self.prime)
        except OSError as error:
            self.notify(f"Couldn't export: {error}", severity="error", markup=False)
            return
        self.notify(f"Exported to {path}", markup=False)
