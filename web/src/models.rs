//! Products and prices. All money is held as whole cents so totals never drift.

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

/// What a unit is measured in, and how much of that it is.
fn unit(name: &str) -> Option<(Unit, f64)> {
    Some(match name {
        "fz" | "floz" => (Unit::FluidOunce, 1.0),
        "oz" | "ounce" | "ounces" => (Unit::Ounce, 1.0),
        "lb" | "lbs" | "pound" | "pounds" => (Unit::Ounce, 16.0),
        "gl" | "gal" | "gallon" | "gallons" => (Unit::FluidOunce, 128.0),
        "qt" | "quart" | "quarts" => (Unit::FluidOunce, 32.0),
        "pt" | "pint" | "pints" => (Unit::FluidOunce, 16.0),
        "ml" => (Unit::FluidOunce, 1.0 / 29.5735),
        "l" | "lt" | "liter" | "liters" => (Unit::FluidOunce, 33.814),
        "g" | "gr" | "gram" | "grams" => (Unit::Ounce, 1.0 / 28.3495),
        "ct" | "count" | "each" => (Unit::Count, 1.0),
        "doz" | "dozen" => (Unit::Count, 12.0),
        _ => return None,
    })
}

const BIGGEST_CAN: f64 = 20.0; // fl oz

/// Whether a letter or digit would join onto this to make one word.
pub(crate) fn in_word(c: char) -> bool {
    c.is_alphanumeric() || c == '_'
}

/// Split off the word, or part of one, that some text starts with.
fn split_word(text: &str) -> (&str, &str) {
    text.split_at(text.find(|c| !in_word(c)).unwrap_or(text.len()))
}

/// Split off the unit that some text starts with, in lower case: "oz", or "floz" for "Fl. Oz".
pub(crate) fn split_unit(text: &str) -> (String, &str) {
    let (word, rest) = split_word(text);
    if word.eq_ignore_ascii_case("fl") {
        let (ounces, after) = split_word(skip(skip(rest, '.'), ' '));
        if ounces.eq_ignore_ascii_case("oz") {
            return ("floz".to_owned(), after);
        }
    }
    (word.to_ascii_lowercase(), rest)
}

/// Leave out the first letter if it's this one.
pub(crate) fn skip(text: &str, first: char) -> &str {
    text.strip_prefix(first).unwrap_or(text)
}

/// Split off the digits that some text starts with, and what's after the point: 12, or 1.5.
pub(crate) fn split_number(text: &str) -> (&str, &str) {
    let digits = |text: &str| text.bytes().take_while(u8::is_ascii_digit).count();
    let whole = digits(text);
    let parts = text[whole..].strip_prefix('.').map_or(0, digits);
    text.split_at(if parts > 0 { whole + 1 + parts } else { whole })
}

/// Find each run of digits in some text: where it starts, the digits, and what follows.
fn whole_numbers(text: &str) -> impl Iterator<Item = (usize, &str, &str)> {
    let mut at = 0;
    std::iter::from_fn(move || {
        let start = at + text[at..].find(|c: char| c.is_ascii_digit())?;
        let count = text[start..].bytes().take_while(u8::is_ascii_digit).count();
        at = start + count;
        Some((start, &text[start..at], &text[at..]))
    })
}

fn starts_word(text: &str, at: usize) -> bool {
    !text[..at].ends_with(in_word)
}

/// How many there are, in "4 x 250 ml".
fn times(name: &str) -> Option<&str> {
    whole_numbers(name).find_map(|(at, count, rest)| {
        let size = skip(skip(rest, ' ').strip_prefix(['x', 'X'])?, ' ');
        let after = size.trim_start_matches(|c: char| c.is_ascii_digit() || c == '.');
        let (unit, _) = split_word(skip(after, ' '));
        let known = ["fl", "oz", "fz", "ml"].iter().any(|known| unit.eq_ignore_ascii_case(known));
        (known && after.len() < size.len() && starts_word(name, at)).then_some(count)
    })
}

/// How many there are, in "Soda 4PK" or "Pack of 4".
fn multipack(name: &str) -> Option<&str> {
    let after = whole_numbers(name).find_map(|(at, count, rest)| {
        let (word, _) = split_word(skip(skip(rest, ' '), '-'));
        let pack = ["pk", "pack", "packs"].iter().any(|pack| word.eq_ignore_ascii_case(pack));
        pack.then_some((at, count))
    });
    let before = whole_numbers(name).find_map(|(at, count, rest)| {
        const PACK_OF: &str = "pack of ";
        let start = at.checked_sub(PACK_OF.len())?;
        let pack = name.get(start..at)?.eq_ignore_ascii_case(PACK_OF);
        (pack && starts_word(name, start) && !rest.starts_with(in_word)).then_some((start, count))
    });
    after.into_iter().chain(before).min().map(|(_, count)| count)
}

/// Find the package size in a product name.
///
/// "Soda 4PK, 12 fl oz" is four 12 fl oz cans. Returns `None` when there is no size, or when it's
/// unclear: in "Yogurt 4 Pack, 16 oz" the 16 oz could be one tub or all four.
pub fn parse_size(name: &str) -> Option<(f64, Unit)> {
    let mut found = None;
    let mut rest = name;
    while let Some(start) = rest.find(|c: char| c.is_ascii_digit()) {
        let (number, after) = split_number(&rest[start..]);
        let (word, after) = split_unit(after.strip_prefix([' ', '-']).unwrap_or(after));
        let Some((unit, each)) = unit(&word) else {
            // The number may still be the end of one, as the 5 is in "1.2.5 oz".
            rest = rest[start..].trim_start_matches(|c: char| c.is_ascii_digit());
            continue;
        };
        rest = after;
        // Only count grams at the end of a phrase, because "20g Protein" is nutrition, not size.
        let next = skip(after, ' ');
        let ends_phrase = next.is_empty() || next.starts_with([',', ')']);
        if ["g", "gr", "gram", "grams"].contains(&word.as_str()) && !ends_phrase {
            continue;
        }
        let size = (number.parse::<f64>().ok()? * each, unit);
        // "Eggs 12 Count, 12 ct" only says it twice.
        if found.is_some_and(|found| found != size) {
            return None;
        }
        found = Some(size);
    }
    let (mut amount, unit) = found?;
    if let Some(count) = times(name) {
        amount *= count.parse::<f64>().ok()?;
    } else if let Some(count) = multipack(name) {
        if unit != Unit::FluidOunce || amount > BIGGEST_CAN {
            return None;
        }
        amount *= count.parse::<f64>().ok()?;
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
