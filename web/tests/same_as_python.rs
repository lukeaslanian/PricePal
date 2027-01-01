//! Checks that the web app gives the same answers as the terminal app, using the bundled prices.

// A test may panic, because that's how it fails.
#![allow(clippy::expect_used, clippy::indexing_slicing, clippy::unwrap_used)]

use std::collections::{BTreeMap, HashMap};
use std::fs;
use std::path::Path;
use std::process::Command;
use std::sync::LazyLock;
use std::thread;

use pricepal_web::basket::{Basket, Line};
use pricepal_web::catalog::Catalog;
use pricepal_web::history::History;
use pricepal_web::models::{Product, Store};
use pricepal_web::search::{Row, SearchIndex, asked_size, line_up};
use pricepal_web::shopping_list;
use pricepal_web::sizes::{Amount, parse_size, without_sizes};
use pricepal_web::words::tokenize;
use serde::Deserialize;
use serde_json::Value;

type Skus = BTreeMap<Store, String>;

#[derive(Deserialize)]
struct Answers {
    products: BTreeMap<Store, Vec<[String; 4]>>,
    texts: Vec<[String; 7]>,
    searches: Vec<Search>,
    list: String,
    written: String,
    link: String,
    basket: String,
    old_basket: String,
    refreshed: String,
    gone: Vec<(String, Option<String>)>,
    csv: String,
    advice: [Value; 2],
    bargains: Bargains,
}

#[derive(Deserialize)]
struct Search {
    query: String,
    prefer: String,
    found: BTreeMap<Store, Vec<String>>,
    like: Vec<String>,
    rows: Vec<Skus>,
    sure: Vec<Skus>,
}

#[derive(Deserialize)]
struct Bargains {
    prices: HashMap<String, Vec<(String, i64)>>,
    today: String,
    answers: Vec<String>,
}

static PYTHON: LazyLock<Answers> = LazyLock::new(|| {
    let output = Command::new("uv")
        .args(["run", "python", "web/tests/python_answers.py"])
        .current_dir(concat!(env!("CARGO_MANIFEST_DIR"), "/.."))
        .output()
        .expect("uv should be installed");
    assert!(output.status.success(), "{}", String::from_utf8_lossy(&output.stderr));
    serde_json::from_slice(&output.stdout).unwrap()
});

static SHELVES: LazyLock<BTreeMap<Store, SearchIndex>> = LazyLock::new(|| {
    let folder = Path::new(env!("CARGO_MANIFEST_DIR")).join("../src/pricepal/data");
    let load = |store: Store| {
        let path = folder.join(format!("{}.json", store.code().to_lowercase()));
        // An early date, so that no sale has ended.
        let catalog = Catalog::parse(&fs::read_to_string(path).ok()?, "2000-01-01").unwrap();
        Some((store, SearchIndex::new(catalog.products)))
    };
    Store::ALL.into_iter().filter_map(load).collect()
});

fn indexes() -> BTreeMap<Store, &'static SearchIndex> {
    SHELVES.iter().map(|(store, index)| (*store, index)).collect()
}

fn basket() -> Basket {
    let find = |store, sku: &str| {
        let products = &SHELVES.get(&store)?.products;
        products.iter().find(|product| product.sku == sku).cloned()
    };
    let line = |item| shopping_list::to_line(item, &indexes(), find);
    Basket::new(shopping_list::parse(&PYTHON.list).into_iter().map(line).collect())
}

fn skus(products: &[Product]) -> Vec<String> {
    products.iter().map(|product| product.sku.clone()).collect()
}

fn row_skus(rows: Vec<Row>) -> Vec<Skus> {
    let skus = |row: Row| row.into_iter().map(|(store, product)| (store, product.sku)).collect();
    rows.into_iter().map(skus).collect()
}

#[test]
fn products() {
    assert_eq!(SHELVES.len(), PYTHON.products.len());
    for (store, index) in SHELVES.iter() {
        let expected = &PYTHON.products[store];
        assert_eq!(index.products.len(), expected.len());
        for (product, answer) in index.products.iter().zip(expected) {
            let ours = [
                product.full_name(),
                product.price_text(false),
                product.unit_price_text(false),
                product.unit_price_text(true),
            ];
            assert_eq!(&ours, answer);
        }
    }
}

#[test]
fn whatever_a_label_or_a_list_says() {
    let write = |size: Option<Amount>| {
        size.map_or(String::new(), |(amount, unit)| format!("{amount:?} {}", unit.label()))
    };
    let item = |(line, picked): (Line, BTreeMap<Store, String>)| {
        let picked = picked.iter().map(|(store, sku)| format!("'{}:{sku}'", store.code()));
        let picked = picked.collect::<Vec<_>>().join(", ");
        format!("{} x {} [{}] [{picked}]", line.quantity, line.label, line.prefer)
    };
    assert!(PYTHON.texts.len() > 20_000);
    for expected in &PYTHON.texts {
        let text = &expected[0];
        let (asked, name) = asked_size(text);
        let ours = [
            text.clone(),
            tokenize(text).join(" "),
            write(parse_size(text)),
            write(asked),
            name,
            without_sizes(&text.to_lowercase()).into_owned(),
            shopping_list::parse(text).into_iter().map(item).collect::<Vec<_>>().join(" + "),
        ];
        assert_eq!(&ours, expected);
    }
}

#[test]
fn searches() {
    assert!(PYTHON.searches.len() > 60);
    let check = |expected: &Search| {
        let Search { query, prefer, .. } = expected;
        let indexes = indexes();
        let mut like = None;
        for (store, index) in &indexes {
            let found = index.search(query, None, 50, prefer);
            assert_eq!(skus(&found), expected.found[store], "{store:?}: {query} [{prefer}]");
            like = like.or(found.into_iter().next());
        }
        if like.is_some() {
            let found = indexes[&Store::WholeFoods].search(query, like.as_ref(), 50, "");
            assert_eq!(skus(&found), expected.like, "after a choice: {query}");
        }
        assert_eq!(row_skus(line_up(&indexes, query, "", 8, false)), expected.rows, "{query}");
        let sure = line_up(&indexes, query, prefer, 2, true);
        assert_eq!(row_skus(sure), expected.sure, "sure: {query} [{prefer}]");
    };
    thread::scope(|scope| {
        for some in PYTHON.searches.chunks(12) {
            scope.spawn(move || some.iter().for_each(check));
        }
    });
}

#[test]
fn baskets_and_lists() {
    let basket = basket();
    let python = Basket::parse(&PYTHON.basket).unwrap();
    for (ours, theirs) in basket.lines.iter().zip(&python.lines) {
        assert_eq!(ours, theirs);
    }
    assert_eq!(basket, python);
    assert_eq!(
        serde_json::from_str::<Value>(&basket.to_json().unwrap()).unwrap(),
        serde_json::from_str::<Value>(&PYTHON.basket).unwrap()
    );
    assert_eq!(shopping_list::write(&basket.lines), PYTHON.written);
    let hash = shopping_list::share_hash(&basket.lines);
    assert_eq!(format!("https://lukeaslanian.com/pricepal/{hash}"), PYTHON.link);
    assert_eq!(shopping_list::from_hash(&hash), Some(PYTHON.written.replace('\n', ",")));

    let stores: Vec<Store> = SHELVES.keys().copied().collect();
    assert_eq!(basket.to_csv(&stores, true), PYTHON.csv);
    for (prime, expected) in [false, true].into_iter().zip(&PYTHON.advice) {
        assert_eq!(&serde_json::to_value(basket.advice(&stores, prime)).unwrap(), expected);
    }
}

#[test]
fn old_baskets() {
    let mut basket = Basket::parse(&PYTHON.old_basket).unwrap();
    let gone = basket.refresh(&indexes());
    for (ours, theirs) in basket.lines.iter().zip(Basket::parse(&PYTHON.refreshed).unwrap().lines) {
        assert_eq!(ours, &theirs);
    }
    let names = |(old, new): &(Product, Option<Product>)| {
        (old.full_name(), new.as_ref().map(Product::full_name))
    };
    assert!(gone.len() > 10);
    assert_eq!(gone.iter().map(names).collect::<Vec<_>>(), PYTHON.gone);
}

#[test]
fn rows_added_from_search_match_again() {
    let indexes = indexes();
    for row in line_up(&indexes, "butter", "", 3, false) {
        let line = Line::from_row("butter", row, &indexes);
        let mut again = line.clone();
        again.find(&indexes);
        assert_eq!(again, line);
    }
}

#[test]
fn bargains() {
    let Bargains { prices, today, answers } = &PYTHON.bargains;
    let history = History { prices: prices.clone() };
    let products = &SHELVES[&Store::TraderJoes].products;
    assert!(answers.iter().filter(|answer| !answer.is_empty()).count() > 5);
    for (product, answer) in products.iter().zip(answers) {
        assert_eq!(&history.bargain(product, today).unwrap_or_default(), answer);
    }
}
