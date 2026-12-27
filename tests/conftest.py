import pytest

from pricepal.catalog import load_trader_joes, load_whole_foods


@pytest.fixture(scope="session")
def tj():
    return load_trader_joes()[0]


@pytest.fixture(scope="session")
def wf():
    return load_whole_foods()[0]
