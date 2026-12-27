import pytest

from pricepal.cli import build_parser, main


def test_search_prints_both_stores(capsys):
    assert main(["search", "carrots"]) == 0
    out = capsys.readouterr().out
    assert "Cut and Peeled Carrots" in out
    assert "Peeled Baby Carrots" in out


def test_search_without_matches_exits_1(capsys):
    assert main(["search", "zzzzqqq"]) == 1


def test_options_work_on_either_side_of_the_command():
    parse = build_parser().parse_args
    for argv in (
        ["--prime", "--location", "31", "search", "x"],
        ["search", "x", "--prime", "--location", "31"],
    ):
        args = parse(argv)
        assert args.prime
        assert args.location == "31"
    assert parse(["search", "x"]).location == "546"
    assert not parse(["search", "x"]).prime


def test_missing_file_is_a_clean_error(tmp_path, capsys):
    assert main(["--tj", str(tmp_path / "no.csv"), "search", "x"]) == 2
    assert "Could not read" in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv", [["import-wf", "a", "b", "--date", "soon"], ["search", "x", "-n0"]]
)
def test_bad_arguments(argv):
    with pytest.raises(SystemExit):
        main(argv)
