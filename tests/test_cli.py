import pytest

from pricepal import update
from pricepal.catalog import Catalog, load_catalog
from pricepal.cli import build_parser, main
from pricepal.models import TJ, WF, Product


def test_search_prints_both_stores(capsys):
    assert main(["search", "carrots"]) == 0
    out = capsys.readouterr().out
    assert "Trader Joe's" in out
    assert "Whole Foods" in out
    assert "Carrots" in out


def test_search_without_matches_exits_1():
    assert main(["search", "zzzzqqq"]) == 1


def test_prime_works_on_either_side_of_the_command():
    parse = build_parser().parse_args
    assert parse(["--prime", "search", "x"]).prime
    assert parse(["search", "x", "--prime"]).prime
    assert not parse(["search", "x"]).prime


def test_bad_limit():
    with pytest.raises(SystemExit):
        main(["search", "x", "-n0"])


def test_update_keeps_the_current_store_and_survives_one_failing(user_data, monkeypatch, capsys):
    asked = []

    def trader_joes(code):
        asked.append(code)
        return Catalog(TJ, code, "Somewhere", "2030-01-01", [Product(TJ, "Kale", 1, sku="1")])

    def whole_foods(slug, progress):
        raise update.UpdateError("no internet")

    monkeypatch.setattr(update, "download_trader_joes", trader_joes)
    monkeypatch.setattr(update, "download_whole_foods", whole_foods)
    before = load_catalog(WF)

    assert main(["update", "--tj-store", "300", "--to", str(user_data)]) == 2
    assert main(["update", "--only", "tj", "--to", str(user_data)]) == 0
    assert asked == ["300", "300"]
    assert "no internet" in capsys.readouterr().err
    assert load_catalog(TJ).products[0].name == "Kale"
    assert load_catalog(WF) == before


def test_stores(monkeypatch, capsys):
    monkeypatch.setattr(
        update, "trader_joes_stores", lambda: {"300": ("Denver", "750 N Colorado Blvd, CO")}
    )
    assert main(["stores", "denver"]) == 0
    assert "300" in capsys.readouterr().out
    assert main(["stores", "paris"]) == 1
