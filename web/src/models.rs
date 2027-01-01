//! Products and prices. All money is held as whole cents so totals never drift.

use std::fmt;

use serde::de::Visitor;
use serde::{Deserialize, Deserializer, Serialize};

use crate::sizes::{Amount, Unit, parse_size};

/// Every store PricePal knows, in the order they're shown.
#[derive(
    Clone, Copy, Debug, Default, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize,
)]
pub enum Store {
    #[default]
    #[serde(rename = "TJ")]
    TraderJoes,
    #[serde(rename = "WF")]
    WholeFoods,
    #[serde(rename = "LD")]
    Lidl,
    #[serde(rename = "WG")]
    Wegmans,
    #[serde(rename = "HT")]
    HarrisTeeter,
    #[serde(rename = "HM")]
    HMart,
}

impl Store {
    pub const ALL: [Store; 6] = [
        Store::TraderJoes,
        Store::WholeFoods,
        Store::Lidl,
        Store::Wegmans,
        Store::HarrisTeeter,
        Store::HMart,
    ];

    pub fn name(self) -> &'static str {
        match self {
            Store::TraderJoes => "Trader Joe's",
            Store::WholeFoods => "Whole Foods",
            Store::Lidl => "Lidl",
            Store::Wegmans => "Wegmans",
            Store::HarrisTeeter => "Harris Teeter",
            Store::HMart => "H Mart",
        }
    }

    pub fn code(self) -> &'static str {
        match self {
            Store::TraderJoes => "TJ",
            Store::WholeFoods => "WF",
            Store::Lidl => "LD",
            Store::Wegmans => "WG",
            Store::HarrisTeeter => "HT",
            Store::HMart => "HM",
        }
    }

    pub fn from_code(code: &str) -> Option<Self> {
        Self::ALL.into_iter().find(|store| store.code() == code)
    }

    /// Brands the store owns, by how the brand starts. Trader Joe's sells little else. "Produce"
    /// and the like are how Whole Foods labels loose fruit, vegetables, meat and fish.
    #[rustfmt::skip]
    fn house_brands(self) -> &'static [&'static str] {
        match self {
            Store::TraderJoes => &[""],
            Store::WholeFoods => &["365", "whole foods", "produce", "meat", "seafood"],
            Store::Lidl => &[
                "lidl", "alesto", "bellarom", "bon gelati", "butcher's specialty", "chef's corner",
                "cien", "combino", "coshida", "dentalux", "dulano", "fish market", "freshona",
                "furtrition", "gelatelli", "italiamo", "lupilu", "milbona", "nixe", "ocean sea",
                "peak harvest", "snack day", "sol&mar", "solevita", "sondey", "trattoria alfredo",
            ],
            Store::Wegmans => &["wegmans"],
            Store::HarrisTeeter => &[
                "harris teeter", "ht traders", "kroger", "private selection", "simple truth",
                "smart way",
            ],
            Store::HMart => &["h mart", "haio", "choripdong"],
        }
    }
}

/// Write cents as dollars for other programs, such as `1234.50`.
pub fn dollars(cents: i64) -> String {
    let sign = if cents < 0 { "-" } else { "" };
    format!("{sign}{}.{:02}", cents.unsigned_abs() / 100, cents.unsigned_abs() % 100)
}

/// Write cents as dollars for people, such as `$1,234.50`.
pub fn money(cents: i64) -> String {
    let sign = if cents < 0 { "-" } else { "" };
    let dollars = (cents.unsigned_abs() / 100).to_string();
    let mut grouped = String::new();
    for (digit, left) in dollars.chars().zip((0..dollars.len()).rev()) {
        grouped.push(digit);
        if left > 0 && left.is_multiple_of(3) {
            grouped.push(',');
        }
    }
    format!("{sign}${grouped}.{:02}", cents.unsigned_abs() % 100)
}

/// Where stores shelve things. Coffee and tea to drink right away are with the drinks.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Aisle {
    Produce,
    Meat,
    Seafood,
    Dairy,
    Deli,
    Bakery,
    Frozen,
    Pantry,
    Snacks,
    Coffee,
    Drinks,
    Alcohol,
    Health,
    Home,
    Baby,
    Pet,
}

impl Aisle {
    pub fn from_name(name: &str) -> Option<Self> {
        Some(match name {
            "produce" => Aisle::Produce,
            "meat" => Aisle::Meat,
            "seafood" => Aisle::Seafood,
            "dairy" => Aisle::Dairy,
            "deli" => Aisle::Deli,
            "bakery" => Aisle::Bakery,
            "frozen" => Aisle::Frozen,
            "pantry" => Aisle::Pantry,
            "snacks" => Aisle::Snacks,
            "coffee" => Aisle::Coffee,
            "drinks" => Aisle::Drinks,
            "alcohol" => Aisle::Alcohol,
            "health" => Aisle::Health,
            "home" => Aisle::Home,
            "baby" => Aisle::Baby,
            "pet" => Aisle::Pet,
            _ => return None,
        })
    }
}

/// Read an aisle. One that's new to this version of the app is no reason to refuse all the prices.
fn aisle<'de, D: Deserializer<'de>>(data: D) -> Result<Option<Aisle>, D::Error> {
    struct Name;
    impl Visitor<'_> for Name {
        type Value = Option<Aisle>;

        fn expecting(&self, to: &mut fmt::Formatter) -> fmt::Result {
            to.write_str("an aisle")
        }

        fn visit_str<E>(self, name: &str) -> Result<Self::Value, E> {
            Ok(Aisle::from_name(name))
        }
    }
    data.deserialize_str(Name)
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Product {
    #[serde(default)]
    pub store: Store,
    pub name: String,
    pub cents: i64,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub sku: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub brand: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub size: String,
    /// Nothing if the store doesn't say.
    #[serde(default, skip_serializing_if = "Option::is_none", deserialize_with = "aisle")]
    pub aisle: Option<Aisle>,
    /// For multipacks whose name gives only the size of one can. 0 if it doesn't say how many.
    #[serde(default = "one", skip_serializing_if = "is_one")]
    pub pack: u32,
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub per_lb: bool,
    #[serde(default = "yes", skip_serializing_if = "is_true")]
    pub in_stock: bool,
    /// What it costs off sale and, at Whole Foods, what Prime members pay and the sale's last day.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub regular_cents: Option<i64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub prime_cents: Option<i64>,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub sale_ends: String,
}

fn one() -> u32 {
    1
}

fn yes() -> bool {
    true
}

#[expect(clippy::trivially_copy_pass_by_ref, reason = "serde passes a reference")]
fn is_one(value: &u32) -> bool {
    *value == 1
}

#[expect(clippy::trivially_copy_pass_by_ref, reason = "serde passes a reference")]
fn is_true(value: &bool) -> bool {
    *value
}

impl Product {
    /// Whether this is the store's own brand, or has no brand at all, like loose carrots.
    pub fn house(&self) -> bool {
        if self.brand.is_empty() {
            return self.store != Store::HMart;
        }
        let brand = self.brand.to_lowercase();
        self.store.house_brands().iter().any(|name| brand.starts_with(name))
    }

    /// The name with its size, when the size says something the name doesn't.
    pub fn full_name(&self) -> String {
        let mut name = self.name.clone();
        let size = self.size.to_lowercase();
        if size != "1 each" && !name.to_lowercase().contains(&size) {
            name = format!("{name}, {}", self.size);
        }
        if self.pack > 1 {
            name = format!("{name} ({}-pack)", self.pack);
        }
        name
    }

    /// The brand, unless it's only how Whole Foods labels loose produce, meat and fish.
    pub fn brand_name(&self) -> Option<&str> {
        let label =
            ["", "produce", "meat", "seafood"].contains(&self.brand.to_lowercase().as_str());
        (!label).then_some(&self.brand)
    }

    /// How much one unit of the price buys, or `None` if that isn't known.
    pub fn amount(&self) -> Option<Amount> {
        let text = if self.size.is_empty() { &self.name } else { &self.size };
        let (size, unit) = if self.per_lb { (16.0, Unit::Ounce) } else { parse_size(text)? };
        (self.pack > 0).then(|| (size * f64::from(self.pack), unit))
    }

    pub fn price(&self, prime: bool) -> i64 {
        self.prime_cents.filter(|_| prime).unwrap_or(self.cents)
    }

    pub fn price_text(&self, prime: bool) -> String {
        money(self.price(prime)) + if self.per_lb { "/lb" } else { "" }
    }

    /// Price per ounce, fluid ounce or item, or nothing when the size isn't known.
    pub fn unit_price_text(&self, prime: bool) -> String {
        match self.amount() {
            None | Some((1.0, Unit::Count)) => String::new(),
            Some((amount, unit)) => {
                let cents = self.price(prime) as f64 / amount;
                if cents < 99.95 {
                    format!("{cents:.1}¢/{}", unit.label())
                } else {
                    format!("{}/{}", money(cents.round_ties_even() as i64), unit.label())
                }
            }
        }
    }
}
