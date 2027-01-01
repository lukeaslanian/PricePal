//! Checks of baskets, codes and saved data that don't need the terminal app.

// A test may panic, because that's how it fails.
#![allow(clippy::indexing_slicing, clippy::unwrap_used)]

use std::collections::BTreeMap;

use pricepal_web::basket::{Basket, Line};
use pricepal_web::catalog::Catalog;
use pricepal_web::codes::{barcode, qr, secret};
use pricepal_web::history::History;
use pricepal_web::models::{Aisle, Product, Store, money};
use pricepal_web::search::{SearchIndex, line_up};
use pricepal_web::shopping_list;

const CATALOG: &str = r#"{"store": "WF", "location_id": "1", "location": "Here",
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
    assert_eq!(Basket::parse(&basket.to_json().unwrap()), Some(basket));

    // This one was picked by hand, and isn't listed any more.
    let mut old = Basket::parse(&SAVED.replace("b1", "gone")).unwrap();
    let gone = old.refresh(&indexes);
    assert_eq!(gone[0].0.sku, "gone");
    assert_eq!(gone[0].1.as_ref(), index.products.first());
    assert_eq!(old.lines[0].products[&Store::WholeFoods], index.products[0]);
    assert!(old.refresh(&indexes).is_empty());
}

#[test]
fn prices_from_newer_versions_still_work() {
    let read = |more| {
        let text = CATALOG.replace("\"Oats\",", &format!("\"Oats, 12 oz\", {more}"));
        Catalog::parse(&text, "2026-12-28").unwrap().products.remove(0)
    };
    assert_eq!(read(r#""aisle": "pantry","#).aisle, Some(Aisle::Pantry));
    let new = read(r#""aisle": "cafe", "color": ["tan"], "pack": 0,"#);
    assert_eq!(new.aisle, None);
    // Without knowing how many there are, there's no price per ounce.
    assert_eq!((new.price_text(false), new.unit_price_text(false)), ("$2.00".into(), "".into()));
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
    assert_eq!(secret(&basket(&["oatmeal raisin cookies"]), 0), "ONE SMART COOKIE");
    assert_eq!(secret(&basket(&["peanut butter", "jelly"]), 0), "PB & J DETECTED");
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

/// Rolls the same numbers every time, so that whatever goes wrong can be repeated.
struct Dice(u64);

impl Dice {
    fn roll(&mut self, sides: usize) -> usize {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        (self.0 >> 8) as usize % sides
    }

    fn pick<T: Clone>(&mut self, some: &[T]) -> T {
        some[self.roll(some.len())].clone()
    }

    fn text(&mut self) -> String {
        let pieces = [
            "milk",
            "eggs",
            "egg",
            "frozen peas",
            "lemon",
            "x",
            "of",
            "dozen",
            "half",
            "pack of",
            "1/2",
            "1,000",
            "99999999999999999999",
            "0",
            "1",
            "12",
            ".5",
            "oz",
            "fl oz",
            "lb",
            "ct",
            "g",
            "sq ft",
            "²",
            "½",
            "⅓",
            "⁄",
            "×",
            "(",
            ")",
            "[",
            "]",
            "{",
            "}",
            "TJ:1",
            "HM:-",
            "%",
            "%4",
            "%zz",
            "%F0",
            "&",
            "+",
            "#list=",
            "'",
            "’",
            "\"",
            ",",
            ", ",
            " - ",
            " – ",
            "-",
            ".",
            ":",
            "/",
            "\n",
            "\r",
            "\t",
            "\u{a0}",
            "\0",
            "™",
            "ﬁ",
            "é",
            "e\u{301}",
            "ß",
            "İ",
            "김치",
            "日本",
            "🍎",
            "organic",
            "store brand",
            "with",
            "no",
            "in",
            "multipack",
        ];
        let some = self.roll(8);
        let gaps = ["", " ", "  "];
        (0..some).map(|_| self.pick(&pieces).to_owned() + self.pick(&gaps)).collect()
    }

    fn product(&mut self, store: Store) -> Product {
        let text = self.text();
        let name = self.pick(&["Milk", "Large Eggs", "Lemons", "Whole Milk, 64 fl oz", &text]);
        Product {
            store,
            name: name.to_owned(),
            cents: self.pick(&[100, 399, 0, 1, -5, i64::MAX, i64::MIN]),
            sku: self.pick(&["", "1", "2", "3"]).to_owned(),
            brand: self.text(),
            size: self.text(),
            aisle: self.pick(&[None, Some(Aisle::Produce), Some(Aisle::Dairy)]),
            pack: self.pick(&[1, 1, 0, 4, u32::MAX]),
            per_lb: self.roll(5) == 0,
            in_stock: self.roll(5) > 0,
            regular_cents: self.pick(&[None, Some(500), Some(i64::MIN)]),
            prime_cents: self.pick(&[None, Some(90), Some(i64::MAX)]),
            sale_ends: self.text(),
        }
    }
}

#[test]
fn nothing_odd_stops_the_app() {
    let mut dice = Dice(2027);
    let stores = [Store::TraderJoes, Store::WholeFoods, Store::HMart];
    for _ in 0..300 {
        let indexes = stores.map(|store| {
            let many = dice.roll(12);
            (store, SearchIndex::new((0..many).map(|_| dice.product(store)).collect()))
        });
        let indexes: BTreeMap<Store, &SearchIndex> =
            indexes.iter().map(|(store, index)| (*store, index)).collect();
        let mut text: String = (0..3).map(|_| dice.text() + "\n").collect();
        text += "2 milk {TJ:1 WF:-}";
        for query in text.lines() {
            line_up(&indexes, query, &dice.text(), 5, false);
        }
        let find = |store, sku: &str| {
            indexes[&store].products.iter().find(|product| product.sku == sku).cloned()
        };
        let items = shopping_list::parse(&text).into_iter();
        let mut basket =
            Basket::new(items.map(|item| shopping_list::to_line(item, &indexes, find)).collect());
        for line in &mut basket.lines {
            line.label += &dice.text();
            line.quantity = dice.pick(&[1, 7, u32::MAX]);
            let store = dice.pick(&stores);
            let old = dice.product(store);
            line.products.insert(store, old);
        }

        // What's saved or shared comes back the same.
        let saved = basket.to_json().unwrap();
        assert_eq!(Basket::parse(&saved).as_ref(), Some(&basket));
        let hash = shopping_list::share_hash(&basket.lines);
        let list = shopping_list::write(&basket.lines).replace('\n', ",");
        assert_eq!(shopping_list::from_hash(&hash), Some(list));
        // And what's damaged may not make sense, but it can't do any harm.
        shopping_list::from_hash(&format!("#list={}", dice.text()));
        let mut damaged = saved.into_bytes();
        let (from, to) = (dice.roll(damaged.len()), dice.roll(40));
        damaged.drain(from..(from + to).min(damaged.len()));
        let damaged = String::from_utf8_lossy(&damaged);
        let _ = Catalog::parse(&damaged, "2027-01-01");
        basket.lines.extend(Basket::parse(&damaged).unwrap_or_default().lines);

        basket.refresh(&indexes);
        for prime in [false, true] {
            let advice = basket.advice(&stores, prime);
            let saved = advice.singles.first().map_or(0, |plan| plan.cents);
            barcode(&secret(&basket, saved));
            basket.to_csv(&stores, prime);
            for product in basket.lines.iter().flat_map(|line| line.products.values()) {
                let (price, each) = (product.price_text(prime), product.unit_price_text(prime));
                assert!(!price.is_empty() && !each.contains("inf") && !each.contains("NaN"));
                let prices = vec![("2026-01-01".to_owned(), product.cents), (dice.text(), 5)];
                let history = History { prices: [(product.sku.clone(), prices)].into() };
                history.bargain(product, "2027-01-01");
                history.bargain(product, &dice.text());
            }
        }
        barcode(&dice.text());
        qr(&hash);
    }
}
