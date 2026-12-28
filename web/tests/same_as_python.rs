//! Checks that the web app gives the same answers as the terminal app, using the bundled prices.

use std::fs;
use std::path::Path;
use std::process::Command;

use pricepal_web::basket::{Basket, Summary};
use pricepal_web::catalog::Catalog;
use pricepal_web::models::Product;
use pricepal_web::search::SearchIndex;
use serde::Deserialize;
use serde_json::Value;

#[derive(Deserialize)]
struct Answers {
    products: Vec<[String; 4]>,
    searches: Vec<Search>,
    basket: String,
    csv: String,
    summaries: Vec<Value>,
}

#[derive(Deserialize)]
struct Search {
    query: String,
    tj: Vec<String>,
    wf: Vec<String>,
    wf_like_first_tj: Vec<String>,
}

fn python_answers() -> Answers {
    let output = Command::new("uv")
        .args(["run", "python", "web/tests/python_answers.py"])
        .current_dir(concat!(env!("CARGO_MANIFEST_DIR"), "/.."))
        .output()
        .expect("uv should be installed");
    assert!(output.status.success(), "{}", String::from_utf8_lossy(&output.stderr));
    serde_json::from_slice(&output.stdout).unwrap()
}

fn catalog(name: &str) -> Catalog {
    let folder = Path::new(env!("CARGO_MANIFEST_DIR")).join("../src/pricepal/data");
    // An early date, so that no sale has ended.
    Catalog::parse(&fs::read_to_string(folder.join(name)).unwrap(), "2000-01-01").unwrap()
}

fn skus(products: &[Product]) -> Vec<String> {
    products.iter().map(|product| product.sku.clone()).collect()
}

#[test]
fn gives_the_same_answers() {
    let expected = python_answers();
    let (tj, wf) = (catalog("tj.json"), catalog("wf.json"));

    let products: Vec<&Product> = tj.products.iter().chain(&wf.products).collect();
    assert_eq!(products.len(), expected.products.len());
    for (product, answer) in products.into_iter().zip(expected.products) {
        let ours = [
            product.full_name(),
            product.price_text(false),
            product.unit_price_text(false),
            product.unit_price_text(true),
        ];
        assert_eq!(ours, answer);
    }

    let (tj, wf) = (SearchIndex::new(&tj.products), SearchIndex::new(&wf.products));
    assert!(expected.searches.len() > 60);
    for search in expected.searches {
        let query = &search.query;
        let first = tj.search(query, None, 50);
        assert_eq!(skus(&first), search.tj, "Trader Joe's: {query}");
        assert_eq!(skus(&wf.search(query, None, 50)), search.wf, "Whole Foods: {query}");
        let like = wf.search(query, first.first(), 50);
        assert_eq!(skus(&like), search.wf_like_first_tj, "Whole Foods after a choice: {query}");
    }

    let basket = Basket::parse(&expected.basket).unwrap();
    assert!(basket.lines.len() > 50);
    assert_eq!(basket.to_csv(true), expected.csv);
    for (prime, answer) in [false, true].into_iter().zip(expected.summaries) {
        let summary: Summary = basket.summary(prime);
        assert_eq!(serde_json::to_value(summary).unwrap(), answer);
    }
}
