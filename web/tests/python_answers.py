"""Print what the Python version answers, for same_as_python.rs to compare with the Rust version."""

import json
import sys
import tempfile
from dataclasses import asdict, replace
from datetime import date, timedelta
from pathlib import Path

from pricepal import shopping_list
from pricepal.basket import Basket
from pricepal.catalog import BUNDLED, Catalog
from pricepal.history import History
from pricepal.models import STORE_NAMES
from pricepal.search import SearchIndex, line_up

QUERIES = """
carrots|organic carrots|bananas|butter|unsalted butter|irish butter|peanut butter|almond milk
almondmilk|oat milk|whole milk|milk|eggs|large eggs|chicken breast|chicken|2 lb ground beef|salmon
bacon|tofu|hummus|greek yogurt|cheddar cheese|parmesan|spinach|baby spinach|avocados|tomatoes
potatoes|3 onions|apples|frozen berries|olive oil|chocolate milk|extra virgin olive oil|vinegar
pasta|spaghetti|pasta sauce|rice|brown rice|black beans|bread|sourdough|bagels|tortilla chips|salsa
dark chocolate|ice cream|coffee|green tea|soda|orange juice|honey|flour|flower|almond flour|cookies
brocoli|tomatos|chedar chese|parm|choc|365|rosé|jalapeño|trader joe's|7up|a|the|zzzz|mac and cheese
""".replace("\n", "|").strip("|")
LIST = """
- [ ] 2 whole milk
12 eggs
1. unsalted butter [Kerrygold]
kale [ORGANIC]
3x brown rice [store brand]
2 lb ground beef
bananas x6
6 bananas
2 red onions
16 oz kimchi
dozen eggs
a dozen eggs
18 eggs
zzzz
lemons
Peanut Butter & jelly, crunchy
oat milk {TJ:- LD:- XX:1 WF:}
100% orange juice
jalapeño [any  brand]
"""

catalogs = {
    store: Catalog.load(path)
    for store in STORE_NAMES
    if (path := BUNDLED / f"{store.lower()}.json").exists()
}
products = {store: catalog.products for store, catalog in catalogs.items()}
indexes = {store: SearchIndex(products[store]) for store in catalogs}


def skus(rows):
    return [{store: product.sku for store, product in row.items()} for row in rows]


def search(query):
    prefer = ("", "store brand", "organic", "goya")[len(query) % 4]
    found = {store: index.search(query, prefer=prefer) for store, index in indexes.items()}
    like = next((each[0] for each in found.values() if each), None)
    return {
        "query": query,
        "prefer": prefer,
        "found": {store: [p.sku for p in each] for store, each in found.items()},
        "like": [p.sku for p in indexes["WF"].search(query, like=like)] if like else [],
        "rows": skus(line_up(indexes, query, rows=8)),
        "sure": skus(line_up(indexes, query, prefer=prefer, rows=2, sure=True)),
    }


def bargains():
    first = date(2030, 1, 1)
    history = History(first.isoformat())
    for number, product in enumerate(products["TJ"][:60]):
        days = [first + timedelta(days=n * (number % 7 + 1) * 11) for n in range(number % 5 + 1)]
        history.prices[product.sku] = [
            (day.isoformat(), product.cents + 37 * (n * number % 9)) for n, day in enumerate(days)
        ]
    today = date(2030, 8, 1)
    return {
        "prices": history.prices,
        "today": today.isoformat(),
        "answers": [history.bargain(product, today) for product in products["TJ"][:60]],
    }


def advice(prime):
    found = asdict(basket.advice(stores, prime))
    del found["best"]  # Only the terminal app weighs up whether another stop is worth the trip.
    return found


queries = QUERIES.split("|")
basket = Basket(shopping_list.to_lines(shopping_list.parse(LIST), indexes, products))
basket.lines += shopping_list.to_lines(
    shopping_list.parse("\n".join(queries[:25])), indexes, products
)
stores = list(catalogs)
link = shopping_list.share_link(basket.lines)


def with_some_gone(number, line):
    """A line as it was when its stores listed other products, half of them picked by hand."""
    gone = [store for at, store in enumerate(line.products) if (at + number) % 3 == 0]
    old = {store: replace(line.products[store], sku="gone", cents=1) for store in gone}
    picked = line.picked | set(gone if number % 2 else [])
    return replace(line, products=line.products | old, picked=picked)


with tempfile.TemporaryDirectory() as folder:
    saved, exported = Path(folder, "basket.json"), Path(folder, "basket.csv")
    basket.export_csv(exported, stores, prime=True)
    old = Basket([with_some_gone(number, line) for number, line in enumerate(basket.lines)])
    old.save(saved)
    old_basket = saved.read_text(encoding="utf-8")
    gone = old.refresh(indexes)
    old.save(saved)
    refreshed = saved.read_text(encoding="utf-8")
    basket.save(saved)
    answers = {
        "products": {
            store: [
                [p.full_name, p.price_text(), p.unit_price_text(), p.unit_price_text(prime=True)]
                for p in each
            ]
            for store, each in products.items()
        },
        "searches": [search(query) for query in queries],
        "list": LIST + "\n".join(queries[:25]),
        "written": shopping_list.write(basket.lines),
        "link": link,
        "basket": saved.read_text(encoding="utf-8"),
        "old_basket": old_basket,
        "refreshed": refreshed,
        "gone": [[old.full_name, new.full_name if new else None] for old, new in gone],
        "csv": exported.read_bytes().decode(),
        "advice": [advice(prime) for prime in (False, True)],
        "bargains": bargains(),
    }
sys.stdout.reconfigure(encoding="utf-8")
json.dump(answers, sys.stdout)
