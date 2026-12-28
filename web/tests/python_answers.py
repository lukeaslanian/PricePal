"""Print what the Python version answers, for same_as_python.rs to compare with the Rust version."""

import json
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path

from pricepal.basket import Basket, Line
from pricepal.catalog import BUNDLED, Catalog
from pricepal.search import SearchIndex

QUERIES = """
carrots|organic carrots|bananas|butter|unsalted butter|peanut butter|almond milk|almondmilk
oat milk|whole milk|eggs|large eggs|chicken breast|ground beef|salmon|bacon|tofu|hummus
greek yogurt|cheddar cheese|parmesan|mozzarella|spinach|baby spinach|avocados|tomatoes
cherry tomatoes|potatoes|onions|garlic|lemons|apples|blueberries|frozen berries|olive oil
extra virgin olive oil|balsamic vinegar|pasta|spaghetti|pasta sauce|rice|brown rice|black beans
bread|sourdough|bagels|tortilla chips|salsa|dark chocolate|ice cream|coffee|cold brew|green tea
sparkling water|orange juice|kombucha|honey|maple syrup|granola|oatmeal|cookies|crackers
brocoli|tomatos|chedar chese|parm|choc|365|rosé|jalapeño|trader joe's|7up|a|the|zzzz|mac and cheese
""".replace("\n", "|").strip("|")

catalogs = [Catalog.load(BUNDLED / name) for name in ("tj.json", "wf.json")]
tj, wf = (SearchIndex(catalog.products) for catalog in catalogs)

searches = []
lines = []
for query in QUERIES.split("|"):
    first = tj.search(query)
    like = first[0] if first else None
    second = wf.search(query, like=like)
    searches.append(
        {
            "query": query,
            "tj": [product.sku for product in first],
            "wf": [product.sku for product in wf.search(query)],
            "wf_like_first_tj": [product.sku for product in second],
        }
    )
    if first or second:
        choice = second[0] if second and len(lines) % 5 else None
        lines.append(Line(query, like, choice, len(lines) % 3 + 1) if like or choice else None)

basket = Basket([line for line in lines if line])
with tempfile.TemporaryDirectory() as folder:
    saved, exported = Path(folder, "basket.json"), Path(folder, "basket.csv")
    basket.save(saved)
    basket.export_csv(exported, prime=True)
    answers = {
        "products": [
            [p.full_name, p.price_text(), p.unit_price_text(), p.unit_price_text(prime=True)]
            for catalog in catalogs
            for p in catalog.products
        ],
        "searches": searches,
        "basket": saved.read_text(encoding="utf-8"),
        "csv": exported.read_bytes().decode(),
        "summaries": [asdict(basket.summary(prime)) for prime in (False, True)],
    }
sys.stdout.reconfigure(encoding="utf-8")
json.dump(answers, sys.stdout)
