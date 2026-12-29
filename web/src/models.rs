//! Products and prices. All money is held as whole cents so totals never drift.

use std::sync::LazyLock;

use regex::Regex;
use serde::{Deserialize, Serialize};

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

/// Write cents as dollars, such as `$1,234.50`.
pub fn money(cents: i64) -> String {
    let sign = if cents < 0 { "-" } else { "" };
    let dollars = (cents.abs() / 100).to_string();
    let mut grouped = String::new();
    for (position, digit) in dollars.chars().enumerate() {
        if position > 0 && (dollars.len() - position).is_multiple_of(3) {
            grouped.push(',');
        }
        grouped.push(digit);
    }
    format!("{sign}${grouped}.{:02}", cents.abs() % 100)
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Unit {
    FluidOunce,
    Ounce,
    Count,
}

impl Unit {
    fn label(self) -> &'static str {
        match self {
            Unit::FluidOunce => "fl oz",
            Unit::Ounce => "oz",
            Unit::Count => "ct",
        }
    }
}

struct SizePattern {
    pattern: Regex,
    unit: Unit,
    factor: f64,
    /// Only count it at the end of a phrase, because "20g Protein" is nutrition, not size.
    ends_phrase: bool,
}

static SIZES: LazyLock<Vec<SizePattern>> = LazyLock::new(|| {
    [
        (r"fl\.? ?oz|fz", Unit::FluidOunce, 1.0),
        (r"ounces?|oz", Unit::Ounce, 1.0),
        (r"pounds?|lbs?", Unit::Ounce, 16.0),
        (r"gallons?|gl|gal", Unit::FluidOunce, 128.0),
        (r"quarts?|qt", Unit::FluidOunce, 32.0),
        (r"pints?|pt", Unit::FluidOunce, 16.0),
        (r"ml", Unit::FluidOunce, 1.0 / 29.5735),
        (r"liters?|lt|l", Unit::FluidOunce, 33.814),
        (r"grams?|gr|g", Unit::Ounce, 1.0 / 28.3495),
        (r"count|ct|each", Unit::Count, 1.0),
        (r"doz(?:en)?", Unit::Count, 12.0),
    ]
    .into_iter()
    .map(|(names, unit, factor)| SizePattern {
        pattern: regex(&format!(r"(?i)(\d+(?:\.\d+)?)[ -]?(?:{names})\b")),
        unit,
        factor,
        ends_phrase: names.starts_with("grams"),
    })
    .collect()
});
static MULTIPACK: LazyLock<Regex> =
    LazyLock::new(|| regex(r"(?i)(\d+) ?-?(?:pk|packs?)\b|\bpack of (\d+)\b"));
static TIMES: LazyLock<Regex> =
    LazyLock::new(|| regex(r"(?i)\b(\d+) ?x ?[\d.]+ ?(?:fl|oz|fz|ml)\b"));
const BIGGEST_CAN: f64 = 20.0; // fl oz

pub(crate) fn regex(pattern: &str) -> Regex {
    Regex::new(pattern).expect("the pattern is valid")
}

/// Find the package size in a product name.
///
/// "Soda 4PK, 12 fl oz" is four 12 fl oz cans. Returns `None` when there is no size, or when it's
/// unclear: in "Yogurt 4 Pack, 16 oz" the 16 oz could be one tub or all four.
pub fn parse_size(name: &str) -> Option<(f64, Unit)> {
    let mut sizes = SIZES.iter().flat_map(|size| {
        size.pattern
            .captures_iter(name)
            .filter(|found| {
                let rest = &name[found.get_match().end()..];
                let rest = rest.strip_prefix(' ').unwrap_or(rest);
                !size.ends_phrase || rest.is_empty() || rest.starts_with([',', ')'])
            })
            .filter_map(|found| Some((found[1].parse::<f64>().ok()? * size.factor, size.unit)))
    });
    let (mut amount, unit) = sizes.next()?;
    // "Eggs 12 Count, 12 ct" only says it twice.
    if sizes.any(|other| other != (amount, unit)) {
        return None;
    }
    if let Some(times) = TIMES.captures(name) {
        amount *= times[1].parse::<f64>().ok()?; // "4 x 250 ml"
    } else if let Some(pack) = MULTIPACK.captures(name) {
        if unit != Unit::FluidOunce || amount > BIGGEST_CAN {
            return None;
        }
        amount *= pack.get(1).or(pack.get(2))?.as_str().parse::<f64>().ok()?;
    }
    (amount > 0.0).then_some((amount, unit))
}

/// About how many ounces one weighs, for things sold both singly and by the pound.
pub(crate) fn one_weighs(fruit: &str) -> Option<f64> {
    Some(match fruit {
        "lime" => 3.0,
        "lemon" => 4.0,
        "avocado" | "banana" | "nectarine" | "peach" | "pepper" | "tomato" => 6.0,
        "apple" | "pear" | "zucchini" => 7.0,
        "orange" => 8.0,
        "onion" | "potato" => 9.0,
        "cucumber" | "mango" => 11.0,
        "grapefruit" => 14.0,
        _ => return None,
    })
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
    /// For multipacks whose name gives only the size of one can.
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
    pub fn amount(&self) -> Option<(f64, Unit)> {
        let text = if self.size.is_empty() { &self.name } else { &self.size };
        let size = if self.per_lb { Some((16.0, Unit::Ounce)) } else { parse_size(text) };
        size.map(|(amount, unit)| (amount * f64::from(self.pack), unit))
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
