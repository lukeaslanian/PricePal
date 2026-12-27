# PricePal

Compare Trader Joe's and Whole Foods grocery prices without leaving your terminal.

![PricePal comparing a basket of groceries](docs/screenshot.png)

Search both stores at once, pick the matching products, and PricePal keeps a running total that
shows which store is cheaper and what you'd pay buying each item wherever it costs less.

## Install

You need Python 3.11 or newer. With [uv](https://docs.astral.sh/uv/):

```bash
uv tool install git+https://github.com/lukeaslanian/PricePal
pricepal
```

`pipx install git+https://github.com/lukeaslanian/PricePal` works too. Prices are included, so
there is nothing else to download.

## Use

1. Type an item, such as `carrots`. Both stores update as you type.
2. Press <kbd>Enter</kbd>, move to the Trader Joe's product you want, and press <kbd>Enter</kbd>.
3. Do the same for Whole Foods, where the closest matches to your first choice are listed first.

| Key | What it does |
| --- | --- |
| <kbd>Enter</kbd> | Choose the highlighted product |
| <kbd>s</kbd> | Skip this store |
| <kbd>Esc</kbd> | Start a new search |
| <kbd>Ctrl</kbd>+<kbd>B</kbd> | Go to the basket |
| <kbd>+</kbd> <kbd>-</kbd> <kbd>d</kbd> <kbd>u</kbd> | In the basket: more, fewer, remove, undo |
| <kbd>F2</kbd> | Switch between regular and Prime member prices |
| <kbd>F3</kbd> | Change Trader Joe's location (New York, Chicago, Los Angeles, Austin) |
| <kbd>F4</kbd> | Export the basket to a CSV file in the current folder |
| <kbd>Ctrl</kbd>+<kbd>Q</kbd> | Quit |

Your basket is saved as you go and is there next time.

For a quick lookup without opening the app:

```bash
pricepal search olive oil
pricepal --location 701 --prime search tortilla chips
```

Run `pricepal --help` for every option.

## About the prices

| | Trader Joe's | Whole Foods |
| --- | --- | --- |
| Captured | December 7, 2024 | December 13, 2024 |
| Products | about 2,245 per location | 1,859, all from the 365 store brand |
| Where | New York, Chicago, Los Angeles and Austin | H Street, Washington, DC |
| Source | [traderjoesprices.com](https://traderjoesprices.com) | Text copied from the store's product listing |

Things to keep in mind:

- **These are snapshots.** Check the store for today's price, or update the data as shown below.
- **Package sizes can differ.** The Trader Joe's data doesn't include sizes. Whole Foods names
  often do, and PricePal shows a price per ounce or item when it can.
- **Some Whole Foods prices are per pound.** They're marked `/lb`. Set the quantity to the number
  of pounds you want.
- **Totals only count items chosen at both stores.** Otherwise a store would look cheaper just for
  not carrying something.

## Update the data

**Trader Joe's.** Download the [full price history](https://data.traderjoesprices.com/dump.csv)
and condense it:

```bash
pricepal import-tj dump.csv trader_joes.csv
```

**Whole Foods.** Open the store's product listing in a browser, load as many products as you want,
select all, and paste the text into a file:

```bash
pricepal import-wf listing.txt whole_foods.csv
```

Then point PricePal at the new files:

```bash
pricepal --tj trader_joes.csv --wf whole_foods.csv
```

To change the bundled prices instead, write to `src/pricepal/data/`.

## Develop

```bash
git clone https://github.com/lukeaslanian/PricePal
cd PricePal
uv run pricepal
uv run pytest
uv run ruff check . && uv run ruff format .
```

| Path | Contents |
| --- | --- |
| `src/pricepal/app.py` | The terminal app |
| `src/pricepal/search.py` | Matching and ranking |
| `src/pricepal/basket.py` | Totals, saving and exporting |
| `src/pricepal/catalog.py` | Loading price catalogs |
| `src/pricepal/importers.py` | Building catalogs from raw sources |
| `data/raw/` | The original Whole Foods listing text |

## License

[MIT](LICENSE). PricePal isn't affiliated with Trader Joe's, Whole Foods Market or Amazon.
