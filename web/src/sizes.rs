//! Reading amounts off labels and shopping lists, such as "12 x 1/2 lb" and "dozen eggs".

use std::borrow::Cow;

use crate::text::{is_digit, lower, split_while};

/// What amounts are measured in, once "2 gallons" is 256 fluid ounces.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum Unit {
    FluidOunce,
    Ounce,
    Count,
    SquareFoot,
}

impl Unit {
    pub fn label(self) -> &'static str {
        match self {
            Unit::FluidOunce => "fl oz",
            Unit::Ounce => "oz",
            Unit::Count => "ct",
            Unit::SquareFoot => "sq ft",
        }
    }
}

pub type Amount = (f64, Unit);

/// What a unit is measured in, and how much of that it is. Packs have no measure.
fn unit(name: &str) -> Option<(Option<Unit>, f64)> {
    let (unit, each) = match name {
        "fz" | "floz" => (Unit::FluidOunce, 1.0),
        "gallon" | "gallons" | "gal" | "gl" => (Unit::FluidOunce, 128.0),
        "quart" | "quarts" | "qt" => (Unit::FluidOunce, 32.0),
        "pint" | "pints" | "pt" => (Unit::FluidOunce, 16.0),
        "ml" => (Unit::FluidOunce, 1.0 / 29.5735),
        "liter" | "liters" | "lt" | "l" => (Unit::FluidOunce, 33.814),
        "ounce" | "ounces" | "oz" => (Unit::Ounce, 1.0),
        "pound" | "pounds" | "lb" | "lbs" => (Unit::Ounce, 16.0),
        "gram" | "grams" | "gr" | "g" => (Unit::Ounce, 1.0 / 28.3495),
        "kg" => (Unit::Ounce, 1000.0 / 28.3495),
        "sqft" => (Unit::SquareFoot, 1.0),
        "count" | "counts" | "ct" | "each" | "ea" => (Unit::Count, 1.0),
        "dozen" | "doz" | "dz" => (Unit::Count, 12.0),
        "pack" | "packs" | "pk" => return Some((None, 1.0)),
        _ => return None,
    };
    Some((Some(unit), each))
}

fn is_grams(word: &str) -> bool {
    matches!(word, "gram" | "grams" | "gr" | "g")
}

fn is_capacity(word: &str) -> bool {
    matches!(word, "gallon" | "gallons" | "gal" | "gl" | "quart" | "quarts" | "qt")
}

/// Units that can go without a number, as in "a dozen eggs" and "gallon of milk".
fn can_be_alone(word: &[u8]) -> bool {
    matches!(word, b"dozen" | b"gallon" | b"quart" | b"pint" | b"liter" | b"pound" | b"lb")
}

fn number(word: &[u8]) -> Option<f64> {
    Some(match word {
        b"one" => 1.0,
        b"two" => 2.0,
        b"three" => 3.0,
        b"four" => 4.0,
        b"five" => 5.0,
        b"six" => 6.0,
        b"seven" => 7.0,
        b"eight" => 8.0,
        b"nine" => 9.0,
        b"ten" => 10.0,
        _ => return None,
    })
}

fn fraction(sign: char) -> Option<f64> {
    Some(match sign {
        '¼' => 0.25,
        '½' => 0.5,
        '¾' => 0.75,
        '⅓' => 1.0 / 3.0,
        '⅔' => 2.0 / 3.0,
        _ => return None,
    })
}

/// Words that an amount can start with. Every word of every name is checked, and comparing bytes is
/// the fastest way.
fn starts_amount(word: &[u8]) -> bool {
    matches!(word, b"half" | b"pack") || can_be_alone(word) || number(word).is_some()
}

/// What follows a number that only says how many there are.
fn is_piece(word: &str) -> bool {
    matches!(word, "bag" | "bags" | "pc" | "pcs" | "piece" | "pieces")
}

/// What may follow the number in "250 ml x 4 cans".
fn is_holder(word: &str) -> bool {
    matches!(word, "bottles" | "bowls" | "cans" | "cups" | "sticks" | "t")
        || is_piece(word)
        || unit(word).is_some()
}

const BIGGEST_CAN: f64 = 20.0; // fl oz
/// "12 eggs" is a dozen eggs, but "2 eggs" on a list means two boxes.
const FEWEST_EGGS: f64 = 6.0;
const EGG_WORDS: usize = 4;
/// No label means less or more than this, in ounces and so on.
const LEAST: f64 = 0.001;
const MOST: f64 = 1_000_000.0;

/// A number, a word, or any other character, and where it is.
#[derive(Clone, Copy, Debug, Default)]
struct Token<'a> {
    start: usize,
    end: usize,
    number: Option<f64>,
    word: &'a str,
    sign: Option<char>,
}

/// Split off the number that some text starts with, such as 12, 1.5, .5 or 1,000.
fn split_number(text: &str) -> Option<(f64, &str)> {
    let (digits, mut rest) = split_while(text, is_digit);
    let mut said = digits.to_owned();
    if (1..=3).contains(&digits.len()) {
        while let Some((three, after)) = rest.strip_prefix(',').map(|it| split_while(it, is_digit))
            && three.len() == 3
        {
            said += three;
            rest = after;
        }
    }
    if said.len() == digits.len()
        && let Some((parts, after)) = rest.strip_prefix('.').map(|it| split_while(it, is_digit))
        && !parts.is_empty()
    {
        said = format!("{digits}.{parts}");
        rest = after;
    }
    Some((said.parse().ok()?, rest))
}

fn read_tokens(text: &str) -> Vec<Token<'_>> {
    let mut tokens = Vec::new();
    let mut rest = text;
    while let Some(first) = rest.chars().next() {
        let start = text.len() - rest.len();
        let mut token = Token { start, ..Token::default() };
        if first.is_ascii_lowercase() {
            (token.word, rest) = split_while(rest, |c| c.is_ascii_lowercase());
        } else if let Some((number, after)) = split_number(rest) {
            token.number = Some(number);
            rest = after;
        } else {
            token.sign = Some(first);
            rest = rest.strip_prefix(first).unwrap_or_default();
        }
        token.end = text.len() - rest.len();
        if !matches!(first, ' ' | '\t'..='\r') {
            tokens.push(token);
        }
    }
    tokens
}

/// Whether there could be an amount in there at all, because most names have none.
fn may_have_amount(text: &str) -> bool {
    // What isn't ASCII may be a ½.
    text.bytes().any(|byte| byte.is_ascii_digit() || !byte.is_ascii())
        || text.as_bytes().split(|byte| !byte.is_ascii_lowercase()).any(starts_amount)
}

/// An amount, and where the text says it.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Measure {
    /// Packs have none.
    pub unit: Option<Unit>,
    pub amount: f64,
    pub start: usize,
    pub end: usize,
    /// It's for the whole package, as in "4 x 250 ml".
    pub whole: bool,
    /// It only counts when nothing else does, as in "20 bags".
    pub weak: bool,
}

/// Finds the measures in some text that's in lower case.
///
/// Places count tokens, and every reading also says where the rest starts.
struct Scanner<'a> {
    tokens: Vec<Token<'a>>,
    /// "Trash Bags, 13 Gallon" says how much fits in one rather than how much there is.
    bags: bool,
}

impl<'a> Scanner<'a> {
    fn new(text: &'a str) -> Self {
        let tokens = if may_have_amount(text) { read_tokens(text) } else { Vec::new() };
        let bags = tokens.iter().any(|token| matches!(token.word, "bag" | "bags"));
        Self { tokens, bags }
    }

    /// The token at a place, or a blank one beyond the end.
    fn at(&self, place: usize) -> Token<'a> {
        self.tokens.get(place).copied().unwrap_or_default()
    }

    fn before(&self, place: usize) -> Token<'a> {
        place.checked_sub(1).map(|place| self.at(place)).unwrap_or_default()
    }

    fn word(&self, place: usize) -> &'a str {
        self.at(place).word
    }

    fn is_times(&self, place: usize) -> bool {
        self.word(place) == "x" || matches!(self.at(place).sign, Some('*' | '×'))
    }

    fn skip(&self, place: usize, sign: char) -> usize {
        place + usize::from(self.at(place).sign == Some(sign))
    }

    /// Read "1/2" or "½".
    fn fraction(&self, place: usize) -> Option<(f64, usize)> {
        let (top, bottom) = (self.at(place).number, self.at(place + 2).number);
        if let (Some(top), Some(bottom)) = (top, bottom)
            && matches!(self.at(place + 1).sign, Some('/' | '⁄'))
            && [1.0, 2.0, 3.0, 5.0, 7.0].contains(&top)
            && [2.0, 3.0, 4.0, 8.0].contains(&bottom)
        {
            return (top < bottom).then_some((top / bottom, place + 3));
        }
        Some((fraction(self.at(place).sign?)?, place + 1))
    }

    fn number(&self, place: usize) -> Option<(f64, usize)> {
        if let Some(found) = self.fraction(place) {
            return Some(found);
        }
        let (token, before) = (self.at(place), self.before(place));
        if let Some(number) = number(token.word.as_bytes())
            && self.word(place + 1).len() > 1
        {
            return Some((number, place + 1));
        }
        if token.word == "half" && before.word != "and" && before.sign != Some('&') {
            let article = self.word(place + 1) == "a";
            return Some((0.5, place + if article { 2 } else { 1 }));
        }
        let number = token.number?;
        // In "vitamin B12" the number belongs to the letter.
        if before.word.len() == 1 && before.word != "x" && before.end == token.start {
            return None;
        }
        // "1 1/2" or "1-1/2"
        let more = self.fraction(self.skip(place + 1, '-'));
        Some(more.map_or((number, place + 1), |(more, rest)| (number + more, rest)))
    }

    fn unit(&self, place: usize) -> Option<(Option<Unit>, f64, usize)> {
        let place = self.skip(place, '-');
        let (word, after) = (self.word(place), self.skip(place + 1, '.'));
        match (word, self.word(after)) {
            ("fl", "oz") => {
                return Some((Some(Unit::FluidOunce), 1.0, self.skip(after + 1, '.')));
            }
            ("sq" | "square", "ft" | "feet" | "foot") => {
                return Some((Some(Unit::SquareFoot), 1.0, self.skip(after + 1, '.')));
            }
            ("ft", _) if self.at(after).sign == Some('²') => {
                return Some((Some(Unit::SquareFoot), 1.0, after + 1));
            }
            _ => {}
        }
        if self.bags && is_capacity(word) {
            return None;
        }
        // Grams only count at the end of a phrase, because "20g Protein" is nutrition.
        let ends = after >= self.tokens.len() || matches!(self.at(after).sign, Some(',' | ')'));
        if is_grams(word) && !ends && !self.is_times(after) {
            return None;
        }
        unit(word).map(|(unit, each)| (unit, each, after))
    }

    /// Read a number and its unit.
    fn simple(&self, place: usize) -> Option<(Option<Unit>, f64, usize)> {
        let (number, place) = self.number(place)?;
        let (unit, each, rest) = self.unit(place)?;
        Some((unit, number * each, rest))
    }

    fn measure(&self, place: usize) -> Option<(Measure, usize)> {
        let found = |unit, amount, rest: usize| {
            let (start, end) = (self.at(place).start, self.before(rest).end);
            (Measure { unit, amount, start, end, whole: false, weak: false }, rest)
        };
        let whole = |(measure, rest)| Some((Measure { whole: true, ..measure }, rest));
        let weak = |(measure, rest)| Some((Measure { weak: true, ..measure }, rest));
        if self.word(place) == "pack" && self.word(place + 1) == "of" {
            let many = self.at(place + 2).number.filter(|many| *many > 0.0)?;
            return Some(found(None, many, place + 3));
        }
        if let Some((unit, amount, rest)) = self.simple(place) {
            let by = self.skip(rest, ')');
            let many = self.at(by + 1).number.filter(|many| *many > 0.0 && self.is_times(by));
            if let (Some(many), Some(_)) = (many, unit) {
                // "250 ml x 4"
                let rest = by + if is_holder(self.word(by + 2)) { 3 } else { 2 };
                return whole(found(unit, amount * many, rest));
            }
            return Some(found(unit, amount, rest));
        }
        let Some((many, after)) = self.number(place) else {
            return weak(self.alone(place).map(|(unit, each)| found(unit, each, place + 1))?);
        };
        if self.is_times(after)
            && let Some((unit @ Some(_), each, rest)) = self.simple(after + 1)
        {
            // "4 x 250 ml"
            return whole(found(unit, each * many, rest));
        }
        let (word, follows) = (self.word(after), self.word(after + 1));
        // Eggs that are also weighed are still sold by the dozen.
        if many >= FEWEST_EGGS && self.are_eggs(after) {
            return whole(found(Some(Unit::Count), many, after));
        }
        let bags = matches!(word, "tea" | "total") && matches!(follows, "bag" | "bags");
        if is_piece(word) || bags {
            return weak(found(Some(Unit::Count), many, after));
        }
        None
    }

    /// Whether eggs come next, as in "12 eggs" and "18 large brown eggs".
    fn are_eggs(&self, place: usize) -> bool {
        let mut words = (place..place + EGG_WORDS).map(|each| (each, self.word(each)));
        let eggs = words.find(|(_, word)| matches!(*word, "" | "egg" | "eggs"));
        // But "12 grain egg bread" is no dozen.
        eggs.is_some_and(|(each, word)| word == "eggs" || word == "egg" && each == place)
    }

    /// Read a unit without a number, as in "gallon of milk", but not in "gallon bags".
    fn alone(&self, place: usize) -> Option<(Option<Unit>, f64)> {
        let word = self.word(place);
        if !can_be_alone(word.as_bytes()) || self.bags && is_capacity(word) {
            return None;
        }
        let ends = place + 1 == self.tokens.len();
        let starts = place == 0 || matches!(self.before(place).word, "a" | "one");
        let said = ends || starts && matches!(word, "dozen" | "gallon");
        if self.word(place + 1) != "of" && (matches!(word, "pound" | "lb") || !said) {
            return None;
        }
        unit(word)
    }

    fn read(&self) -> Vec<Measure> {
        let (mut found, mut next) = (Vec::new(), 0);
        for (place, token) in self.tokens.iter().enumerate() {
            let starts = token.number.is_some()
                || token.sign.is_some_and(|sign| fraction(sign).is_some())
                || starts_amount(token.word.as_bytes());
            if starts
                && place >= next
                && let Some((measure, rest)) = self.measure(place)
            {
                found.push(measure);
                next = rest;
            }
        }
        found
    }
}

/// Find every amount in some text that's in lower case.
pub fn measures(text: &str) -> Vec<Measure> {
    let mut found = Scanner::new(text).read();
    found.retain(|each| (LEAST..=MOST).contains(&each.amount));
    found
}

/// Whether two sizes say the same thing, give or take some rounding.
fn same_size(one: f64, other: f64) -> bool {
    (one - other).abs() <= 0.1 * one.max(other)
}

/// The only number in there, if they're all the same.
fn only(mut numbers: impl Iterator<Item = f64>) -> Option<f64> {
    let first = numbers.next()?;
    numbers.all(|number| number == first).then_some(first)
}

/// Return the amount in a package, or `None` if there's no size or it's unclear.
///
/// In "Yogurt 4 Pack, 16 oz" the 16 oz could be one tub or all four.
pub fn parse_size(text: &str) -> Option<Amount> {
    let text = lower(text);
    let found = measures(&text);
    let (weak, strong): (Vec<Measure>, Vec<Measure>) = found.iter().partition(|each| each.weak);
    let packs: Vec<f64> = strong
        .iter()
        .filter(|each| each.unit.is_none() && each.amount != 1.0)
        .map(|each| each.amount)
        .collect();
    let is_count = |each: &&Measure| each.unit == Some(Unit::Count);
    let counts: Vec<f64> = strong.iter().filter(is_count).map(|each| each.amount).collect();
    let whole: Vec<Measure> = strong.iter().filter(|each| each.whole).copied().collect();
    if let Some(eggs) = whole.iter().find(is_count) {
        return Some((eggs.amount, Unit::Count));
    }
    let sizes = [&whole, &strong, &found].into_iter().find_map(|measures| {
        let sizes: Vec<(Measure, Unit)> = measures
            .iter()
            .filter_map(|each| Some((*each, each.unit.filter(|unit| *unit != Unit::Count)?)))
            .collect();
        (!sizes.is_empty()).then_some(sizes)
    });
    let Some(sizes) = sizes else {
        let weak: Vec<f64> = weak.iter().map(|each| each.amount).collect();
        let many = [counts, packs, weak].into_iter().find(|many| !many.is_empty())?;
        return only(many.into_iter()).map(|many| (many, Unit::Count));
    };
    let (first, _) = sizes.first()?;
    // In "Laundry Detergent 100oz, 100 fl oz" the ounces are fluid ounces.
    let fluid =
        |(each, unit): &&(Measure, Unit)| *unit == Unit::FluidOunce && each.amount == first.amount;
    let &(size, unit) = sizes.iter().rev().find(fluid).or(sizes.first())?;
    // "Seltzer 1.5 L, 50.7 fl oz" only says it twice.
    let same =
        |(each, other): &(Measure, Unit)| *other != unit || same_size(each.amount, size.amount);
    if !sizes.iter().all(same) {
        return None;
    }
    let many: Vec<f64> =
        packs.iter().chain(&counts).copied().filter(|count| *count != 1.0).collect();
    if many.is_empty() {
        return (!text.contains("multipack")).then_some((size.amount, unit));
    }
    if size.whole || unit == Unit::SquareFoot {
        return Some((size.amount, unit));
    }
    let count = only(many.into_iter()).filter(|count| count.fract() == 0.0)?;
    let cans = !packs.is_empty() && unit == Unit::FluidOunce && size.amount <= BIGGEST_CAN;
    // "Soda 4PK, 12 fl oz" is four cans.
    cans.then_some((size.amount * count, unit))
}

/// Take sizes such as "12 fl oz" and "6-pack" out of a name that's in lower case.
pub fn without_sizes(text: &str) -> Cow<'_, str> {
    let found = measures(text);
    if found.is_empty() {
        return text.into();
    }
    let (mut kept, mut rest) = (String::new(), 0);
    for measure in found {
        kept += text.get(rest..measure.start).unwrap_or_default();
        kept.push(' ');
        rest = measure.end;
    }
    (kept + text.get(rest..).unwrap_or_default()).into()
}

/// How bad it is to have to buy one more package.
const MORE_PACKS: f64 = 0.5;
/// Sizes that differ more than this measure different things, such as rolls and sheets of paper.
const MOST_PACKS: u8 = 20;

/// How many packages of some size come closest to an amount.
pub fn packs_for(wanted: f64, size: f64) -> u8 {
    let packs = (wanted / size + 0.5) as u8;
    if (1..=MOST_PACKS).contains(&packs) { packs } else { 1 }
}

/// How far off an amount you'd be with packages of some size, and how many it takes.
fn trouble(wanted: f64, size: f64) -> f64 {
    let packs = f64::from(packs_for(wanted, size));
    let bought = packs * size;
    bought.max(wanted) / bought.min(wanted) - 1.0 + MORE_PACKS * (packs - 1.0)
}

/// The amount that takes the least trouble to buy, given the sizes that stores sell.
pub fn usual_amount(sizes: &[Amount]) -> Option<Amount> {
    let sold_by = |unit| sizes.iter().filter(move |size| size.1 == unit).map(|size| size.0);
    // The first of equally common ones.
    let unit = sizes.iter().rev().max_by_key(|size| sold_by(size.1).count())?.1;
    let mut amounts: Vec<f64> = sold_by(unit).collect();
    amounts.sort_by(f64::total_cmp);
    let all_trouble = |wanted: f64| amounts.iter().map(|size| trouble(wanted, *size)).sum::<f64>();
    // The smallest of equally good ones.
    let least = amounts.iter().min_by(|a, b| all_trouble(**a).total_cmp(&all_trouble(**b)))?;
    Some((*least, unit))
}
