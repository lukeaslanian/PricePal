"""Print what the Python version answers, for same_as_python.rs to compare with the Rust version."""

import json
import random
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
from pricepal.search import SearchIndex, asked_size, line_up
from pricepal.sizes import parse_size, without_sizes
from pricepal.words import tokenize

QUERIES = """
carrots|organic carrots|bananas|butter|unsalted butter|irish butter|peanut butter|almond milk
almondmilk|oat milk|whole milk|milk|eggs|large eggs|chicken breast|chicken|2 lb ground beef|salmon
bacon|tofu|hummus|greek yogurt|cheddar cheese|parmesan|spinach|baby spinach|avocados|tomatoes
potatoes|3 onions|apples|frozen berries|olive oil|chocolate milk|extra virgin olive oil|vinegar
pasta|spaghetti|pasta sauce|rice|white rice|brown rice|jasmine rice|black beans|bread|sourdough
bagels|tortilla chips|potato chips|pretzels|popcorn|salsa
dark chocolate|ice cream|coffee|green tea|soda|orange juice|honey|flour|flower|almond flour|cookies
brocoli|tomatos|chedar chese|parm|choc|365|rosé|jalapeño|trader joe's|7up|a|the|zzzz|mac and cheese
gallon of milk|18 large eggs|1 1/2 lb ground beef|2% milk|half & half|12 pack soda|64 fl oz oat milk
turkey bacon|ham|sausage|shrimp|tuna in water|canned tuna|frozen peas|fresh salmon|canned corn
frozen|strawberries|blueberries|lemons|ginger|garlic|sweet potatoes|green onions|scallions|cilantro
mushrooms|tea|black tea|sparkling water|seltzer|beer|red wine|apple cider vinegar|soy sauce|mayo
ketchup|sugar|cereal|granola bars|chickpeas|garbanzo beans|diced tomatoes|chicken broth|maple syrup
vanilla extract|toilet paper|paper towels|dish soap|trash bags|shampoo|toothpaste|diapers|dog food
kimchi|ramen|gochujang|flourr|yoghurt|pop corn|ice cream sandwiches|peanut butter cups|vegan butter
imitation crab|pickles
burgers|organic whole milk|organic bread|gluten free bread|yellow bell pepper|red onions
white beans|bone in chicken thighs|80/20 ground beef|gallon of water|spaghetti sauce|deli ham
apple pie|mandarins|no salt added black beans|no sugar added ketchup|no added sugar peanut butter
3-in-1 coffee|low no no
½ lb ham|12|6 pack|%|()|, -|🍎|김치|milk milk milk|no sugar|with milk|in|organic|store brand|x 2
""".replace("\n", "|").strip("|")
SIGNS = "0123456789abcx%&'()[]{}.,:;*/-_½⅔⁄×²éñßİﬁ™®①’\u0301\u00a0 \n"
PIECES = """
 - | – |1/2|1 1/2|12|1,000|김치|日本|🍎|pack of | pack| fl oz|lb| ct|dozen |half | eggs| multipack
bags|tea bags|gallon |two |and |in |with |no | x3|2 x |- [ ] |1. | sq ft|g|ml|frozen |flavor
 [organic]| [Store  Brand]| {TJ:1 WF:-}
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
gallon of milk x2
1/2 lb ham [organic]
two pounds of apples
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


def odd_texts():
    """Names of products, whole and cut up, with whatever else a label or a list might say."""
    random.seed(1)
    names = [f"{p.name} {p.size}" for each in products.values() for p in each]
    yield from names
    pieces = [*SIGNS, *PIECES.split("|")]
    for _ in range(8000):
        text = [random.choice(pieces) for _ in range(random.randint(0, 6))]
        for _ in range(random.randint(0, 2)):
            name = random.choice(names)
            start, end = sorted(random.choices(range(len(name) + 1), k=2))
            text.append(name[start:end])
        random.shuffle(text)
        yield "".join(text)


def reading(text):
    """Everything there is to read in some text."""

    def size(amount):
        return f"{float(amount[0])!r} {amount[1]}" if amount else ""

    def item(line, picked):
        picked = [f"{store}:{picked[store]}" for store in STORE_NAMES if store in picked]
        return f"{line.quantity} x {line.label} [{line.prefer}] {picked}"

    asked, name = asked_size(text)
    items = " + ".join(item(*each) for each in shopping_list.parse(text))
    left = without_sizes(text.lower())
    return [text, " ".join(tokenize(text)), size(parse_size(text)), size(asked), name, left, items]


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
        "texts": [reading(text) for text in dict.fromkeys(odd_texts())],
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
