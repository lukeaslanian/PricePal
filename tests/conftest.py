import pytest

from pricepal import catalog
from pricepal.catalog import load_catalog
from pricepal.models import TJ, WF


@pytest.fixture(autouse=True)
def user_data(tmp_path, monkeypatch):
    """Keep tests away from prices the developer has downloaded."""
    folder = tmp_path / "user-data"
    monkeypatch.setattr(catalog, "USER_DATA", folder)
    return folder


@pytest.fixture
def tj(user_data):
    return load_catalog(TJ)


@pytest.fixture
def wf(user_data):
    return load_catalog(WF)
