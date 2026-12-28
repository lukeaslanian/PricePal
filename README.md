# PricePal

Compare Trader Joe's and Whole Foods grocery prices, in your terminal or your browser.

Search both stores at once, pick the matching products, and PricePal keeps a running total that
shows which store is cheaper and what you'd pay buying each item wherever it costs less.

There are two versions, with the same prices, search and totals:

- **[Terminal app](#terminal-app)**, written in Python. It also downloads new prices.
- **[Web app](#web-app)**, written in Rust and compiled to WebAssembly. Use it at
  **[lukeaslanian.com/pricepal](https://lukeaslanian.com/pricepal/)**, on a computer or a phone.

## Terminal app

![The terminal app comparing a basket of groceries](docs/screenshot.png)

### Install

You need Python 3.11 or newer. With [uv](https://docs.astral.sh/uv/):

```bash
uv tool install git+https://github.com/lukeaslanian/PricePal
pricepal
```

`pipx install git+https://github.com/lukeaslanian/PricePal` works too. Prices are included, so
there is nothing else to download.

### Use

1. Type an item, such as `carrots`. Both stores update as you type.
2. Press <kbd>Enter</kbd>, move to the Trader Joe's product you want, and press <kbd>Enter</kbd>.
3. Do the same for Whole Foods, where products like your first choice, in a similar size, are
   listed first.

| Key | What it does |
| --- | --- |
| <kbd>Enter</kbd> | Choose the highlighted product |
| <kbd>s</kbd> | Skip this store |
| <kbd>Esc</kbd> | Start a new search |
| <kbd>Ctrl</kbd>+<kbd>B</kbd> | Go to the basket |
| <kbd>+</kbd> <kbd>-</kbd> <kbd>d</kbd> <kbd>u</kbd> | In the basket: more, fewer, remove, undo |
| <kbd>F2</kbd> | Switch between regular and Prime member prices |
| <kbd>F4</kbd> | Export the basket to a CSV file in the current folder |
| <kbd>Ctrl</kbd>+<kbd>Q</kbd> | Quit |

Your basket is saved as you go and is there next time.

For a quick lookup without opening the app:

```bash
pricepal search olive oil
pricepal --prime search tortilla chips
```

Run `pricepal --help` for every option.

## Web app

![The web app comparing a basket of groceries](docs/web.png)

It's live at [lukeaslanian.com/pricepal](https://lukeaslanian.com/pricepal/), and runs entirely in
your browser.

To run it yourself, you need [Rust](https://rustup.rs) and [Trunk](https://trunkrs.dev):

```bash
rustup target add wasm32-unknown-unknown
cargo install --locked trunk
cd web
trunk serve --open
```

Choose a product at each store, then select **Add to basket**. The keyboard works too:
<kbd>Enter</kbd> moves from the search to the first match and on through each step, the arrow keys
move through a list, and <kbd>Esc</kbd> starts a new search. Your basket is saved in the browser,
separately from the terminal app's.

The source is in this repository, but the deployed copy is hosted from
[lukeaslanian.github.io](https://github.com/lukeaslanian/lukeaslanian.github.io/tree/main/pricepal).
To update it, build the app and copy it there, then commit that repository:

```bash
trunk build
rsync -r --delete --exclude '.*' dist/ ../../lukeaslanian.github.io/pricepal/
```

## Get today's prices

```bash
pricepal update
```

PricePal comes with prices from late December 2026 for two stores in Washington, DC: Trader Joe's
in Union Market and Whole Foods on H Street. To use your own stores:

```bash
pricepal stores denver              # find a Trader Joe's code
pricepal update --tj-store 300 --wf-store hstreet
```

The Whole Foods name is the last part of the store's page address, such as
`wholefoodsmarket.com/stores/hstreet`. Later updates remember your stores.

The web app uses the prices in `src/pricepal/data`. To change them, add `--to src/pricepal/data` to
the update command, then build the web app again.

- **Trader Joe's** prices come from [tjsprices-data](https://github.com/spencerrego/tjsprices-data),
  which publishes every store daily.
- **Whole Foods** prices come from the store's own website, including sale and Prime prices. This
  part can take a couple of minutes.
- **Totals only count items chosen at both stores**, and compare whole packages. Check the price
  per unit when sizes differ.
- **Prices marked `/lb` are per pound.** Set the quantity to the number of pounds you want.

## Develop

```bash
git clone https://github.com/lukeaslanian/PricePal
cd PricePal
uv run pricepal
uv run pytest
uv run ruff check . && uv run ruff format .
(cd web && cargo test && cargo clippy && cargo fmt)
```

| Path | Contents |
| --- | --- |
| `src/pricepal/app.py` | The terminal app |
| `src/pricepal/search.py` | Matching and ranking |
| `src/pricepal/basket.py` | Totals, saving and exporting |
| `src/pricepal/catalog.py` | Loading and saving prices |
| `src/pricepal/update.py` | Downloading prices |
| `web/src/app.rs`, `web/style.css` | The web app's page |
| `web/src/search.rs`, `web/src/basket.rs` | The same matching and totals, in Rust |

The matching and totals exist in both languages, so change them together. `cargo test` runs both and
fails if any price, ranking or total differs. It needs uv to run the Python side.

To refresh the bundled prices, run `uv run pricepal update --to src/pricepal/data`.

## License

[MIT](LICENSE). PricePal isn't affiliated with Trader Joe's, Whole Foods Market or Amazon.
