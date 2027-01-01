//! Product search, and lining up the same thing across stores.
//!
//! Search ranks what a thing *is* above what merely mentions it.
//!
//! Searching "carrots" should list bags of carrots before carrot cake. Product names put the noun
//! that says what the product is at the end of a phrase ("Organic Rainbow Carrots", "Butter,
//! Unsalted"), so matches on that word score higher than matches elsewhere in the name.

use std::borrow::Cow;
use std::cell::{Cell, OnceCell};
use std::collections::BTreeMap;
use std::sync::{Arc, OnceLock};

use rustc_hash::FxHashMap;

use crate::letters::Letters;
use crate::models::{Aisle, Product, Store};
use crate::sizes::{Amount, Unit, packs_for, parse_size, usual_amount, without_sizes};
use crate::text::{in_word, is_digit, split_while};
use crate::words::{self, Kind, Kinds, Word, fold, is, rename, split, tokenize};

const HOUSE_BRAND_BONUS: f64 = 0.05;
const PHRASE_BONUS: f64 = 0.1;
const USUAL_BONUS: f64 = 0.15;
const DIFFERENT_PENALTY: f64 = 0.3;
const PREMIUM_PENALTY: f64 = 0.1;
const OUT_OF_STOCK_PENALTY: f64 = 0.3;
const SIZE_BONUS: f64 = 0.3;
const HOME_BONUS: f64 = 0.2;
/// For words that only start like one in the search, when that's a word too: grapefruit isn't
/// grape.
const LONGER: f64 = 0.8;
/// How much a good price counts among products that match about as well as the best one.
const PRICE_BONUS: f64 = 0.3;
const TINY_PENALTY: f64 = 0.2;
/// How many of the best matches at each store say what size is usual.
const TYPICAL: usize = 5;
/// Packages are tiny if it takes more than three for the usual amount, and doubly so beyond six.
const MANY: f64 = 3.0;
/// Nobody buys seven to get the usual amount.
const MOST_PACKS: u8 = 6;
/// How much dearer it may be to buy one package fewer.
const EACH_PACK: f64 = 0.05;
const ABOUT_AS_WELL: f64 = 0.3;
const MIN_COVERAGE: f64 = 0.6;
const MIN_TYPO_RATIO: f64 = 80.0;
/// What a fluid ounce of berries or cherry tomatoes weighs.
const DRY_OUNCE: f64 = 0.75;

/// "Ginger" is the root rather than the capsules, unless the search says otherwise.
fn fresh_bonus(aisle: Aisle) -> f64 {
    match aisle {
        Aisle::Produce => 0.2,
        Aisle::Meat | Aisle::Seafood => 0.1,
        _ => 0.0,
    }
}

/// Turn a size into ounces if possible, so that stores can be compared.
///
/// A lemon, a bag of lemons and lemons by the pound all have a weight. And a fluid ounce of most
/// other food weighs about an ounce.
fn weigh((amount, unit): Amount, food: Option<&str>, dry: bool) -> Amount {
    match unit {
        Unit::Count => food
            .and_then(words::weighs)
            .map_or((amount, unit), |ounces| (amount * ounces, Unit::Ounce)),
        Unit::FluidOunce => (amount * if dry { DRY_OUNCE } else { 1.0 }, Unit::Ounce),
        Unit::Ounce | Unit::SquareFoot => (amount, unit),
    }
}

/// Split "2 lb ground beef" or "6 bananas" into how much is wanted, and of what.
pub fn asked_size(query: &str) -> (Option<Amount>, String) {
    let query = query.trim().to_lowercase();
    let name = || fold(&without_sizes(&query)).into_owned();
    if let Some(size) = parse_size(&query) {
        let name = name();
        return (Some(weigh(size, tokenize(&name).last().map(String::as_str), false)), name);
    }
    let (count, rest) = split_while(&query, is_digit);
    let food = rest.trim_start_matches(' ');
    if (1..=6).contains(&count.len())
        && food.len() < rest.len()
        && food.starts_with(|c: char| c.is_ascii_lowercase())
        && let Ok(count @ 1..) = count.parse::<u32>()
        && let Some(each) = tokenize(&query).last().and_then(|food| words::weighs(food))
    {
        return (Some((f64::from(count) * each, Unit::Ounce)), fold(food).into_owned());
    }
    (None, name())
}

/// How much one unit of the price buys, in ounces wherever that's possible.
pub fn comparable(product: &Product) -> Option<Amount> {
    let size = product.amount()?;
    let produce = product.aisle == Some(Aisle::Produce);
    let is_counted = size.1 == Unit::Count && (produce || product.aisle.is_none());
    let food = if is_counted { tokenize(&product.name).pop() } else { None };
    Some(weigh(size, food.as_deref(), produce))
}

/// A word from a search.
struct Asked {
    text: String,
    kinds: Kinds,
    /// How much it counts.
    counts: f64,
    /// Whether it's on no label anywhere, so it may be misspelled.
    unknown: bool,
}

/// Two words next to each other in a search.
struct Pair {
    words: [String; 2],
    /// Run together, so that "blue berry" finds "Blueberry".
    joined: String,
    /// The other way around, if that means the same: "Butter, Unsalted" is unsalted butter, but
    /// milk chocolate isn't chocolate milk.
    turned: Option<String>,
}

/// What someone searched for.
struct Query {
    words: Vec<Asked>,
    /// What those count together.
    possible: f64,
    pairs: Vec<Pair>,
    size: Option<Amount>,
    /// The everyday kinds, if the search names only a food.
    usual: &'static [String],
    /// The noun that matters, as in "tuna in water" and "frozen peas".
    food: String,
    /// Words that make that a different food, besides those that make anything one.
    different: &'static [String],
    animal: bool,
    colors: Vec<String>,
}

impl Query {
    fn new(text: &str, stores: &[&SearchIndex]) -> Self {
        let (size, name) = asked_size(text);
        let mut words = tokenize(&name);
        if words.is_empty() {
            words = tokenize(text);
        }
        let main: Vec<String> = subject(&name)
            .iter()
            .map(|word| &*word.text)
            .filter(|word| words::counts(word) == 1.0 && words::aisles_of(word).is_empty())
            .map(|word| words::typed(word).to_owned())
            .collect();
        let describes = |word: &&String| is(word, Kind::Part) || is(word, Kind::Adjective);
        let after = main.iter().rev().take_while(describes).count();
        // If they all do, the first is the food.
        let last = main.len().saturating_sub(after + 1);
        let food = main.into_iter().nth(last).unwrap_or_default();
        let pairs = words.windows(2).filter_map(|pair| {
            let [a, b] = pair else { return None };
            let turned = (is(a, Kind::Plain) || is(b, Kind::Plain)).then(|| format!("{b}{a}"));
            Some(Pair { words: [a.clone(), b.clone()], joined: format!("{a}{b}"), turned })
        });
        Self {
            size,
            pairs: pairs.collect(),
            possible: words.iter().map(|word| words::counts(word)).sum(),
            usual: if last == 0 { words::usual(&food) } else { &[] },
            different: words::different(&food),
            animal: is(&food, Kind::Animal),
            colors: words.iter().filter(|word| is(word, Kind::Color)).cloned().collect(),
            food,
            words: words
                .into_iter()
                .map(|text| Asked {
                    kinds: Word::new(text.as_str().into()).kinds(),
                    counts: words::counts(&text),
                    unknown: !stores.iter().any(|index| index.knows(&text)),
                    text,
                })
                .collect(),
        }
    }

    fn asks_for(&self, word: &str) -> bool {
        self.words.iter().any(|asked| asked.text == word)
    }

    /// The words of some kind that it asks for.
    fn of_kind(&self, kind: Kind) -> impl Iterator<Item = &str> {
        self.words.iter().filter(move |word| word.kinds.has(kind)).map(|word| word.text.as_str())
    }

    /// Whether a product is a different food than the one asked for.
    fn rules_out(&self, entry: &Entry) -> bool {
        let is_different = |word: &Clue| {
            let imitation = self.animal && word.kinds.has(Kind::Imitation);
            (imitation || word.kinds.has(Kind::Different) || self.different.contains(&word.text))
                && !self.asks_for(&word.text)
        };
        // Gluten-free bread has to be that, and a red onion can't be a yellow one.
        entry.words.iter().any(is_different)
            || self.of_kind(Kind::Premium).any(|word| !entry.has(word))
            || other_color(&self.colors, &entry.colors)
    }

    /// How much better it is to find it in some aisles than in others.
    fn bonus(&self, aisle: Option<Aisle>) -> f64 {
        let Some(aisle) = aisle else { return 0.0 };
        match words::home(&self.food) {
            [] => fresh_bonus(aisle),
            home if home.contains(&aisle) => HOME_BONUS,
            _ => 0.0,
        }
    }
}

/// Whether these name different colors. If either names none, nobody knows.
fn other_color(one: &[String], other: &[String]) -> bool {
    !one.is_empty() && !other.is_empty() && !one.iter().any(|color| other.contains(color))
}

/// A word in a product's name, and how much it says about what the product is.
struct Clue {
    text: String,
    kinds: Kinds,
    /// A whole number, so that sums are exact.
    says: u32,
    /// Plain words and numbers only describe it.
    plain: bool,
    /// It's a flavor, rather than what the product is.
    flavor: bool,
}

impl Clue {
    fn new(word: Word, heads: &[Word], subjects: &[Word]) -> Self {
        let among = |words: &[Word]| words.iter().any(|other| other.text == word.text);
        let says = match words::is_number(&word.text) {
            true => 1,
            false if word.is(Kind::Plain) => 4,
            false => 10,
        };
        Self {
            kinds: word.kinds(),
            says: if among(subjects) { says } else { says.min(4) },
            plain: says < 10,
            flavor: word.is(Kind::Flavor) && !among(heads),
            text: word.text.into_owned(),
        }
    }
}

/// Split a folded name into what's outside of its parentheses and brackets, and what's inside.
fn without_parentheses(name: &str) -> (Cow<'_, str>, String) {
    let (mut outside, mut inside) = (String::new(), String::new());
    if !name.bytes().any(|byte| matches!(byte, b'(' | b'[')) {
        return (name.into(), inside);
    }
    let mut rest = name;
    // Everything up to the next one that's closed again.
    while let Some((before, open, after)) = rest.char_indices().find_map(|(at, c)| {
        let close = match c {
            '(' => ')',
            '[' => ']',
            _ => return None,
        };
        let (before, start) = rest.split_at_checked(at)?;
        let (open, after) = start.split_at_checked(1)?.1.split_once(close)?;
        Some((before, open, after))
    }) {
        outside += before;
        outside.push(' ');
        inside += open;
        inside.push(' ');
        rest = after;
    }
    if outside.is_empty() { (name.into(), inside) } else { ((outside + rest).into(), inside) }
}

/// A product's name, taken apart.
struct Label<'a> {
    /// The whole name, folded.
    all: &'a str,
    /// The same without sizes and what's in parentheses.
    name: Cow<'a, str>,
    /// What's in parentheses.
    inside: String,
}

impl<'a> Label<'a> {
    fn new(all: &'a str) -> Self {
        let (outside, inside) = without_parentheses(all);
        let name = match outside {
            Cow::Borrowed(name) => without_sizes(name),
            Cow::Owned(name) => without_sizes(&name).into_owned().into(),
        };
        Self { all, name, inside }
    }

    /// Its words, as the label says them.
    fn said(&self) -> Vec<Word<'_>> {
        let said = split(&self.name);
        if said.is_empty() { split(self.all) } else { said }
    }

    /// The same words, with each thing called by one name.
    fn words<'b>(&'b self, said: &'b [Word<'b>]) -> Cow<'b, [Word<'b>]> {
        let mut words = rename(said);
        if words.is_empty() {
            words = said.into();
        }
        if !self.inside.is_empty() {
            // As in "Soymilk (Black Sesame)".
            let inside = split(&self.inside);
            let flavors = rename(&inside).into_owned().into_iter();
            words.to_mut().extend(flavors.filter(|word| word.is(Kind::Flavor)));
        }
        words
    }
}

/// Split a name into phrases: "Butter, Unsalted - 2 Sticks" has three.
fn phrases(name: &str) -> impl Iterator<Item = &str> {
    name.split([',', ':', '/']).flat_map(|part| part.split(" - ")).flat_map(|it| it.split(" – "))
}

/// The next word in some text, between what's before and after it.
fn next_word(text: &str) -> Option<(&str, &str, &str)> {
    let (before, rest) = split_while(text, |c| !in_word(c));
    let (word, after) = split_while(rest, in_word);
    (!word.is_empty()).then_some((before, word, after))
}

/// Drop what only says more about the words before it, as in "tuna in olive oil". But "3-in-1" and
/// "bone in" say what it is.
fn without_details(phrase: &str) -> &str {
    let (mut last, mut rest) = ("", phrase);
    while let Some((gap, word, after)) = next_word(rest) {
        let follows = gap == " " && !matches!(last, "" | "bone");
        if follows && matches!(word, "with" | "in" | "for" | "from") {
            return phrase.strip_suffix(rest).unwrap_or(phrase);
        }
        (last, rest) = (word, after);
    }
    phrase
}

/// Split a phrase around what it has none of, such as "no salt" and "no sugar added".
fn around_none(phrase: &str) -> Option<(&str, &str)> {
    let mut rest = phrase;
    loop {
        let (_, word, after) = next_word(rest)?;
        if word == "no"
            && let Some((_, what, mut end)) = next_word(after)
        {
            if what == "added"
                && let Some((" ", _, beyond)) = next_word(end)
            {
                end = beyond;
            }
            if let Some((" ", "added", beyond)) = next_word(end) {
                end = beyond;
            }
            return Some((phrase.strip_suffix(after)?.strip_suffix(word)?, end));
        }
        rest = after;
    }
}

/// The words that say what a phrase is about: "ketchup", in "no sugar added ketchup with basil".
fn subject(phrase: &str) -> Vec<Word<'_>> {
    let (mut said, mut rest) = (Vec::new(), without_details(phrase));
    while let Some((before, after)) = around_none(rest) {
        said.extend(split(before));
        rest = after;
    }
    said.extend(split(rest));
    rename(&said).into_owned()
}

/// The nouns in a name that say what it is, most telling first, and all the words that are about
/// the thing itself. In "Tuna in Water" the water says little.
fn find_heads(name: &str) -> (Vec<Word<'_>>, Vec<Word<'_>>) {
    let (mut heads, mut subjects) = (Vec::new(), Vec::new());
    for phrase in phrases(name) {
        let said = subject(phrase);
        // In "Sunflower Seeds Roasted Salted" the noun is "seed".
        let is_noun = |word: &&Word| {
            let letters = word.text.bytes().all(|byte| byte.is_ascii_alphabetic());
            letters && word.text.len() > 1 && !word.is(Kind::Adjective)
        };
        let mut nouns: Vec<&Word> = said.iter().filter(is_noun).collect();
        if nouns.len() > 2
            && nouns.last().is_some_and(|last| matches!(&*last.text, "flavor" | "scent"))
        {
            // "Liquid Dish Soap Citrus Scent" is soap.
            nouns.truncate(nouns.len() - 2);
        }
        let parts = nouns.iter().rev().take_while(|word| word.is(Kind::Part)).count();
        let first = nouns.len().saturating_sub(parts + 1);
        heads.extend(nouns.into_iter().skip(first).cloned());
        subjects.extend(said);
    }
    if heads.iter().any(|word| !word.is(Kind::Flavor) && !word.is(Kind::Part)) {
        // In "Oat Milk, Chocolate" the chocolate is only a flavor.
        heads.retain(|word| !word.is(Kind::Flavor));
    }
    if heads.is_empty() {
        heads.clone_from(&subjects);
    }
    (heads, subjects)
}

/// Write words as text again.
fn join<'a>(words: impl Iterator<Item = &'a Word<'a>>) -> String {
    words.map(|word| &*word.text).collect::<Vec<_>>().join(" ")
}

/// What's needed to compare a product with a search, or with another product.
struct Entry {
    /// The words of its name, in order.
    name: String,
    /// The same words, each once and in alphabetical order.
    words: Vec<Clue>,
    text: String,
    /// The same without words like "organic" that don't make it another product.
    same: String,
    /// What the label calls those, where that's different.
    also: Vec<String>,
    brand: Vec<String>,
    /// The nouns that say what it is, most telling first.
    heads: Vec<String>,
    /// Words that make it a different food, such as root in root beer, or a different flavor or
    /// color.
    kind: Vec<String>,
    flavor: Vec<String>,
    colors: Vec<String>,
    size: Option<Amount>,
    aisle: Option<Aisle>,
    house: bool,
}

impl Entry {
    fn new(product: &Product) -> Self {
        let folded = fold(&product.name);
        let label = Label::new(&folded);
        let said = label.said();
        let mut words = label.words(&said).into_owned();
        let mut brand = tokenize(&product.brand);
        brand.sort_unstable();
        brand.dedup();
        for word in &brand {
            if is(word, Kind::Premium) && !words.iter().any(|known| known.text == *word) {
                words.push(Word::new(word.clone().into())); // As in "Organic Valley".
            }
        }
        let mut aisle = product.aisle;
        if words.len() > 1 && words.iter().any(|word| word.text == "frozen") {
            // Some labels say so, and others leave it to the aisle.
            words.retain(|word| word.text != "frozen");
            aisle = Some(Aisle::Frozen);
        }
        let name = join(words.iter());
        words.sort_unstable_by(|one, other| one.text.cmp(&other.text));
        words.dedup_by(|one, other| one.text == other.text);
        let text = join(words.iter());
        let same = join(words.iter().filter(|word| !word.is(Kind::Either)));
        let own = |word: &Word| word.text.to_string();
        let also = said.iter().filter(|word| !words.iter().any(|known| known.text == word.text));
        let also = also.map(own).collect();

        let (heads, subjects) = find_heads(&label.name);
        let words: Vec<Clue> =
            words.into_iter().map(|word| Clue::new(word, &heads, &subjects)).collect();
        let animal = words.iter().any(|word| word.kinds.has(Kind::Animal));
        let different: Vec<&String> =
            words.iter().flat_map(|food| words::different(&food.text)).collect();
        let is_kind = |word: &&Clue| {
            word.kinds.has(Kind::Different)
                || animal && word.kinds.has(Kind::Imitation)
                || different.contains(&&word.text)
        };
        let texts = |word: &Clue| word.text.clone();
        Self {
            kind: words.iter().filter(is_kind).map(texts).collect(),
            flavor: words.iter().filter(|word| word.flavor).map(texts).collect(),
            colors: words.iter().filter(|word| word.kinds.has(Kind::Color)).map(texts).collect(),
            heads: heads.iter().map(own).collect(),
            size: comparable(product),
            house: product.house(),
            name,
            words,
            text,
            same,
            also,
            brand,
            aisle,
        }
    }

    fn has(&self, word: &str) -> bool {
        self.words.iter().any(|known| known.text == word)
    }

    /// Whether two words next to each other make this one, as "blue berry" makes "blueberry".
    fn joins(&self, word: &str) -> bool {
        let mut pairs = self.name.split(' ').zip(self.name.split(' ').skip(1));
        pairs.any(|(one, other)| word.strip_prefix(one) == Some(other))
    }

    /// Score this product. `similar` holds the words that match each word of the query.
    fn score(&self, query: &Query, similar: &[FxHashMap<&str, f64>]) -> f64 {
        let (mut earned, mut position) = (0.0, 0.0_f64);
        let mut matched = Vec::new();
        for (word, similar) in query.words.iter().zip(similar) {
            let mut pairs = query.pairs.iter().filter(|pair| pair.words.contains(&word.text));
            if pairs.any(|pair| self.has(&pair.joined)) || self.joins(&word.text) {
                earned += word.counts;
                continue;
            }
            let score_of = |word: &str| similar.get(word).copied().unwrap_or_default();
            // Of equally good words, the last alphabetically is used.
            let (mut score, mut best) = (0.0, "");
            for word in &self.words {
                let found = score_of(&word.text);
                if found > 0.0 && found >= score {
                    (score, best) = (found, &word.text);
                }
            }
            let in_aisle = |aisle: Aisle| words::aisles_of(&word.text).contains(&aisle);
            if score < 1.0 && self.aisle.is_some_and(in_aisle) {
                // Frozen peas don't always say that they're frozen.
                earned += word.counts;
                continue;
            }
            if score == 0.0 {
                let others = self.brand.iter().chain(&self.also).map(|word| score_of(word));
                earned += word.counts * others.fold(0.0, f64::max);
                continue;
            }
            earned += word.counts * score;
            matched.push(best);
            if word.counts == 1.0 {
                if self.heads.first().is_some_and(|head| head == best) {
                    position = position.max(0.3 * score);
                } else if self.heads.iter().any(|head| head == best) {
                    position = position.max(0.2 * score);
                }
            }
        }

        let coverage = earned / query.possible;
        if coverage < MIN_COVERAGE {
            return 0.0;
        }
        let (mut plain, mut flavors, mut other) = (0.0, 0.0, 0.0);
        for word in self.words.iter().filter(|word| !matched.contains(&word.text.as_str())) {
            let usual = query.usual.contains(&word.text);
            let (is_plain, is_flavor) = (word.plain || usual, word.flavor && !usual);
            plain += f64::from(u8::from(is_plain));
            flavors += f64::from(u8::from(is_flavor));
            other += f64::from(u8::from(!is_plain && !is_flavor));
        }
        let clutter = 0.005 * plain + 0.03 * other + 0.1 * flavors;
        let phrase = query.pairs.iter().any(|pair| {
            self.joins(&pair.joined) || pair.turned.as_ref().is_some_and(|word| self.joins(word))
        });
        let phrase = if phrase { PHRASE_BONUS } else { 0.0 };
        let is_premium = |word: &Clue| word.kinds.has(Kind::Premium) && !query.asks_for(&word.text);
        let premium = self.words.iter().any(is_premium);
        let usual = match query.usual {
            [] => other == 0.0 && !premium,
            usual => self.words.iter().any(|word| usual.contains(&word.text)),
        };
        let mut everyday = 0.0;
        if query.rules_out(self) {
            everyday = -DIFFERENT_PENALTY;
        } else if position > 0.0 && usual && flavors == 0.0 {
            everyday = USUAL_BONUS;
        }
        if position > 0.0 {
            everyday += query.bonus(self.aisle);
        }
        if premium {
            everyday -= PREMIUM_PENALTY;
        }
        let house = if self.house { HOUSE_BRAND_BONUS } else { 0.0 };
        coverage + position + phrase + everyday + house - clutter.min(0.2)
    }

    /// Say how likely two products are to be the same thing, from about 0 to 1.1, or `None` if
    /// that's less than `least`. `letters` is this product's text.
    fn likeness(&self, letters: &mut Letters, other: &Self, least: f64) -> Option<f64> {
        let says = |entry: &Self| entry.words.iter().map(|word| word.says).sum::<u32>();
        let shared = self.words.iter().filter_map(|word| {
            let same = other.words.iter().find(|same| same.text == word.text)?;
            Some(word.says + same.says)
        });
        let shared: u32 = shared.sum();
        let brand = if self.house && other.house {
            0.05
        } else if !self.brand.is_empty() && self.brand == other.brand {
            0.1
        } else {
            0.0
        };
        let aisles = match (self.aisle, other.aisle) {
            (Some(one), Some(other)) if words::near(one, other) => -0.05,
            (Some(one), Some(other)) if one != other => -0.6,
            _ => 0.0,
        };
        let organic = self.has("organic") == other.has("organic");
        let kind = self.kind == other.kind && !other_color(&self.colors, &other.colors);
        let head = self.heads.iter().any(|head| other.heads.contains(head));
        let parts = [
            0.55 * (f64::from(shared) / f64::from(says(self) + says(other))),
            0.2 * size_likeness(self.size, other.size),
            brand,
            if organic { 0.0 } else { -0.15 },
            if kind { 0.0 } else { -0.3 },
            if self.flavor == other.flavor { 0.0 } else { -0.1 },
            if head { 0.0 } else { -0.2 },
            aisles,
        ];
        let add_up = |letters: f64| parts.iter().fold(letters, |sum, part| sum + part);
        // Comparing them letter by letter takes the longest, so only do it if it could matter.
        let likeness =
            (add_up(0.25) >= least).then(|| add_up(0.25 * letters.ratio(&other.text) / 100.0));
        likeness.filter(|likeness| *likeness >= least)
    }

    /// Whether this fits what's preferred: nothing, organic, the store's own, or a brand.
    fn allowed(&self, prefer: &str, brand: &[String]) -> bool {
        match prefer {
            "" => true,
            STORE_BRAND => self.house,
            ORGANIC => self.has("organic"),
            _ => {
                !brand.is_empty()
                    && brand.iter().all(|word| self.brand.contains(word) || self.has(word))
            }
        }
    }
}

pub const STORE_BRAND: &str = "store brand";
pub const ORGANIC: &str = "organic";

/// Compare package sizes: 1 for the same size, 0.5 for half or double, and so on.
fn size_likeness(one: Option<Amount>, other: Option<Amount>) -> f64 {
    match (one, other) {
        (Some((a, unit)), Some((b, other_unit))) if unit == other_unit => a.min(b) / a.max(b),
        _ => 0.5, // Can't tell, so neither reward nor rule it out.
    }
}

/// Compare a word from a search with one on the shelves. `letters` allows for typos.
fn word_score(query: &str, word: &str, letters: Option<&mut Letters>) -> f64 {
    if query == word {
        return 1.0;
    }
    let (short, long) = (query.len(), word.len());
    if short >= 2 && word.starts_with(query) {
        return 0.6 + 0.35 * short as f64 / long as f64;
    }
    // Words whose lengths differ this much can't reach the minimum, so don't compare them.
    let best_case = 200.0 * short.min(long) as f64 / (short + long) as f64;
    if let Some(letters) = letters
        && short >= 4
        && long >= 4
        && best_case >= MIN_TYPO_RATIO - 1.0
    {
        let ratio = letters.ratio(word);
        if ratio >= MIN_TYPO_RATIO {
            return 0.8 * ratio / 100.0;
        }
    }
    0.0
}

/// A product that matches a search, and how well.
struct Found<'a> {
    score: f64,
    product: &'a Product,
    entry: &'a Entry,
    /// The same thing at each other store: its place in that store's results, and how well it fits.
    same: OnceCell<Vec<Vec<(usize, f64)>>>,
    /// Whether it's in a row already.
    taken: Cell<bool>,
}

pub struct SearchIndex {
    pub products: Vec<Product>,
    /// Worked out when a search first comes across the product, because most never come up.
    entries: Vec<OnceLock<Box<Entry>>>,
    /// Every word in a name or brand, with the products that have it.
    words: FxHashMap<Arc<str>, Vec<usize>>,
    /// The same words by the letters they start with, because people search before they finish
    /// typing a word.
    starts: FxHashMap<Option<[u8; 2]>, Vec<Arc<str>>>,
}

fn start(word: &str) -> Option<[u8; 2]> {
    word.as_bytes().first_chunk().copied()
}

impl SearchIndex {
    pub fn new(products: Vec<Product>) -> Self {
        let mut words: FxHashMap<Arc<str>, Vec<usize>> = FxHashMap::default();
        let mut add = |word: &str, number: usize| match words.get_mut(word) {
            Some(numbers) if numbers.last() == Some(&number) => {}
            Some(numbers) => numbers.push(number),
            None => {
                words.insert(word.into(), vec![number]);
            }
        };
        // Many products share a brand.
        let mut brands: FxHashMap<&str, Vec<String>> = FxHashMap::default();
        for (number, product) in products.iter().enumerate() {
            let name = fold(&product.name);
            let label = Label::new(&name);
            let said = label.said();
            if said.is_empty() {
                continue;
            }
            said.iter().for_each(|word| add(&word.text, number));
            if let Cow::Owned(words) = label.words(&said) {
                words.iter().for_each(|word| add(&word.text, number));
            }
            let brand = brands.entry(&product.brand).or_insert_with(|| tokenize(&product.brand));
            brand.iter().for_each(|word| add(word, number));
        }
        let mut starts: FxHashMap<_, Vec<Arc<str>>> = FxHashMap::default();
        words.keys().for_each(|word| starts.entry(start(word)).or_default().push(Arc::clone(word)));
        let entries = products.iter().map(|_| OnceLock::new()).collect();
        Self { products, entries, words, starts }
    }

    /// Return the best matches for `query`, best first.
    ///
    /// `like` is a product already chosen at another store. Products that resemble it move up, so
    /// its counterpart is usually the first result.
    pub fn search(
        &self,
        query: &str,
        like: Option<&Product>,
        limit: usize,
        prefer: &str,
    ) -> Vec<Product> {
        let ranked = self.rank(&Query::new(query, &[self]), prefer, like);
        ranked.into_iter().take(limit).map(|found| found.product.clone()).collect()
    }

    /// The products that have this word.
    fn having(&self, word: &str) -> &[usize] {
        self.words.get(word).map_or(&[], |numbers| numbers)
    }

    /// Whether a word from a search is on any label here, or what it means is.
    fn knows(&self, word: &str) -> bool {
        [word, words::typed(word)].iter().any(|word| !self.having(word).is_empty())
    }

    /// Products that could have two words that make this one, as "blue berry" makes "blueberry".
    fn joining(&self, word: &str) -> impl Iterator<Item = &usize> {
        (1..word.len()).filter_map(|at| word.split_at_checked(at)).flat_map(|(one, other)| {
            let other = self.having(other);
            self.having(one).iter().filter(|number| other.binary_search(number).is_ok())
        })
    }

    /// The words on the shelves that a word from a search could mean, and how well each matches.
    fn similar(&self, word: &Asked) -> FxHashMap<&str, f64> {
        let mut similar = FxHashMap::default();
        let mut meanings = vec![word.text.as_str(), words::typed(&word.text)];
        meanings.dedup();
        for word_meant in &meanings {
            // A word that's on the shelves is spelled right: flour isn't a slip for four, nor are
            // chickpeas one for chicken if another store has them.
            let mut letters =
                (word.unknown && word_meant.len() >= 4).then(|| Letters::new(word_meant));
            // Words that don't start the same can only match by allowing for typos.
            let any = letters.is_some();
            let could_match = self.starts.iter().filter(|(at, _)| any || **at == start(word_meant));
            for known in could_match.flat_map(|(_, words)| words) {
                let score = word_score(word_meant, known, letters.as_mut());
                if score > 0.0 {
                    let best = similar.entry(known.as_ref()).or_insert(score);
                    *best = best.max(score);
                }
            }
        }
        if self.knows(&word.text) {
            for (known, score) in &mut similar {
                if !meanings.contains(known) {
                    *score *= LONGER;
                }
            }
        }
        similar
    }

    /// The most that each product could match of a search, going only by which words it has.
    fn reach(&self, query: &Query, similar: &[FxHashMap<&str, f64>]) -> Vec<f64> {
        let mut reach = vec![0.0; self.products.len()];
        let mut by_aisle = Vec::new();
        for (word, similar) in query.words.iter().zip(similar) {
            let mut best = vec![0.0_f64; self.products.len()];
            let mut mark = |numbers: &[usize], score: f64| {
                for &number in numbers {
                    if let Some(best) = best.get_mut(number) {
                        *best = best.max(score);
                    }
                }
            };
            for (known, score) in similar {
                mark(self.having(known), *score);
            }
            for pair in query.pairs.iter().filter(|pair| pair.words.contains(&word.text)) {
                mark(self.having(&pair.joined), 1.0);
            }
            self.joining(&word.text).for_each(|&number| mark(&[number], 1.0));
            reach.iter_mut().zip(&best).for_each(|(reach, best)| *reach += word.counts * best);
            if !words::aisles_of(&word.text).is_empty() {
                by_aisle.push((word, best));
            }
        }
        // The aisle can stand in for a word such as "frozen", but not for all of them.
        for (word, best) in by_aisle {
            for ((reach, best), product) in reach.iter_mut().zip(best).zip(&self.products) {
                let aisles = words::aisles_of(&word.text);
                if *reach > 0.0 && product.aisle.is_some_and(|aisle| aisles.contains(&aisle)) {
                    *reach += word.counts * (1.0 - best);
                }
            }
        }
        reach
    }

    fn rank(&self, query: &Query, prefer: &str, like: Option<&Product>) -> Vec<Found<'_>> {
        const ROUNDING: f64 = 1e-9;
        let similar: Vec<_> = query.words.iter().map(|word| self.similar(word)).collect();
        let reach = self.reach(query, &similar);
        let brand = tokenize(prefer);
        let mut like = like.map(Entry::new).map(|entry| (Letters::new(&entry.text), entry));
        let mut ranked: Vec<Found> = Vec::new();
        for ((product, entry), reach) in self.products.iter().zip(&self.entries).zip(reach) {
            // This skips most of the store.
            if reach / query.possible < MIN_COVERAGE - ROUNDING || reach == 0.0 {
                continue;
            }
            let entry = entry.get_or_init(|| Box::new(Entry::new(product)));
            if entry.words.is_empty() || !entry.allowed(prefer, &brand) {
                continue;
            }
            let mut score = entry.score(query, &similar);
            if score == 0.0 {
                continue;
            }
            if !product.in_stock {
                score -= OUT_OF_STOCK_PENALTY;
            }
            if query.size.is_some() {
                score += SIZE_BONUS * size_likeness(query.size, entry.size);
            }
            if let Some((letters, like)) = &mut like {
                score += 1.2 * like.likeness(letters, entry, f64::MIN).unwrap_or_default();
            }
            let (same, taken) = (OnceCell::new(), Cell::new(false));
            ranked.push(Found { score, product, entry, same, taken });
        }
        ranked.sort_by(|one, other| {
            let (a, b) = (one.product, other.product);
            other
                .score
                .total_cmp(&one.score)
                .then_with(|| b.in_stock.cmp(&a.in_stock))
                .then_with(|| a.name.cmp(&b.name))
                .then_with(|| a.cents.cmp(&b.cents))
                .then_with(|| a.sku.cmp(&b.sku))
        });
        ranked
    }
}

/// The best score among some products that are sorted by it.
fn top(ranked: &[Found]) -> f64 {
    ranked.first().map_or(0.0, |found| found.score)
}

fn sort_by_score(ranked: &mut [Found]) {
    ranked.sort_by(|one, other| other.score.total_cmp(&one.score));
}

/// The one in the middle of some numbers, or the larger of two.
fn middle(mut numbers: Vec<f64>) -> f64 {
    numbers.sort_by(f64::total_cmp);
    numbers.get(numbers.len() / 2).copied().unwrap_or_default()
}

/// Group numbers, and find the middle one of each group.
fn middles<K: std::hash::Hash + Eq>(numbers: impl Iterator<Item = (K, f64)>) -> FxHashMap<K, f64> {
    let mut groups: FxHashMap<K, Vec<f64>> = FxHashMap::default();
    numbers.for_each(|(group, number)| groups.entry(group).or_default().push(number));
    groups.into_iter().map(|(group, numbers)| (group, middle(numbers))).collect()
}

/// Move products up if they cost less than others like them, and down if they cost more.
fn favor_low_prices(ranked: &mut [Found]) {
    // The square root is between the whole price and the price of an ounce. By the ounce the
    // biggest packages would always win.
    let price = |found: &Found| {
        found.entry.size.map(|(amount, unit)| (unit, found.product.cents as f64 / amount.sqrt()))
    };
    let enough = top(ranked) - ABOUT_AS_WELL;
    let usual = middles(ranked.iter().filter(|found| found.score >= enough).filter_map(price));
    for found in ranked.iter_mut() {
        if let Some((unit, price)) = price(found)
            && let Some(usual) = usual.get(&unit).filter(|usual| **usual != 0.0)
        {
            found.score += PRICE_BONUS * (usual - price) / (usual + price);
        }
    }
    sort_by_score(ranked);
}

/// Whether it's sold by the piece. Lemons are fine one by one.
fn is_one(product: &Product) -> bool {
    product.amount() == Some((1.0, Unit::Count))
}

/// Move products down if it takes a whole lot of them to get the usual amount.
fn avoid_tiny_sizes(stores: &mut [Vec<Found>]) {
    let enough = stores.iter().map(|ranked| top(ranked)).fold(0.0, f64::max) - ABOUT_AS_WELL;
    // By unit and aisle, because a box of tea bags isn't tiny beside a bottle of iced tea.
    let kind = |entry: &Entry| entry.size.map(|(amount, unit)| ((unit, entry.aisle), amount));
    let best = stores.iter().flat_map(|ranked| ranked.iter().take(TYPICAL));
    let usual =
        middles(best.filter(|found| found.score >= enough).filter_map(|found| kind(found.entry)));
    for ranked in stores {
        for found in ranked.iter_mut() {
            if let Some((kind, amount)) = kind(found.entry)
                && !is_one(found.product)
            {
                let packs = usual.get(&kind).copied().unwrap_or_default() / amount;
                let tiny = u8::from(packs > MANY) + u8::from(packs > 2.0 * MANY);
                found.score -= TINY_PENALTY * f64::from(tiny);
            }
        }
        sort_by_score(ranked);
    }
}

/// Whether it takes too many packages to get what the other stores sell.
fn is_tiny(found: &Found, (usual, unit): Amount) -> bool {
    let size = found.entry.size.filter(|size| size.1 == unit);
    size.is_some_and(|(size, _)| packs_for(usual, size) > MOST_PACKS) && !is_one(found.product)
}

/// The same product in the size that costs least for an amount.
///
/// Nobody minds getting the organic one if it costs less.
fn best_buy<'a, 'b>(
    ranked: &'b [Found<'a>],
    chosen: &'b Found<'a>,
    (wanted, unit): Amount,
    query: &Query,
) -> &'b Found<'a> {
    let cost = |found: &Found| {
        let (amount, _) = found.entry.size.filter(|size| size.1 == unit)?;
        let packs = f64::from(packs_for(wanted, amount));
        // Too little of something isn't a bargain, and carrying many packages is a bother.
        let short = (wanted / (packs * amount)).max(1.0);
        let cost = found.product.cents as f64 * packs * short * (1.0 + EACH_PACK * (packs - 1.0));
        Some((cost, -amount)) // More for the same price is better.
    };
    let Some(mut least) = cost(chosen) else { return chosen };
    let mut best = chosen;
    let asked: Vec<&str> =
        query.of_kind(Kind::Either).filter(|word| chosen.entry.has(word)).collect();
    for found in ranked.iter().filter(|found| !found.taken.get()) {
        let (one, other) = (found.entry, chosen.entry);
        if (&one.same, one.aisle) == (&other.same, other.aisle)
            && asked.iter().all(|word| one.has(word))
            && found.product.in_stock >= chosen.product.in_stock
            && let Some(cost) = cost(found)
            && cost < least
        {
            (best, least) = (found, cost);
        }
    }
    best
}

/// The same thing at each store that sells it.
pub type Row = BTreeMap<Store, Product>;

/// Products considered at each store when lining them up.
const DEPTH: usize = 40;
const ANCHORS: usize = 10;
/// The likeness at which two products count as the same thing, and as the same kind of thing.
const SAME_THING: f64 = 0.58;
const SAME_KIND: f64 = 0.36;
/// What a product scores when it is the thing searched for, not just related to it.
const SURE: f64 = 1.12;

/// Find products at least this much like one in a store's results: their places, and how well they
/// fit.
fn alike(letters: &mut Letters, anchor: &Entry, ranked: &[Found], least: f64) -> Vec<(usize, f64)> {
    let fits = |(place, found): (usize, &Found)| {
        Some((place, found.score + anchor.likeness(letters, found.entry, least)?))
    };
    ranked.iter().enumerate().filter_map(fits).collect()
}

/// The one that fits best and isn't taken yet.
fn best_fit(fits: &[(usize, f64)], ranked: &[Found]) -> Option<(usize, f64)> {
    let free = |place: usize| ranked.get(place).is_some_and(|found| !found.taken.get());
    let free = fits.iter().filter(|(place, _)| free(*place));
    free.copied().reduce(|best, next| if next.1 > best.1 { next } else { best })
}

/// Search every store, putting the same thing at each store in the same row.
///
/// The likeliest rows come first: good matches for the search that many stores sell. With `sure`,
/// leave out products that only mention what was searched for.
pub fn line_up(
    indexes: &BTreeMap<Store, &SearchIndex>,
    query: &str,
    prefer: &str,
    rows: usize,
    sure: bool,
) -> Vec<Row> {
    let everywhere: Vec<&SearchIndex> = indexes.values().copied().collect();
    let query = Query::new(query, &everywhere);
    let mut stores: Vec<Vec<Found>> =
        everywhere.iter().map(|index| index.rank(&query, prefer, None)).collect();
    stores.iter_mut().for_each(|ranked| ranked.truncate(DEPTH));
    if sure {
        let best = stores.iter().map(|ranked| top(ranked)).fold(0.0, f64::max);
        for ranked in &mut stores {
            ranked.retain(|found| found.score >= SURE.min(best - 0.2));
        }
    }
    if query.size.is_none() {
        avoid_tiny_sizes(&mut stores);
    }
    stores.iter_mut().for_each(|ranked| favor_low_prices(ranked));
    let usual = |row: &[Option<&Found>]| {
        let sizes = row.iter().flatten().filter_map(|found| found.entry.size);
        usual_amount(&sizes.collect::<Vec<_>>())
    };

    let best_row = || {
        // The first of equally good rows, in store order.
        let (mut most, mut chosen) = (f64::MIN, None);
        for (at, ranked) in stores.iter().enumerate() {
            let left = ranked.iter().enumerate().filter(|(_, found)| !found.taken.get());
            for (place, anchor) in left.take(ANCHORS) {
                let same = anchor.same.get_or_init(|| {
                    let mut letters = Letters::new(&anchor.entry.text);
                    let others = stores.iter().enumerate();
                    let others = others.map(|(store, ranked)| match store == at {
                        true => vec![],
                        false => alike(&mut letters, anchor.entry, ranked, SAME_THING),
                    });
                    others.collect()
                });
                // Build the best row around one product: its place in each store's results.
                let mut total = 2.0 * anchor.score;
                let mut row = Vec::new();
                for (store, (same, ranked)) in same.iter().zip(&stores).enumerate() {
                    let found = best_fit(same, ranked);
                    total += 0.2 * found.map_or(0.0, |(_, fit)| fit);
                    row.push(if store == at { Some(place) } else { found.map(|(place, _)| place) });
                }
                if total > most {
                    (most, chosen) = (total, Some((anchor, row)));
                }
            }
        }
        let (anchor, row) = chosen?;
        let mut row: Vec<Option<&Found>> =
            row.iter().zip(&stores).map(|(place, ranked)| ranked.get((*place)?)).collect();
        if sure {
            let mut letters = Letters::new(&anchor.entry.text);
            for (found, ranked) in row.iter_mut().zip(&stores).filter(|(found, _)| found.is_none())
            {
                // Something similar is better than nothing.
                let fits = alike(&mut letters, anchor.entry, ranked, SAME_KIND);
                *found = best_fit(&fits, ranked).and_then(|(place, _)| ranked.get(place));
            }
            if let Some(amount) = query.size.or_else(|| usual(&row)) {
                for (found, ranked) in row.iter_mut().zip(&stores) {
                    *found = found.map(|found| best_buy(ranked, found, amount, &query));
                }
            }
        }
        let usual = if sure && query.size.is_none() { usual(&row) } else { None };
        let row = indexes.keys().zip(row).filter_map(|(store, found)| {
            let found = found?;
            found.taken.set(true);
            let is_tiny = usual.is_some_and(|usual| is_tiny(found, usual));
            (!is_tiny).then(|| (*store, found.product.clone()))
        });
        Some(row.collect())
    };
    std::iter::from_fn(best_row).take(rows).collect()
}
