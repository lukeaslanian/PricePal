use pricepal_web::basket::Basket;
use pricepal_web::catalog::Catalog;
use pricepal_web::models::{Store, money};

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
    let mut basket = Basket::parse(SAVED).unwrap();
    assert_eq!(basket.reprice(Store::WholeFoods, &catalog.products), 0);
    assert_eq!(basket.summary(false).wf_only, 400);
    assert_eq!(basket.reprice(Store::WholeFoods, &[]), 1);
    assert_eq!(basket.summary(false).wf_only, 400);
    assert_eq!(Basket::parse(&basket.to_json()), Some(basket));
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
