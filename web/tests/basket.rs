use std::collections::BTreeMap;

use pricepal_web::basket::{Basket, Line};
use pricepal_web::catalog::Catalog;
use pricepal_web::codes::{barcode, qr, secret};
use pricepal_web::models::{Store, money};
use pricepal_web::search::SearchIndex;

const CATALOG: &[u8] = br#"{"store": "WF", "location_id": "1", "location": "Here",
    "as_of": "2026-12-27", "products": [{"name": "Oats", "cents": 200, "sku": "b1",
    "regular_cents": 300, "prime_cents": 180, "sale_ends": "2026-12-30"}]}"#;
const SAVED: &str = r#"{"version": 1, "lines": [{"label": "oats", "quantity": 2, "tj": null,
    "wf": {"store": "WF", "name": "Oats", "cents": 100, "sku": "b1"}}]}"#;

#[test]
fn sales_end() {
    let price = |today| Catalog::parse(CATALOG, today).unwrap().products[0].price(true);
    assert_eq!(price("2026-12-30"), 180);
    assert_eq!(price("2026-12-31"), 300);
}

#[test]
fn saved_baskets_get_current_prices() {
    let catalog = Catalog::parse(CATALOG, "2026-12-28").unwrap();
    let index = SearchIndex::new(catalog.products);
    let indexes = BTreeMap::from([(Store::WholeFoods, &index)]);
    let mut basket = Basket::parse(SAVED).unwrap();
    assert!(basket.refresh(&indexes).is_empty());
    assert_eq!(basket.plan(&[Store::WholeFoods], false).unwrap().cents, 400);
    assert_eq!(Basket::parse(&basket.to_json()), Some(basket));

    // This one was picked by hand, and isn't listed any more.
    let mut old = Basket::parse(&SAVED.replace("b1", "gone")).unwrap();
    let gone = old.refresh(&indexes);
    assert_eq!(gone[0].0.sku, "gone");
    assert_eq!(gone[0].1.as_ref(), index.products.first());
    assert_eq!(old.lines[0].products[&Store::WholeFoods], index.products[0]);
    assert!(old.refresh(&indexes).is_empty());
}

#[test]
fn damaged_baskets_are_refused() {
    assert_eq!(Basket::parse("{"), None);
    assert_eq!(Basket::parse(&SAVED.replace("\"quantity\": 2", "\"quantity\": 0")), None);
}

#[test]
fn money_has_commas() {
    assert_eq!(money(123_456_789), "$1,234,567.89");
    assert_eq!(money(-5), "-$0.05");
}

/// Read a barcode back, the way a scanner does: from the widths of its bars and spaces.
fn scan((bars, width): (Vec<(u32, u32)>, u32)) -> String {
    let dark = |at: u32| bars.iter().any(|&(start, wide)| (start..start + wide).contains(&at));
    // Every symbol is 11 wide and the stop is 13, and two of the same never sit side by side.
    assert_eq!(width % 11, 2);
    let symbols: Vec<Vec<bool>> =
        (0..width / 11).map(|n| (n * 11..n * 11 + 11).map(dark).collect()).collect();
    let known: Vec<Vec<bool>> = (0..95)
        .map(|value| {
            let (bars, _) = barcode(&char::from(value + 32).to_string());
            let dark = |at: u32| bars.iter().any(|&(start, wide)| at >= start && at < start + wide);
            (11..22).map(dark).collect()
        })
        .collect();
    let text = &symbols[1..symbols.len() - 2];
    let value = |symbol| known.iter().position(|each| each == symbol).unwrap() as u8;
    text.iter().map(|symbol| char::from(value(symbol) + 32)).collect()
}

#[test]
fn the_barcode_hides_a_message_about_the_basket() {
    let basket = |labels: &[&str]| Basket::new(labels.iter().map(|each| Line::new(each)).collect());
    assert_eq!(secret(&basket(&[]), 0), "FEED ME A LIST");
    assert_eq!(secret(&basket(&["whole wheat flour"]), 0), "FLOUR POWER");
    assert_eq!(secret(&basket(&["batteries"]), 0), "1 THING, 0 REGRETS");
    let mut both = basket(&["flour", "rice"]);
    let first = secret(&both, 0);
    both.lines[0].quantity += 1;
    assert_ne!(secret(&both, 0), first);
    assert_eq!(scan(barcode("FLOUR POWER!")), "FLOUR POWER!");
    // From the standard: "Wikipedia" has the check value 88.
    let (bars, width) = barcode("Wikipedia");
    assert_eq!(width, 11 * 11 + 13);
    assert_eq!(bars.len(), 11 * 3 + 4);
}

#[test]
fn qr_codes_have_a_limit() {
    let (path, size) = qr("https://lukeaslanian.com/pricepal/#list=milk").unwrap();
    assert!(path.starts_with("M0 0h1v1h-1z"));
    assert_eq!(size, 29);
    assert_eq!(qr(&"a".repeat(2000)), None);
}
