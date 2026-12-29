from datetime import date

import pytest

from pricepal.catalog import BUNDLED, Catalog, CatalogError, load_catalog
from pricepal.models import HM, LD, TJ, WF, WG, Product

SALE = Product(WF, "Kale", 400, sku="k", regular_cents=500, prime_cents=360, sale_ends="2030-01-05")


@pytest.mark.parametrize(
    ("store", "at_least"), [(TJ, 2000), (WF, 10_000), (LD, 3000), (WG, 1000), (HM, 4000)]
)
def test_bundled_prices_are_complete(store, at_least):
    catalog = Catalog.load(BUNDLED / f"{store.lower()}.json")
    assert len(catalog.products) >= at_least
    assert len({product.sku for product in catalog.products}) == len(catalog.products)
    assert all(product.cents > 1 and product.name for product in catalog.products)
    assert catalog.location


def test_downloaded_prices_replace_bundled_ones(user_data):
    catalog = Catalog(WF, "hstreet", "H Street", "2030-01-01", [SALE])
    catalog.save(user_data)
    assert load_catalog(WF, date(2030, 1, 5)) == catalog


def test_finished_sales_go_back_to_the_regular_price(user_data):
    Catalog(WF, "hstreet", "H Street", "2030-01-01", [SALE]).save(user_data)
    [product] = load_catalog(WF, date(2030, 1, 6)).products
    assert product == Product(WF, "Kale", 500, sku="k")


@pytest.mark.parametrize("text", ["", "[]", "{}", '{"store": "TJ", "products": [{}]}'])
def test_damaged_files_raise_a_clear_error(tmp_path, text):
    path = tmp_path / "tj.json"
    path.write_text(text)
    with pytest.raises(CatalogError, match="damaged"):
        Catalog.load(path)
    with pytest.raises(CatalogError, match="Could not read"):
        Catalog.load(tmp_path / "absent.json")
