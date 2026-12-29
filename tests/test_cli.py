import pytest

from pricepal import cli, sources
from pricepal.catalog import Catalog, load_catalog, load_history
from pricepal.cli import build_parser, main
from pricepal.models import LD, STORE_NAMES, TJ, WF, Product
from pricepal.sources import trader_joes


def test_search_prints_every_store(capsys):
    assert main(["search", "carrots"]) == 0
    out = capsys.readouterr().out
    for name in ("Trader Joe's", "Whole Foods", "Lidl", "H Mart", "Carrots"):
        assert name in out


def test_search_without_matches_exits_1():
    assert main(["search", "zzzzqqq"]) == 1


def test_options_work_on_either_side_of_the_command():
    parse = build_parser().parse_args
    assert parse(["--prime", "search", "x"]).prime
    assert parse(["search", "x", "--prime"]).prime
    assert not parse(["search", "x"]).prime
    assert parse(["--stores", "tj,LD", "list", "x"]).stores == [TJ, LD]
    assert parse(["list", "x", "--trip", "$2.50"]).trip == 250


@pytest.mark.parametrize(
    "args",
    [
        ["search", "x", "-n0"],
        ["--stores", "xx"],
        ["--trip", "-1"],
        ["--trip", "x"],
        ["update", "x"],
    ],
)
def test_bad_options(args):
    with pytest.raises(SystemExit):
        main(args)


def test_list(capsys, tmp_path):
    file = tmp_path / "list.txt"
    file.write_text("whole milk\n")
    assert main(["list", "peanut butter", "zzzzqqq", "--file", str(file), "--save", "week"]) == 0
    out = capsys.readouterr().out
    assert "Best plan" in out
    assert "2 of 3" in out
    assert "Not found: zzzzqqq" in out

    assert main(["list", "--open", "week", "--share"]) == 0
    link = capsys.readouterr().out.split()[-1]
    assert link.startswith("https://lukeaslanian.com/pricepal/#list=")
    assert main(["list", "--link", link, "--stores", "tj"]) == 0
    assert "Lidl" not in capsys.readouterr().out


def test_list_problems(capsys):
    assert main(["list"]) == 1
    assert main(["list", "zzzzqqq"]) == 1
    assert main(["list", "--open", "nothing"]) == 2
    assert main(["list", "milk", "--save", "../x"]) == 2
    assert "can't be used" in capsys.readouterr().err


def test_update_keeps_each_location_and_survives_one_failing(user_data, monkeypatch, capsys):
    asked = []
    price = 100

    def download(store, location, old, progress):
        if store == WF:
            raise sources.UpdateError("no internet")
        asked.append((store, location))
        kale = Product(store, "Kale", price, sku="1")
        return Catalog(store, location, "Somewhere", f"2030-01-0{len(asked)}", [kale])

    monkeypatch.setattr(sources, "download", download)
    before = load_catalog(WF)
    assert main(["update", "tj=300", "wf", "--to", str(user_data)]) == 2
    price = 90
    assert main(["update", "tj", "--to", str(user_data)]) == 0
    assert asked == [(TJ, "300"), (TJ, "300")]
    assert "no internet" in capsys.readouterr().err
    assert load_catalog(TJ).products[0].name == "Kale"
    assert load_history(load_catalog(TJ)).prices == {"1": [("2030-01-01", 100), ("2030-01-02", 90)]}
    assert load_catalog(WF) == before


def test_update_covers_every_store_that_needs_no_key(user_data, monkeypatch):
    monkeypatch.delenv("KROGER_CLIENT_ID", raising=False)
    asked = []

    def download(store, location, old, progress):
        asked.append(store)
        return Catalog(store, location, "x", "2030-01-01", [Product(store, "Kale", 1, sku="1")])

    monkeypatch.setattr(cli.sources, "download", download)
    assert main(["update", "--to", str(user_data)]) == 0
    assert asked == [store for store in STORE_NAMES if store != "HT"]


def test_stores(monkeypatch, capsys):
    monkeypatch.setattr(
        trader_joes, "stores", lambda: {"300": ("Denver", "750 N Colorado Blvd, CO")}
    )
    assert main(["stores", "denver"]) == 0
    assert "300" in capsys.readouterr().out
    assert main(["stores", "paris"]) == 1
