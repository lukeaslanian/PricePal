import csv
from dataclasses import replace

import pytest
from textual.widgets import DataTable, Input, Select, TextArea

from pricepal.app import BasketTable, ChangeDialog, ListDialog, PricePalApp, ResultsTable
from pricepal.basket import Basket
from pricepal.models import LD, TJ, WF


@pytest.fixture
def make_app(catalogs, tmp_path):
    def make(**overrides):
        options = {
            "catalogs": catalogs,
            "prime": False,
            "trip": 500,
            "basket_path": tmp_path / "basket.json",
        }
        return PricePalApp(**(options | overrides))

    return make


async def test_add_edit_undo_and_reopen(make_app):
    app = make_app()
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.press(*"flour", "enter")
        assert app.focused.id == "results"
        await pilot.press("enter")
        assert app.focused.id == "search"
        assert app.focused.value == ""
        [line] = app.basket.lines
        assert line.label == "flour"
        assert "All" in line.products[TJ].name
        assert {TJ, WF, LD} <= set(line.products)

        await pilot.press("ctrl+b")
        await pilot.pause()
        assert "Cheapest at" in str(app.query_one("#detail").render())
        assert "Go to" in str(app.query_one("#summary").render())
        await pilot.press("plus", "plus", "minus")
        assert app.basket.lines[0].quantity == 2
        await pilot.press("minus", "minus", "minus")
        assert app.basket.lines[0].quantity == 1
        await pilot.press("d")
        assert app.basket.lines == []
        await pilot.press("u")
        assert app.basket.lines == [line]

    reopened = make_app()
    async with reopened.run_test():
        assert reopened.basket.lines == [line]


async def test_start_from_a_list_and_save_it(make_app, user_data):
    app = make_app()
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.press("ctrl+l")
        assert isinstance(app.screen, ListDialog)
        app.screen.query_one(TextArea).text = "2 whole milk\nbutter [Kerrygold]\nzzzzqqq"
        app.screen.query_one("#list-name", Input).value = "week"
        await pilot.press("ctrl+s")
        await pilot.pause()
        milk, butter, nothing = app.basket.lines
        assert milk.quantity == 2
        assert {p.brand.lower() for p in butter.products.values()} == {"kerrygold"}
        assert nothing.products == {}
        assert "missing 1 of 3" in str(app.query_one("#summary").render())

        await pilot.press("ctrl+l")
        assert app.screen.query_one(TextArea).text.startswith("whole milk x2\nbutter [Kerrygold]")
        app.screen.query_one(TextArea).text = ""
        app.screen.query_one(Select).value = "week"
        await pilot.pause()
        assert app.screen.query_one(TextArea).text.startswith("2 whole milk")
        await pilot.press("escape")
        assert len(app.basket.lines) == 3


async def test_change_a_line(make_app):
    app = make_app()
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.press(*"eggs", "enter", "enter", "ctrl+b", "c")
        await pilot.pause()
        assert isinstance(app.screen, ChangeDialog)
        app.screen.query_one(Select).value = "organic"
        await pilot.pause()
        app.screen.query_one("#choices", DataTable).focus()
        await pilot.press("home", "enter", "ctrl+s")
        await pilot.pause()
        [line] = app.basket.lines
        assert line.prefer == "organic"
        assert all("rganic" in p.name for s, p in line.products.items() if s != TJ)
        assert line.picked == {TJ}

        before = line
        await pilot.press("c", "escape")
        assert app.basket.lines == [before]
        await pilot.press("c")
        await pilot.pause()
        brand = app.screen.query_one("#brand", Input)
        brand.value = "vital farms"
        brand.focus()
        await pilot.press("enter")
        await pilot.pause()
        await pilot.press("ctrl+s")
        await pilot.pause()
        [line] = app.basket.lines
        assert line.prefer == "vital farms"
        assert set(line.products) <= {"WF", "WG", "HT", "LD", "HM"}


async def test_no_matches_and_empty_basket_are_harmless(make_app):
    app = make_app()
    async with app.run_test() as pilot:
        await pilot.press(*"zzzzqqq", "enter")
        assert app.focused.id == "search"
        await pilot.press("ctrl+b", "plus", "d", "c", "u", "f2", "f3", "f4")
        assert app.basket.lines == []
        assert app.trip == 1000


async def test_saved_basket_gets_current_prices(make_app, catalogs):
    app = make_app()
    async with app.run_test() as pilot:
        await pilot.press(*"carrots", "enter", "enter")
        old = app.basket.lines[0].products[TJ]

    dearer = [replace(p, cents=p.cents + 100) for p in catalogs[TJ].products]
    reopened = make_app(catalogs=catalogs | {TJ: replace(catalogs[TJ], products=dearer)})
    async with reopened.run_test():
        assert reopened.basket.lines[0].products[TJ].cents == old.cents + 100


async def test_switching_prices_keeps_the_place(make_app):
    app = make_app()
    async with app.run_test() as pilot:
        await pilot.press(*"cheese", "enter", "down", "down")
        table = app.query_one(ResultsTable)
        before = table.highlighted
        await pilot.press("f2")
        await pilot.pause()
        assert app.prime
        assert table.highlighted == before


async def test_unreadable_basket_is_set_aside(make_app, tmp_path):
    (tmp_path / "basket.json").write_text("not json")
    app = make_app()
    async with app.run_test():
        assert app.basket.lines == []
    [aside] = tmp_path.glob("basket.unreadable-*")
    assert aside.read_text() == "not json"


async def test_export(make_app, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    app = make_app()
    async with app.run_test() as pilot:
        await pilot.press(*"hummus", "enter", "enter", "f4")
    [path] = tmp_path.glob("pricepal-basket-*.csv")
    assert [row["item"] for row in csv.DictReader(path.open())] == ["hummus"]
    assert len(Basket.load(tmp_path / "basket.json").lines) == 1


@pytest.mark.parametrize("size", [(120, 40), (80, 24), (60, 40)])
async def test_everything_fits(make_app, size):
    app = make_app()
    async with app.run_test(size=size) as pilot:
        await pilot.press(*"hummus", "enter", "enter", *"bread", "enter")
        await pilot.pause()
        for table in app.query("ResultsTable, BasketTable"):
            assert table.size.height >= 3, table
            assert app.screen.region.contains_region(table.region), table
        assert app.query_one(BasketTable).row_count == 1
