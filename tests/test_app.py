import csv

import pytest

from pricepal.app import BasketTable, PricePalApp, ResultsTable
from pricepal.basket import Basket
from pricepal.catalog import DEFAULT_TJ


@pytest.fixture
def make_app(tj, wf, tmp_path):
    def make(**overrides):
        options = {
            "tj_products": tj,
            "wf_products": wf,
            "tj_date": "2024-12-07",
            "wf_date": "2024-12-13",
            "tj_path": DEFAULT_TJ,
            "location": "546",
            "prime": False,
            "basket_path": tmp_path / "basket.json",
        }
        return PricePalApp(**(options | overrides))

    return make


async def test_add_edit_undo_and_reopen(make_app, tmp_path):
    app = make_app()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.press(*"carrots", "enter")
        assert app.focused.id == "tj"
        await pilot.press("enter")
        assert app.focused.id == "wf"
        await pilot.press("down", "enter")
        assert app.focused.id == "search"
        assert app.focused.value == ""
        [line] = app.basket.lines
        assert line.label == "carrots"
        assert line.tj.name == "Cut and Peeled Carrots"
        assert line.wf is not None

        await pilot.press("ctrl+b")
        await pilot.pause()
        assert "WF $" in str(app.query_one("#detail").render())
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


async def test_skipping_stores(make_app):
    app = make_app()
    async with app.run_test() as pilot:
        await pilot.press(*"bread", "enter", "s", "s")
        assert app.basket.lines == []
        await pilot.press(*"bread", "enter", "enter", "s")
        assert app.basket.lines[0].tj and app.basket.lines[0].wf is None


async def test_item_sold_at_one_store(make_app, tj):
    app = make_app(tj_products=[p for p in tj if "ummus" not in p.name])
    async with app.run_test() as pilot:
        await pilot.press(*"hummus", "enter")
        assert app.focused.id == "wf"
        await pilot.press("enter")
        assert app.basket.lines[0].tj is None


async def test_no_matches_and_empty_basket_are_harmless(make_app):
    app = make_app()
    async with app.run_test() as pilot:
        await pilot.press(*"zzzzqqq", "enter")
        assert app.focused.id == "search"
        await pilot.press("ctrl+b", "plus", "d", "u", "f2", "f3", "f4")
        assert app.basket.lines == []


async def test_changing_location_reprices_the_basket(make_app):
    app = make_app()
    async with app.run_test() as pilot:
        await pilot.press(*"carrots", "enter", "enter", "enter")
        for _ in range(4):
            await pilot.press("f3")
            prices = {product.sku: product.cents for product in app.tj_products}
            tj = app.basket.lines[0].tj
            assert tj.cents == prices[tj.sku]
        assert app.location == "546"


async def test_switching_prices_keeps_a_half_finished_choice(make_app):
    app = make_app()
    async with app.run_test() as pilot:
        await pilot.press(*"cheese", "enter", "down", "enter", "down", "down")
        table = app.query_one("#wf", ResultsTable)
        before = table.highlighted
        await pilot.press("f2")
        await pilot.pause()
        assert app.prime
        assert app.chosen_tj is not None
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
        await pilot.press(*"hummus", "enter", "enter", "enter", "f4")
    [path] = tmp_path.glob("pricepal-basket-*.csv")
    assert [row["item"] for row in csv.DictReader(path.open())] == ["hummus"]
    assert len(Basket.load(tmp_path / "basket.json").lines) == 1


@pytest.mark.parametrize("size", [(120, 40), (80, 24), (60, 40)])
async def test_everything_fits(make_app, size):
    app = make_app()
    async with app.run_test(size=size) as pilot:
        await pilot.press(*"hummus", "enter", "enter", "enter", *"bread", "enter")
        await pilot.pause()
        for table in app.query("ResultsTable, BasketTable"):
            assert table.size.height >= 3, table
            assert app.screen.region.contains_region(table.region), table
        assert app.query_one(BasketTable).row_count == 1
