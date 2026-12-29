from datetime import date

import pytest

from pricepal.history import History
from pricepal.models import TJ, Product


def kale(cents, sku="1"):
    return Product(TJ, "Kale", cents, sku=sku)


def test_only_changes_are_kept(tmp_path):
    history = History("2030-01-01")
    history.record([kale(300)], [kale(300)], "2030-01-02")
    assert history.prices == {}
    history.record([kale(300)], [kale(250)], "2030-01-03")
    history.record([kale(250)], [kale(260), kale(100, "new")], "2030-01-03")
    history.record([], [kale(260)], "2030-01-04")  # It was off the shelves for a day.
    assert history.prices == {
        "1": [("2030-01-01", 300), ("2030-01-03", 260)],
        "new": [("2030-01-03", 100)],
    }
    path = tmp_path / "history" / "tj.json"
    history.save(path)
    assert History.load(path, "2031-01-01") == history


@pytest.mark.parametrize("text", ["", "[]", '{"since": "x", "prices": {}}'])
def test_an_unreadable_history_starts_again(tmp_path, text):
    path = tmp_path / "tj.json"
    path.write_text(text)
    assert History.load(path, "2030-01-01") == History("2030-01-01")


def test_bargains():
    history = History("2030-01-01", {"1": [("2030-01-01", 400), ("2030-01-20", 300)]})
    assert history.usual(kale(300), date(2030, 1, 25)) == 400
    assert history.bargain(kale(300), date(2030, 1, 25)) == "25% below its usual $4.00"
    new = History("2030-01-15", {"1": [("2030-01-15", 400), ("2030-01-20", 300)]})
    assert new.bargain(kale(300), date(2030, 1, 25)) == ""  # Too soon to say.
    assert history.bargain(kale(300), date(2030, 6, 1)) == ""  # That's the usual price now.
    assert history.bargain(kale(300, "2"), date(2030, 1, 25)) == ""
    assert history.bargain(kale(380), date(2030, 1, 25)) == ""
