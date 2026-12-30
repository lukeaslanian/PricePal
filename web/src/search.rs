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
use std::sync::OnceLock;

use rustc_hash::FxHashMap;

use crate::models::{
    Product, Store, Unit, in_word, one_weighs, parse_size, skip, split_number, split_unit,
};

/// Words that say nothing about a food.
fn is_filler(word: &str) -> bool {
    matches!(word, "a" | "and" | "for" | "in" | "of" | "the" | "with")
}

/// Words that describe the ordinary version of a food. Other words usually mean a different
/// product, so "butter" ranks "Salted Butter" above "Fig Butter".
#[rustfmt::skip]
fn is_plain(word: &str) -> bool {
    matches!(
        word,
        "aa" | "baby" | "boneless" | "brown" | "cage" | "creamy" | "crunchy" | "cultured" | "cut"
        | "enriched" | "extra" | "fat" | "fine" | "free" | "fresh" | "grade" | "ground" | "large"
        | "lowfat" | "medium" | "natural" | "nonfat" | "organic" | "pasture" | "peeled" | "raised"
        | "raw" | "reduced" | "salted" | "shredded" | "skinless" | "sliced" | "small"
        | "unbleached" | "unsalted" | "virgin" | "white" | "whole"
    )
}

/// Parts and shapes. In "Chicken Breast" the food is the word before.
#[rustfmt::skip]
fn is_part(word: &str) -> bool {
    matches!(
        word,
        "bag" | "breast" | "bunch" | "chop" | "clove" | "crown" | "drumstick" | "fillet" | "floret"
        | "half" | "heart" | "leaf" | "leave" | "loin" | "quarter" | "slice" | "spear" | "steak"
        | "stick" | "tender" | "tenderloin" | "thigh" | "wing"
    )
}

/// Words for a dearer version, which shouldn't stand in for the ordinary one unless asked for.
const PREMIUM: [&str; 6] = ["a2", "grass", "heirloom", "organic", "pasture", "truffle"];

/// The everyday kinds of a food, for searches that name only the food. "Flour" means all-purpose
/// flour unless it says otherwise, so those come before almond or tapioca flour.
#[rustfmt::skip]
fn usual(food: &str) -> &'static [&'static str] {
    match food {
        "bean" => &["black", "kidney", "pinto"],
        "bread" => &["sandwich", "wheat", "white"],
        "butter" => &["salted", "unsalted"],
        "cheddar" => &["mild", "sharp"],
        "cheese" => &["cheddar", "mozzarella"],
        "chicken" => &["breast", "thigh"],
        "chip" => &["potato", "tortilla"],
        "coffee" => &["bean", "ground"],
        "cream" => &["heavy", "sour", "whipping"],
        "egg" => &["grade", "large"],
        "flour" => &["all", "purpose"],
        "juice" => &["apple", "orange"],
        "lettuce" => &["iceberg", "romaine"],
        "milk" => &["2", "reduced", "whole"],
        "mushroom" => &["button", "cremini", "white"],
        "mustard" => &["dijon", "yellow"],
        "oat" => &["fashioned", "old", "rolled"],
        "oil" => &["canola", "olive", "vegetable"],
        "onion" => &["red", "yellow"],
        "pasta" => &["penne", "spaghetti"],
        "pepper" => &["bell", "black"],
        "potato" => &["gold", "russet"],
        "rice" => &["basmati", "jasmine", "white"],
        "salmon" => &["atlantic", "coho", "fillet", "sockeye"],
        "salt" => &["kosher", "sea", "table"],
        "sugar" => &["cane", "granulated"],
        "syrup" => &["maple"],
        "tea" => &["black", "green"],
        "vinegar" => &["cider", "distilled", "white"],
        "yogurt" => &["greek", "plain"],
        _ => &[],
    }
}

/// Words that make it a different food altogether.
#[rustfmt::skip]
fn different(food: &str) -> &'static [&'static str] {
    match food {
        "apple" => &["cider", "sauce"],
        "banana" => &["bread", "chip", "tokyo"],
        "butter" => &[
            "almond", "apple", "body", "cashew", "coconut", "cookie", "fig", "granola", "maple",
            "nut", "peanut", "pumpkin", "sunflower",
        ],
        "cola" => &["baking"],
        "cream" => &["cheese", "cookie", "ice", "shaving"],
        "egg" => &["boiled", "cooked", "noodle", "roll", "tart"],
        "flour" => &[
            "acorn", "almond", "buckwheat", "cassava", "chickpea", "coconut", "malt", "oat", "rice",
            "soybean", "tapioca", "tortilla",
        ],
        "milk" => &[
            "almond", "cashew", "chocolate", "coconut", "condensed", "evaporated", "oat", "rice",
            "soy", "tea",
        ],
        "oil" => &["essential", "tuna"],
        "onion" => &["pickled", "powder", "ring"],
        "pasta" => &["sauce"],
        "potato" => &["chip", "sweet"],
        "rice" => &["cake", "cauliflower", "cracker", "noodle", "vinegar"],
        "salmon" => &["burger", "candied", "smoked"],
        "soda" => &["baking"],
        "tomato" => &["paste", "sauce", "soup"],
        "yogurt" => &["covered", "drink", "pretzel"],
        _ => &[],
    }
}

/// What a word means, when people type something else than what the label says.
fn meaning(word: &str) -> &str {
    match word {
        "aubergine" => "eggplant",
        "catsup" => "ketchup",
        "coke" => "cola",
        "flower" => "flour",
        "garbanzo" => "chickpea",
        "soda" => "cola",
        "yoghurt" => "yogurt",
        _ => word,
    }
}

const HOUSE_BRAND_BONUS: f64 = 0.05;
const PHRASE_BONUS: f64 = 0.1;
const USUAL_BONUS: f64 = 0.15;
const DIFFERENT_PENALTY: f64 = 0.15;
const PREMIUM_PENALTY: f64 = 0.06;
const SIZE_BONUS: f64 = 0.3;
const MIN_COVERAGE: f64 = 0.6;
const MIN_TYPO_RATIO: f64 = 80.0;

/// How much a query word counts. Low ones narrow a search without ruling products out.
fn weight(word: &str) -> f64 {
    match word {
        "organic" => 0.4,
        "fresh" | "large" | "small" | "natural" => 0.2,
        _ => 1.0,
    }
}

/// Fold plurals together: carrots/carrot, berries/berry, cookies/cookie, tomatoes/tomato.
fn stem(mut word: &str) -> Cow<'_, str> {
    if word.len() > 3 && word.ends_with('s') && !word.ends_with("ss") {
        word = &word[..word.len() - 1];
    }
    if word.len() > 3 {
        if let Some(start) = word.strip_suffix("ie") {
            return format!("{start}y").into();
        }
        if ["oe", "che", "she", "sse", "xe"].iter().any(|end| word.ends_with(end)) {
            word = &word[..word.len() - 1];
        }
    }
    word.into()
}

/// Split letters from their accents, and turn the likes of ½ into plain letters and numbers.
#[cfg(target_arch = "wasm32")]
fn decompose(text: &str) -> String {
    // Browsers can do this, so the app doesn't need its own tables of every letter there is.
    js_sys::JsString::from(text).normalize("NFKD").into()
}

#[cfg(not(target_arch = "wasm32"))]
fn decompose(text: &str) -> String {
    unicode_normalization::UnicodeNormalization::nfkd(text).collect()
}

/// Lower-case the text and drop its accents and apostrophes.
fn fold(text: &str) -> Cow<'_, str> {
    let plain = |byte: u8| byte.is_ascii() && !byte.is_ascii_uppercase() && byte != b'\'';
    if text.bytes().all(plain) {
        return text.into();
    }
    let mut folded =
        if text.is_ascii() { text.to_ascii_lowercase() } else { decompose(&text.to_lowercase()) };
    if !folded.is_ascii() || folded.contains('\'') {
        folded.retain(|c| !matches!(c, '\'' | '’' | '\u{300}'..='\u{36f}'));
    }
    folded.into()
}

/// The words in some text that's already folded.
fn words(folded: &str) -> impl Iterator<Item = Cow<'_, str>> {
    folded
        .split(|c: char| !c.is_ascii_lowercase() && !c.is_ascii_digit())
        .filter(|word| !word.is_empty() && !is_filler(word))
        .map(stem)
}

pub fn tokenize(text: &str) -> Vec<String> {
    words(&fold(text)).map(Cow::into_owned).collect()
}

/// Take what's in parentheses out of a name.
fn without_parentheses(name: &str) -> Cow<'_, str> {
    let mut kept = Cow::Borrowed(name);
    let mut from = 0;
    while let Some(open) = kept[from..].find('(').map(|at| from + at)
        && let Some(close) = kept[open..].find(')').map(|at| open + at)
    {
        kept.to_mut().replace_range(open..=close, " ");
        from = open + 1;
    }
    kept
}

#[rustfmt::skip]
fn is_unit(word: &str) -> bool {
    matches!(
        word,
        "floz" | "fz" | "oz" | "ounce" | "ounces" | "pound" | "pounds" | "lb" | "lbs" | "gallon"
        | "gallons" | "gl" | "gal" | "quart" | "quarts" | "qt" | "pint" | "pints" | "pt" | "ml"
        | "liter" | "liters" | "lt" | "l" | "gram" | "grams" | "gr" | "g" | "count" | "ct" | "pack"
        | "packs" | "pk" | "each" | "ea"
    )
}

/// Take sizes such as "12 fl oz" and "6-pack" out of a name.
fn without_sizes(name: &str) -> Cow<'_, str> {
    let mut kept = String::new();
    let (mut copied, mut at) = (0, 0);
    while let Some(start) = name[at..].find(|c: char| c.is_ascii_digit()).map(|start| at + start) {
        let (_, after) = split_number(&name[start..]);
        let (unit, rest) = split_unit(skip(after.trim_start(), '-'));
        if is_unit(&unit) && !name[..start].ends_with(in_word) {
            kept += &name[copied..start];
            kept.push(' ');
            at = name.len() - rest.len();
            copied = at;
        } else {
            at = name.len() - name[start..].trim_start_matches(|c: char| c.is_ascii_digit()).len();
        }
    }
    if copied == 0 {
        return name.into();
    }
    (kept + &name[copied..]).into()
}

/// Split a name into phrases: "Butter, Unsalted - 2 Sticks" has three.
fn phrases(name: &str) -> impl Iterator<Item = &str> {
    name.split([',', ':', '/']).flat_map(|part| part.split(" - ")).flat_map(|it| it.split(" – "))
}

/// The part of a phrase that says what it is: "tuna", in "tuna in olive oil".
fn subject(phrase: &str) -> &str {
    let mut at = 0;
    for word in phrase.split(|c| !in_word(c)) {
        let after_word = || phrase[..at].strip_suffix(' ').is_some_and(|it| it.ends_with(in_word));
        if matches!(word, "with" | "in" | "for" | "from") || word == "no" && after_word() {
            return &phrase[..at];
        }
        at += word.len();
        at += phrase[at..].chars().next().map_or(0, char::len_utf8);
    }
    phrase
}

/// Some text to compare others with, letter by letter.
///
/// A bit stands for each letter, so that 64 of them can be compared at once. RapidFuzz does the same
/// for the terminal app.
struct Letters {
    count: usize,
    blocks: Vec<Block>,
}

/// The places that each letter is in, among up to 64, and which of those are still free.
struct Block {
    places: [u64; 128],
    free: u64,
}

impl Letters {
    fn new(text: &str) -> Self {
        let block = |letters: &[u8]| {
            let mut places = [0; 128];
            for (place, letter) in letters.iter().enumerate() {
                places[usize::from(letter & 127)] |= 1 << place;
            }
            Block { places, free: 0 }
        };
        Self { count: text.len(), blocks: text.as_bytes().chunks(64).map(block).collect() }
    }

    /// How alike this is to another text, from 0 to 100, by the most letters they both have in the
    /// same order.
    fn ratio(&mut self, other: &str) -> f64 {
        let longest = self.count + other.len();
        if longest == 0 {
            return 100.0;
        }
        self.blocks.iter_mut().for_each(|block| block.free = u64::MAX);
        for letter in other.bytes() {
            let mut carry = false;
            for Block { places, free } in &mut self.blocks {
                let found = *free & places[usize::from(letter & 127)];
                let (sum, over) = free.overflowing_add(found);
                let (sum, again) = sum.overflowing_add(u64::from(carry));
                carry = over || again;
                *free = sum | (*free - found);
            }
        }
        let shared: u32 = self.blocks.iter().map(|block| block.free.count_zeros()).sum();
        let distance = longest - 2 * shared as usize;
        (1.0 - distance as f64 / longest as f64) * 100.0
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
    let best_case = 200 * short.min(long) / (short + long);
    if let Some(letters) = letters
        && short >= 4
        && long >= 4
        && best_case as f64 >= MIN_TYPO_RATIO - 1.0
    {
        let ratio = letters.ratio(word);
        if ratio >= MIN_TYPO_RATIO {
            return 0.8 * ratio / 100.0;
        }
    }
    0.0
}

/// Split "2 lb ground beef" or "6 bananas" into how much is wanted, and of what.
pub fn asked_size(query: &str) -> (Option<(f64, Unit)>, String) {
    let query = fold(query.trim());
    let size = parse_size(&query);
    if size.is_none() {
        let food = query.trim_start_matches(|c: char| c.is_ascii_digit());
        let count = query[..query.len() - food.len()].parse::<u32>();
        let name = food.trim_start_matches(' ');
        if let Ok(count @ 1..) = count
            && name.len() < food.len()
            && name.starts_with(|c: char| c.is_ascii_lowercase())
            && let Some(each) = words(&query).last().and_then(|word| one_weighs(&word))
        {
            return (Some((f64::from(count) * each, Unit::Ounce)), name.to_owned());
        }
    }
    (size, without_sizes(&query).into_owned())
}

/// What someone searched for.
struct Query {
    words: Vec<String>,
    /// How much each word counts, and what they add up to.
    weights: Vec<f64>,
    possible: f64,
    pairs: Vec<Pair>,
    /// The only important word, if there's just one.
    food: String,
    /// Words for a dearer version, which weren't asked for.
    unasked: Vec<&'static str>,
    size: Option<(f64, Unit)>,
}

/// Two words next to each other in a search.
struct Pair {
    words: [String; 2],
    /// Run together, so that "almond milk" finds "Almondmilk".
    joined: String,
    /// The other way around, if that means the same: "Butter, Unsalted" is unsalted butter, but
    /// milk chocolate isn't chocolate milk.
    turned: Option<String>,
}

impl Query {
    fn new(text: &str) -> Self {
        let (size, name) = asked_size(text);
        let mut words = tokenize(&name);
        if words.is_empty() {
            words = tokenize(text);
        }
        let weights: Vec<f64> = words.iter().map(|word| weight(word)).collect();
        let mut main = words.iter().filter(|word| weight(word) == 1.0);
        let food = match (main.next(), main.next()) {
            (Some(food), None) => meaning(food).to_owned(),
            _ => String::new(),
        };
        let pairs = words.windows(2).map(|pair| {
            let [a, b] = [&pair[0], &pair[1]];
            let turned = (is_plain(a) || is_plain(b)).then(|| format!("{b}{a}"));
            Pair { words: [a.clone(), b.clone()], joined: format!("{a}{b}"), turned }
        });
        Self {
            pairs: pairs.collect(),
            food,
            unasked: PREMIUM
                .into_iter()
                .filter(|word| !words.iter().any(|it| it == word))
                .collect(),
            size,
            possible: weights.iter().sum(),
            weights,
            words,
        }
    }
}

/// A word in a product's name, and how much it says about what the product is.
struct Word {
    text: String,
    says: u32,
}

/// Whole numbers, so that sums are exact.
fn says(word: &str) -> u32 {
    if word.bytes().all(|byte| byte.is_ascii_digit()) {
        1
    } else if is_plain(word) {
        4
    } else {
        10
    }
}

/// The part of a product's name that says what it is, folded.
fn clean(name: &str) -> String {
    let mut folded = fold(name);
    if folded.contains("non-dairy") {
        // Trader Joe's labels say "Non-Dairy Oat Beverage", but people look for oat milk.
        folded = folded.replace("beverage", "milk").into();
    }
    // Fold it again, because taking ™ apart makes capitals.
    fold(&without_sizes(&without_parentheses(&folded))).into_owned()
}

fn sorted(mut words: Vec<String>) -> Vec<String> {
    words.sort_unstable();
    words.dedup();
    words
}

/// What's needed to compare a product with a search, or with another product.
struct Entry {
    /// The words of its name, in order.
    name: Vec<String>,
    /// The same words, each once and in alphabetical order.
    words: Vec<Word>,
    text: String,
    brand: Vec<String>,
    /// The nouns that say what it is, most telling first.
    heads: Vec<String>,
    /// Words that make it a different food: peanut, in peanut butter.
    kind: Vec<String>,
    size: Option<(f64, Unit)>,
    house: bool,
}

impl Entry {
    fn new(product: &Product) -> Self {
        let cleaned = clean(&product.name);
        let mut heads = Vec::new();
        for phrase in phrases(&cleaned) {
            // In "Peanut Butter Creamy Salted" the noun is "butter".
            let is_noun = |word: &&Cow<str>| {
                !is_plain(word) && word.bytes().all(|byte| byte.is_ascii_alphabetic())
            };
            let words: Vec<Cow<str>> = words(subject(phrase)).collect();
            let mut nouns: Vec<&Cow<str>> = words.iter().filter(is_noun).collect();
            if nouns.is_empty() {
                nouns = words.iter().collect();
            }
            if let Some(last) = nouns.pop() {
                if is_part(last) {
                    heads.extend(nouns.pop().map(|word| word.to_string()));
                }
                heads.push(last.to_string());
            }
        }
        let mut name: Vec<String> = words(&cleaned).map(Cow::into_owned).collect();
        if name.is_empty() {
            name = tokenize(&product.name);
        }
        let words = sorted(name.clone());
        let kind = |word: &&String| words.iter().any(|it| different(it).contains(&word.as_str()));
        Self {
            text: words.join(" "),
            kind: words.iter().filter(kind).cloned().collect(),
            words: words.into_iter().map(|text| Word { says: says(&text), text }).collect(),
            name,
            brand: sorted(tokenize(&product.brand)),
            heads,
            size: product.amount(),
            house: product.house(),
        }
    }

    fn has(&self, word: &str) -> bool {
        self.words.iter().any(|known| known.text == word)
    }

    fn has_any(&self, words: &[&str]) -> bool {
        words.iter().any(|word| self.has(word))
    }

    /// Whether two words next to each other make this one, as "almond milk" makes "almondmilk".
    fn joins(&self, word: &str) -> bool {
        self.name.windows(2).any(|pair| word.strip_prefix(&*pair[0]) == Some(&*pair[1]))
    }

    /// Score this product. `similar` holds the words that match each word of the query.
    fn score(&self, query: &Query, similar: &[FxHashMap<&str, f64>]) -> f64 {
        let (mut earned, mut position) = (0.0, 0.0_f64);
        let mut matched = Vec::new();
        for ((word, &weight), similar) in query.words.iter().zip(&query.weights).zip(similar) {
            let mut pairs = query.pairs.iter().filter(|pair| pair.words.contains(word));
            if pairs.any(|pair| self.has(&pair.joined)) || self.joins(word) {
                earned += weight;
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
            if score == 0.0 {
                earned += weight * self.brand.iter().map(|word| score_of(word)).fold(0.0, f64::max);
                continue;
            }
            earned += weight * score;
            matched.push(best);
            if weight == 1.0 {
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
        let (usual, different) = (usual(&query.food), different(&query.food));
        let unmatched = self.words.iter().filter(|word| !matched.contains(&word.text.as_str()));
        let (plain, other): (Vec<_>, Vec<_>) =
            unmatched.partition(|word| word.says < 10 || usual.contains(&word.text.as_str()));
        let clutter = 0.005 * plain.len() as f64 + 0.03 * other.len() as f64;
        let phrase = query.pairs.iter().any(|pair| {
            self.joins(&pair.joined) || pair.turned.as_ref().is_some_and(|word| self.joins(word))
        });
        let phrase = if phrase { PHRASE_BONUS } else { 0.0 };
        let mut everyday = 0.0;
        if self.has_any(different) {
            everyday = -DIFFERENT_PENALTY;
        } else if position > 0.0 && self.has_any(usual) {
            everyday = USUAL_BONUS;
        }
        if self.has_any(&query.unasked) {
            everyday -= PREMIUM_PENALTY;
        }
        let house = if self.house { HOUSE_BRAND_BONUS } else { 0.0 };
        coverage + position + phrase + everyday + house - clutter.min(0.2)
    }

    /// Say how likely two products are to be the same thing, from about 0 to 1.1, or `None` if
    /// that's less than `least`. `letters` is this product's text.
    fn likeness(&self, letters: &mut Letters, other: &Self, least: f64) -> Option<f64> {
        let weigh = |entry: &Self| entry.words.iter().map(|word| word.says).sum::<u32>();
        let shared = self.words.iter().filter(|word| other.has(&word.text));
        let shared: u32 = shared.map(|word| word.says).sum();
        let brand = if self.house && other.house {
            0.05
        } else if !self.brand.is_empty() && self.brand == other.brand {
            0.1
        } else {
            0.0
        };
        let organic = self.has("organic") == other.has("organic");
        let head = self.heads.iter().any(|head| other.heads.contains(head));
        let parts = [
            0.4 * (f64::from(2 * shared) / f64::from(weigh(self) + weigh(other))),
            0.2 * size_likeness(self.size, other.size),
            brand,
            if organic { 0.0 } else { -0.15 },
            if self.kind == other.kind { 0.0 } else { -0.3 },
            if head { 0.0 } else { -0.2 },
        ];
        let add_up = |letters: f64| parts.iter().fold(letters, |sum, part| sum + part);
        // Comparing them letter by letter takes the longest, so only do it if it could matter.
        let likeness =
            (add_up(0.4) >= least).then(|| add_up(0.4 * letters.ratio(&other.text) / 100.0));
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
fn size_likeness(one: Option<(f64, Unit)>, other: Option<(f64, Unit)>) -> f64 {
    match (one, other) {
        (Some((a, unit)), Some((b, other_unit))) if unit == other_unit => a.min(b) / a.max(b),
        _ => 0.5, // Can't tell, so neither reward nor rule it out.
    }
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
    /// Every word in a name or brand, in alphabetical order, with the products that have it.
    words: Vec<(Box<str>, Vec<usize>)>,
}

impl SearchIndex {
    pub fn new(products: Vec<Product>) -> Self {
        let mut found: FxHashMap<Box<str>, Vec<usize>> = FxHashMap::default();
        let mut add = |word: &str, number: usize| match found.get_mut(word) {
            Some(numbers) if numbers.last() == Some(&number) => {}
            Some(numbers) => numbers.push(number),
            None => {
                found.insert(word.into(), vec![number]);
            }
        };
        for (number, product) in products.iter().enumerate() {
            let cleaned = clean(&product.name);
            words(&cleaned).for_each(|word| add(&word, number));
            if words(&cleaned).next().is_none() {
                let name = tokenize(&product.name);
                if name.is_empty() {
                    continue;
                }
                name.iter().for_each(|word| add(word, number));
            }
            words(&fold(&product.brand)).for_each(|word| add(&word, number));
        }
        let entries = products.iter().map(|_| OnceLock::new()).collect();
        let mut words: Vec<_> = found.into_iter().collect();
        words.sort_unstable_by(|(one, _), (other, _)| one.cmp(other));
        Self { products, entries, words }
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
        let ranked = self.rank(&Query::new(query), prefer, like);
        ranked.into_iter().take(limit).map(|found| found.product.clone()).collect()
    }

    /// The products that have this word.
    fn having(&self, word: &str) -> &[usize] {
        let place = self.words.binary_search_by(|(known, _)| (**known).cmp(word));
        place.map_or(&[], |place| &self.words[place].1)
    }

    /// Products that could have two words that make this one, as "almond milk" makes "almondmilk".
    fn joining(&self, word: &str) -> impl Iterator<Item = &usize> {
        (1..word.len()).filter_map(|at| word.split_at_checked(at)).flat_map(|(one, other)| {
            let other = self.having(other);
            self.having(one).iter().filter(|number| other.binary_search(number).is_ok())
        })
    }

    /// The words on the shelves that a word from a search could mean, and how well each matches.
    fn similar(&self, word: &str) -> FxHashMap<&str, f64> {
        let mut similar = FxHashMap::default();
        let mut meanings = vec![word, meaning(word)];
        meanings.dedup();
        // A word that's on the shelves is spelled right: flour isn't a slip for four.
        let known = meanings.iter().any(|word| !self.having(word).is_empty());
        for word in meanings {
            let mut letters = (!known && word.len() >= 4).then(|| Letters::new(word));
            // Words that don't start the same can only match by allowing for typos.
            let first = match letters {
                Some(_) => 0,
                None => self.words.partition_point(|(known, _)| **known < *word),
            };
            for (known, _) in &self.words[first..] {
                if letters.is_none() && !known.starts_with(word) {
                    break;
                }
                let score = word_score(word, known, letters.as_mut());
                if score > 0.0 {
                    let best = similar.entry(known.as_ref()).or_insert(score);
                    *best = best.max(score);
                }
            }
        }
        similar
    }

    /// The most that each product could match of a search, going only by which words it has.
    fn reach(&self, query: &Query, similar: &[FxHashMap<&str, f64>]) -> Vec<f64> {
        let mut reach = vec![0.0; self.products.len()];
        for ((word, weight), similar) in query.words.iter().zip(&query.weights).zip(similar) {
            let mut best = vec![0.0_f64; self.products.len()];
            let mut mark = |number: usize, score: f64| best[number] = best[number].max(score);
            for (known, score) in similar {
                self.having(known).iter().for_each(|number| mark(*number, *score));
            }
            for pair in query.pairs.iter().filter(|pair| pair.words.contains(word)) {
                self.having(&pair.joined).iter().for_each(|number| mark(*number, 1.0));
            }
            self.joining(word).for_each(|number| mark(*number, 1.0));
            reach.iter_mut().zip(best).for_each(|(reach, best)| *reach += weight * best);
        }
        reach
    }

    fn rank(&self, query: &Query, prefer: &str, like: Option<&Product>) -> Vec<Found<'_>> {
        let similar: Vec<_> = query.words.iter().map(|word| self.similar(word)).collect();
        let reach = self.reach(query, &similar);
        // This skips most of the store.
        let close = |(_, reach): &(usize, &f64)| **reach / query.possible >= MIN_COVERAGE;
        let numbers = reach.iter().enumerate().filter(close).map(|(number, _)| number);
        let brand = tokenize(prefer);
        let mut like = like.map(Entry::new).map(|entry| (Letters::new(&entry.text), entry));
        let mut ranked: Vec<Found> = Vec::new();
        for number in numbers {
            let product = &self.products[number];
            let entry = self.entries[number].get_or_init(|| Box::new(Entry::new(product)));
            if !entry.allowed(prefer, &brand) {
                continue;
            }
            let mut score = entry.score(query, &similar);
            if score == 0.0 {
                continue;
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

/// The same thing at each store that sells it.
pub type Row = BTreeMap<Store, Product>;

/// Products considered at each store when lining them up.
const DEPTH: usize = 40;
const ANCHORS: usize = 10;
/// The likeness at which two products count as the same thing.
const SAME_THING: f64 = 0.58;
/// What a product scores when it is the thing searched for, not just related to it.
const SURE: f64 = 1.12;

/// Find the same thing in every other store's results.
fn same_thing(anchor: &Entry, at: usize, stores: &[Vec<Found>]) -> Vec<Vec<(usize, f64)>> {
    let mut letters = Letters::new(&anchor.text);
    let find = |(store, ranked): (usize, &Vec<Found>)| {
        let others = ranked.iter().enumerate().filter(|_| store != at);
        let same = others.filter_map(|(place, found)| {
            let likeness = anchor.likeness(&mut letters, found.entry, SAME_THING)?;
            Some((place, found.score + likeness))
        });
        same.collect()
    };
    stores.iter().enumerate().map(find).collect()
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
    let query = Query::new(query);
    let mut stores: Vec<Vec<Found>> =
        indexes.values().map(|index| index.rank(&query, prefer, None)).collect();
    stores.iter_mut().for_each(|ranked| ranked.truncate(DEPTH));
    if sure {
        let best = stores.iter().filter_map(|ranked| ranked.first()).map(|found| found.score);
        let enough = SURE.min(best.fold(0.0, f64::max) - 0.2);
        for ranked in &mut stores {
            ranked.retain(|found| found.score >= enough);
        }
    }
    let best_row = || {
        // The first of equally good rows, in store order.
        let (mut top, mut chosen) = (f64::MIN, None);
        for (at, ranked) in stores.iter().enumerate() {
            let left = ranked.iter().enumerate().filter(|(_, found)| !found.taken.get());
            for (place, anchor) in left.take(ANCHORS) {
                // Build the best row around one product: its place in each store's results.
                let mut row = vec![None; stores.len()];
                row[at] = Some(place);
                let mut total = 2.0 * anchor.score;
                let same = anchor.same.get_or_init(|| same_thing(anchor.entry, at, &stores));
                for (store, same) in same.iter().enumerate() {
                    let mut best = 0.0;
                    for &(place, fit) in same {
                        if fit > best && !stores[store][place].taken.get() {
                            (best, row[store]) = (fit, Some(place));
                        }
                    }
                    total += 0.2 * best;
                }
                if total > top {
                    (top, chosen) = (total, Some(row));
                }
            }
        }
        let row =
            indexes.keys().zip(&stores).zip(chosen?).filter_map(|((store, ranked), place)| {
                let found = &ranked[place?];
                found.taken.set(true);
                Some((*store, found.product.clone()))
            });
        Some(row.collect())
    };
    std::iter::from_fn(best_row).take(rows).collect()
}
