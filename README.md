# PricePal

Find the cheapest store for your groceries, in your terminal or your browser.

Write a shopping list, and PricePal prices it at every store it knows. It tells you which one is
cheapest, and what you'd save by going to two or three. Or search for one thing, and see the same
item side by side at each store.

| Store | Prices | Where they come from |
| --- | --- | --- |
| Trader Joe's | Any store | [tjsprices-data](https://github.com/spencerrego/tjsprices-data) |
| Whole Foods | Any store, with sale and Prime prices | Its website |
| Lidl | Any store | Its website |
| Wegmans | Any store, for about 1,900 everyday items | Its published price service |
| H Mart | Its online shop, which can differ from the shelves | Its website |
| Harris Teeter | Any store, [with a free key](#harris-teeter) | Kroger's public API |

For now, prices are only for the Washington, DC, area. A [daily job](.github/workflows/prices.yml)
downloads new ones for a store of each chain there, and keeps a history to point out when something
is unusually cheap.

There are two versions, with the same prices, search and totals:

- **[Terminal app](#terminal-app)**, written in Python. It can also download prices for stores
  elsewhere.
- **[Web app](#web-app)**, written in Rust and compiled to WebAssembly. Use it at
  **[lukeaslanian.com/pricepal](https://lukeaslanian.com/pricepal/)**, on a computer or a phone.

## Shopping lists

Both apps read the same lists, one item per line:

```
2 whole milk
12 eggs
6 bananas
2 lb ground beef
butter [Kerrygold]
kale [organic]
black beans [store brand]
```

Sizes are evened out before prices are compared. If one store sells a quart of something and the
rest sell half a gallon, it counts as two quarts. Each store gets the size that costs least for that
amount, or the organic version when that costs even less. Things in stock come first. Brackets say
which version to match, and you can swap any product for another one by hand.

Stores describe the same thing in different ways, so both apps work out three things about every
product:

- **Its size.** They read labels such as "1 1/2 lb", "gallon", "dozen" and "8pk, 12 FZ". The price
  tells whether "4 Pack, 5.3 oz" is the size of one yogurt or of all four.
- **Its aisle.** "Ginger" is the root in the produce aisle, not the capsules. If a store doesn't say
  where something belongs, it goes where similar things are.
- **What its name means.** Scallions are green onions, but turkey bacon isn't bacon, and hazelnut
  coffee is a flavor. That's all written down in [words.ini](src/pricepal/words.ini), so it's easy
  to correct.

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

Press <kbd>Ctrl</kbd>+<kbd>L</kbd> to write, paste or open a whole shopping list. To add one thing,
type it, press <kbd>Enter</kbd>, and choose a row. Each row is the same thing at every store.

| Key | What it does |
| --- | --- |
| <kbd>Enter</kbd> | Add the highlighted row to the basket |
| <kbd>Esc</kbd> | Start a new search |
| <kbd>Ctrl</kbd>+<kbd>L</kbd> | Write, open or save a shopping list |
| <kbd>Ctrl</kbd>+<kbd>B</kbd> | Go to the basket |
| <kbd>+</kbd> <kbd>-</kbd> <kbd>d</kbd> <kbd>u</kbd> | In the basket: more, fewer, remove, undo |
| <kbd>c</kbd> | In the basket: swap products, or choose store brand, organic or a brand |
| <kbd>F2</kbd> | Switch between regular and Prime member prices |
| <kbd>F3</kbd> | Change how much another stop has to save |
| <kbd>F4</kbd> | Export the basket to a CSV file in the current folder |
| <kbd>Ctrl</kbd>+<kbd>Q</kbd> | Quit |

Your basket is saved as you go and is there next time.

Everything also works without opening the app:

```bash
pricepal list "2 whole milk" eggs "butter [Kerrygold]"      # where is this cheapest?
pricepal list --file groceries.txt --stores tj,ld,wf --trip 10
pricepal list --open weekly --share                         # a link that opens the list
pricepal search olive oil
```

Run `pricepal --help` for every option.

### Get prices for your stores

```bash
pricepal update                     # every store, where you chose before
pricepal stores denver              # find a Trader Joe's code
pricepal update tj=300 wf=hstreet   # then choose your stores
```

- **Trader Joe's:** the code from `pricepal stores`.
- **Whole Foods:** the last part of the store's page address, such as
  `wholefoodsmarket.com/stores/hstreet`.
- **Lidl:** the store number, such as 1542 for 14th Street in Washington, or 1001 for the prices its
  website shows before you choose a store.
- **Wegmans:** the store number, such as 143 for Wisconsin Avenue in Washington. The first download
  of a store takes several minutes.
- **Harris Teeter:** a ZIP code.

### Harris Teeter

Harris Teeter is part of Kroger, which gives out prices through a free API. Create an application
at [developer.kroger.com](https://developer.kroger.com) with access to products and locations, then:

```bash
export KROGER_CLIENT_ID=... KROGER_CLIENT_SECRET=...
pricepal update ht=20001
```

Kroger's terms don't allow keeping or publishing its prices without permission, so they aren't in
the daily job or the web app.

## Web app

![The web app comparing a basket of groceries](docs/web.png)

It's live at [lukeaslanian.com/pricepal](https://lukeaslanian.com/pricepal/). Tap everyday
groceries on the shelf, search for anything else, or paste a whole list. The receipt shows the
cheapest store, what the list costs at the others, and what it would cost at two or three stores
together. Tap a line on it to change how many you want or swap the product.

It ends with a QR code that opens the list on your phone, and a barcode that has something to say
about your groceries. Everything runs in your browser, and your lists stay there, separate from the
terminal app's.

The top bar is the DC flag. Its two bars are boards like the ones in old train stations, and flip over
to show what you added last and the cheapest store. Its three stars choose the colors: matcha,
lavender or dark. They're the themes of the rest of lukeaslanian.com, and a choice made on either one
counts for both.

To run it yourself, you need [Rust](https://rustup.rs) and [Trunk](https://trunkrs.dev):

```bash
rustup target add wasm32-unknown-unknown
cargo install --locked trunk
cd web
trunk serve --open
```

The source is in this repository, but the deployed copy is hosted from
[lukeaslanian.github.io](https://github.com/lukeaslanian/lukeaslanian.github.io/tree/main/pricepal).
It reads the latest prices from this repository, so it only needs updating when the app itself
changes. Build the app and copy it there, then commit that repository:

```bash
trunk build
rsync -r --delete --exclude '.*' dist/ ../../lukeaslanian.github.io/pricepal/
```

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
| `src/pricepal/app.py`, `src/pricepal/cli.py` | The terminal app and its commands |
| `src/pricepal/search.py` | Search, and lining up the same thing across stores |
| `src/pricepal/sizes.py` | Reading sizes, and how many packages make the same amount |
| `src/pricepal/words.ini`, `src/pricepal/words.py` | What the words on labels mean |
| `src/pricepal/basket.py` | Totals, and the best stores for a basket |
| `src/pricepal/shopping_list.py` | Reading, writing and sharing lists |
| `src/pricepal/history.py` | Price history |
| `src/pricepal/sources/` | Downloading prices, with a module for each store, and tidying labels |
| `src/pricepal/data/` | The prices, updated daily |
| `web/src/` | The web app, with the same modules in Rust |

The search, totals and lists exist in both languages, so change them together. Both read
`words.ini`. `cargo test` runs both and fails if any price, ranking or total differs. It needs uv to
run the Python side.

A panic would leave visitors with a blank page. So `cargo clippy` refuses code in the web app that
could panic, such as `unwrap()` or an index that might be out of range.

To refresh the prices by hand, run `uv run pricepal update --to src/pricepal/data`.

## License

[MIT](LICENSE). PricePal isn't affiliated with any of these stores. Check the price before you buy.
