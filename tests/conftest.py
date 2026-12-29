import pytest

from pricepal import app, catalog, cli
from pricepal.catalog import load_catalogs


@pytest.fixture(autouse=True)
def user_data(tmp_path, monkeypatch):
    """Keep tests away from prices the developer has downloaded."""
    folder = tmp_path / "user-data"
    for module in (app, catalog, cli):
        monkeypatch.setattr(module, "USER_DATA", folder)
    return folder


@pytest.fixture
def catalogs(user_data):
    return load_catalogs()
