import pytest

from pricepal import shopping_list
from pricepal.basket import Line
from pricepal.models import LD, TJ, Product
from pricepal.search import SearchIndex


@pytest.mark.parametrize(
    ("text", "label", "quantity", "prefer"),
    [
        ("milk", "milk", 1, ""),
        ("2 whole milk", "whole milk", 2, ""),
        ("3x bread", "bread", 3, ""),
        ("bread x3", "bread", 3, ""),
        ("- [ ] kale [Organic]", "kale", 1, "organic"),
        ("1. butter [Kerrygold]", "butter", 1, "Kerrygold"),
        ("rice [store brand] ", "rice", 1, "store brand"),
        ("2% milk", "2% milk", 1, ""),
        ("2 lb ground beef", "2 lb ground beef", 1, ""),
        ("16 oz spaghetti", "16 oz spaghetti", 1, ""),
        ("6 bananas", "6 bananas", 1, ""),
        ("12 eggs", "12 eggs", 1, ""),
        ("18 large eggs", "18 large eggs", 1, ""),
        ("a dozen eggs", "a dozen eggs", 1, ""),
        ("2 dozen eggs", "2 dozen eggs", 1, ""),
        ("3 eggs", "eggs", 3, ""),
        ("gallon of milk", "gallon of milk", 1, ""),
        ("2 gallons of milk", "2 gallons of milk", 1, ""),
        ("1 1/2 lb ground beef", "1 1/2 lb ground beef", 1, ""),
        ("0 milk", "milk", 1, ""),
    ],
)
def test_reading_an_item(text, label, quantity, prefer):
    [(line, picked)] = shopping_list.parse(text)
    assert (line.label, line.quantity, line.prefer, picked) == (label, quantity, prefer, {})


def test_reading_a_list():
    def labels(text):
        return [line.label for line, _ in shopping_list.parse(text)]

    assert labels("milk\n\n  eggs \nbread, sliced") == ["milk", "eggs", "bread, sliced"]
    assert labels("milk, eggs,, bread") == ["milk", "eggs", "bread"]
    assert labels(" \n ") == []


def test_a_shared_list_opens_the_same():
    milk = {
        TJ: [Product(TJ, "Whole Milk", 300, sku="1"), Product(TJ, "Oat Milk", 200, sku="2")],
        LD: [Product(LD, "Whole Milk", 250, sku="3")],
    }
    indexes = {store: SearchIndex(products) for store, products in milk.items()}
    lines = [
        Line("milk", {TJ: milk[TJ][1], LD: milk[LD][0]}, 2, picked=frozenset({TJ})),
        Line("milk", {TJ: milk[TJ][0]}, picked=frozenset({LD})),
        Line("whole milk & more", {}, prefer="organic"),
    ]
    link = shopping_list.share_link(lines)
    assert link.startswith("https://lukeaslanian.com/pricepal/#list=")
    assert "#list=milk+x2+%7BTJ:2%7D,milk+%7BLD:-%7D,whole+milk+%26+more" in link
    items = shopping_list.parse(shopping_list.from_link(link))
    assert shopping_list.to_lines(items, indexes, milk) == lines
