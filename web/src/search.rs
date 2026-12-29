//! Product search, and lining up the same thing across stores.
//!
//! Search ranks what a thing *is* above what merely mentions it.
//!
//! Searching "carrots" should list bags of carrots before carrot cake. Product names put the noun
//! that says what the product is at the end of a phrase ("Organic Rainbow Carrots", "Butter,
//! Unsalted"), so matches on that word score higher than matches elsewhere in the name.

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::sync::LazyLock;

use regex::Regex;
use unicode_normalization::UnicodeNormalization;
use unicode_normalization::char::canonical_combining_class;

use crate::models::{Product, Store, Unit, one_weighs, parse_size, regex};

const STOPWORDS: [&str; 7] = ["a", "and", "for", "in", "of", "the", "with"];
/// Words that describe the ordinary version of a food. Other words usually mean a different
/// product, so "butter" ranks "Salted Butter" above "Fig Butter".
#[rustfmt::skip]
const PLAIN: [&str; 38] = [
    "aa", "baby", "boneless", "brown", "cage", "creamy", "crunchy", "cultured", "cut", "enriched",
    "extra", "fat", "fine", "free", "fresh", "grade", "ground", "large", "lowfat", "medium",
    "natural", "nonfat", "organic", "pasture", "peeled", "raised", "raw", "reduced", "salted",
    "shredded", "skinless", "sliced", "small", "unbleached", "unsalted", "virgin", "white", "whole",
];
/// Parts and shapes. In "Chicken Breast" the food is the word before.
#[rustfmt::skip]
const PARTS: [&str; 23] = [
    "bag", "breast", "bunch", "chop", "clove", "crown", "drumstick", "fillet", "floret", "half",
    "heart", "leaf", "leave", "loin", "quarter", "slice", "spear", "steak", "stick", "tender",
    "tenderloin", "thigh", "wing",
];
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

static PARENTHESES: LazyLock<Regex> = LazyLock::new(|| regex(r"\([^)]*\)"));
static SIZE: LazyLock<Regex> = LazyLock::new(|| {
    regex(concat!(
        r"\b\d+(?:\.\d+)?\s*-?(?:fl\.? ?oz|fz|oz|ounces?|pounds?|lbs?|gallons?|gl|gal",
        r"|quarts?|qt|pints?|pt|ml|liters?|lt|l|grams?|gr|g|count|ct|packs?|pk|each|ea)\b",
    ))
});
static SEGMENTS: LazyLock<Regex> = LazyLock::new(|| regex(r",|:|\s[-–]\s|/"));
static QUALIFIER: LazyLock<Regex> = LazyLock::new(|| regex(r"\b(?:with|in|for|from)\b|\w (no)\b"));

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

fn is_plain(word: &str) -> bool {
    PLAIN.contains(&word)
}

/// Fold plurals together: carrots/carrot, berries/berry, cookies/cookie, tomatoes/tomato.
fn stem(word: &str) -> String {
    let mut word = word;
    if word.len() > 3 && word.ends_with('s') && !word.ends_with("ss") {
        word = &word[..word.len() - 1];
    }
    if word.len() > 3 {
        if let Some(start) = word.strip_suffix("ie") {
            return format!("{start}y");
        }
        if ["oe", "che", "she", "sse", "xe"].iter().any(|end| word.ends_with(end)) {
            word = &word[..word.len() - 1];
        }
    }
    word.to_owned()
}

/// Lower-case the text and drop its accents and apostrophes.
fn fold(text: &str) -> String {
    text.to_lowercase()
        .nfkd()
        .filter(|&c| canonical_combining_class(c) == 0 && c != '\'' && c != '’')
        .collect()
}

pub fn tokenize(text: &str) -> Vec<String> {
    fold(text)
        .split(|c: char| !c.is_ascii_lowercase() && !c.is_ascii_digit())
        .filter(|word| !word.is_empty() && !STOPWORDS.contains(word))
        .map(stem)
        .collect()
}

fn pairs(words: &[String]) -> impl Iterator<Item = String> {
    words.windows(2).map(|pair| format!("{}{}", pair[0], pair[1]))
}

/// How alike two strings are, from 0 to 100, by the longest run of characters they share in order.
fn ratio(one: &str, other: &str) -> f64 {
    let (one, other) = (one.as_bytes(), other.as_bytes());
    let longest = one.len() + other.len();
    if longest == 0 {
        return 100.0;
    }
    let mut row = vec![0usize; other.len() + 1];
    for a in one {
        let mut diagonal = 0;
        for (column, b) in other.iter().enumerate() {
            let above = row[column + 1];
            row[column + 1] = if a == b { diagonal + 1 } else { above.max(row[column]) };
            diagonal = above;
        }
    }
    let distance = longest - 2 * row[other.len()];
    (1.0 - distance as f64 / longest as f64) * 100.0
}

fn word_score(query: &str, word: &str, typos: bool) -> f64 {
    if query == word {
        return 1.0;
    }
    let (short, long) = (query.len(), word.len());
    if short >= 2 && word.starts_with(query) {
        return 0.6 + 0.35 * short as f64 / long as f64;
    }
    // Words whose lengths differ this much can't reach the minimum, so don't compare them.
    let best_case = 200 * short.min(long) / (short + long);
    if typos && short >= 4 && long >= 4 && best_case as f64 >= MIN_TYPO_RATIO - 1.0 {
        let ratio = ratio(query, word);
        if ratio >= MIN_TYPO_RATIO {
            return 0.8 * ratio / 100.0;
        }
    }
    0.0
}

static COUNT: LazyLock<Regex> = LazyLock::new(|| regex(r"^(\d+) +[a-z]"));

/// Split "2 lb ground beef" or "6 bananas" into how much is wanted, and of what.
pub fn asked_size(query: &str) -> (Option<(f64, Unit)>, String) {
    let query = fold(query.trim());
    let size = parse_size(&query);
    if size.is_none()
        && let Some(found) = COUNT.captures(&query)
        && let Some(each) = tokenize(&query).last().and_then(|word| one_weighs(word))
        && let Ok(count @ 1..) = found[1].parse::<u32>()
    {
        let ounces = f64::from(count) * each;
        return (Some((ounces, Unit::Ounce)), query[found.get_match().end() - 1..].to_owned());
    }
    (size, SIZE.replace_all(&query, " ").into_owned())
}

struct Entry {
    product: Product,
    tokens: BTreeSet<String>,
    /// Adjacent words run together, so "almondmilk" finds "Almond Milk".
    joined: HashSet<String>,
    brand: BTreeSet<String>,
    text: String,
    /// The nouns that say what it is, most telling first.
    heads: Vec<String>,
    /// Words that make it a different food: peanut, in peanut butter.
    kind: BTreeSet<&'static str>,
    size: Option<(f64, Unit)>,
    house: bool,
}

impl Entry {
    fn new(product: &Product) -> Self {
        let mut name = fold(&product.name);
        if name.contains("non-dairy") {
            // Trader Joe's labels say "Non-Dairy Oat Beverage", but people look for oat milk.
            name = name.replace("beverage", "milk");
        }
        let name = PARENTHESES.replace_all(&name, " ");
        let cleaned = SIZE.replace_all(&name, " ");
        let mut heads = Vec::new();
        for segment in SEGMENTS.split(&cleaned) {
            let end = QUALIFIER
                .captures(segment)
                .map_or(segment.len(), |found| found.get(1).unwrap_or(found.get_match()).start());
            // In "Peanut Butter Creamy Salted" the noun is "butter".
            let words = tokenize(&segment[..end]);
            let is_noun = |word: &&String| {
                !is_plain(word) && word.bytes().all(|byte| byte.is_ascii_alphabetic())
            };
            let mut nouns: Vec<&String> = words.iter().filter(is_noun).collect();
            if nouns.is_empty() {
                nouns = words.iter().collect();
            }
            if let Some(last) = nouns.pop() {
                if PARTS.contains(&last.as_str()) {
                    heads.extend(nouns.pop().cloned());
                }
                heads.push(last.clone());
            }
        }
        let mut words = tokenize(&cleaned);
        if words.is_empty() {
            words = tokenize(&product.name);
        }
        let joined = pairs(&words).collect();
        let tokens: BTreeSet<String> = words.into_iter().collect();
        let kind = tokens.iter().flat_map(|token| different(token)).copied();
        Self {
            product: product.clone(),
            joined,
            brand: tokenize(&product.brand).into_iter().collect(),
            text: tokens.iter().map(String::as_str).collect::<Vec<_>>().join(" "),
            kind: kind.filter(|word| tokens.contains(*word)).collect(),
            tokens,
            heads,
            size: product.amount(),
            house: product.house(),
        }
    }

    /// Score this product.
    ///
    /// `similar` holds, for each query word, the words that match it. `food` is the query's only
    /// important word, if it has just one.
    fn score(
        &self,
        query: &[String],
        similar: &HashMap<&str, HashMap<&str, f64>>,
        food: &str,
    ) -> f64 {
        // "almond milk" should find "Almondmilk".
        let compounds: HashSet<&String> = query
            .windows(2)
            .filter(|pair| self.tokens.contains(&format!("{}{}", pair[0], pair[1])))
            .flatten()
            .collect();

        let (mut earned, mut possible, mut position) = (0.0, 0.0, 0.0_f64);
        let mut matched = HashSet::new();
        for word in query {
            let weight = weight(word);
            possible += weight;
            if compounds.contains(word) || self.joined.contains(word) {
                earned += weight;
                continue;
            }
            let score_of = |token: &String| similar[word.as_str()].get(token.as_str()).copied();
            // Of equally good words, the last alphabetically is used.
            let (score, best) =
                self.tokens.iter().map(|token| (score_of(token).unwrap_or(0.0), token)).fold(
                    (0.0, None),
                    |top, (score, token)| {
                        if score >= top.0 { (score, Some(token)) } else { top }
                    },
                );
            let Some(best) = best.filter(|_| score > 0.0) else {
                earned += weight * self.brand.iter().filter_map(score_of).fold(0.0, f64::max);
                continue;
            };
            earned += weight * score;
            matched.insert(best);
            if weight == 1.0 {
                if self.heads.first() == Some(best) {
                    position = position.max(0.3 * score);
                } else if self.heads.contains(best) {
                    position = position.max(0.2 * score);
                }
            }
        }

        let coverage = earned / possible;
        if coverage < MIN_COVERAGE {
            return 0.0;
        }
        let has = |words: &[&str]| words.iter().any(|&word| self.tokens.contains(word));
        let unmatched = self.tokens.iter().filter(|token| !matched.contains(token));
        let (plain, other): (Vec<_>, Vec<_>) = unmatched.partition(|word| {
            is_plain(word) || usual(food).contains(&word.as_str()) || is_number(word)
        });
        let clutter = 0.005 * plain.len() as f64 + 0.03 * other.len() as f64;
        let phrase = query.windows(2).any(|pair| {
            let [a, b] = pair else { return false };
            // "Butter, Unsalted" is unsalted butter, but milk chocolate isn't chocolate milk.
            let turned = (is_plain(a) || is_plain(b)) && self.joined.contains(&format!("{b}{a}"));
            turned || self.joined.contains(&format!("{a}{b}"))
        });
        let phrase = if phrase { PHRASE_BONUS } else { 0.0 };
        let mut everyday = 0.0;
        if has(different(food)) {
            everyday = -DIFFERENT_PENALTY;
        } else if position > 0.0 && has(usual(food)) {
            everyday = USUAL_BONUS;
        }
        let asked = |word: &&&str| query.iter().any(|asked| asked == **word);
        if PREMIUM.iter().filter(|word| !asked(word)).any(|&word| self.tokens.contains(word)) {
            everyday -= PREMIUM_PENALTY;
        }
        let house = if self.house { HOUSE_BRAND_BONUS } else { 0.0 };
        coverage + position + phrase + everyday + house - clutter.min(0.2)
    }

    /// Say how likely two products are to be the same thing, from about 0 to 1.1.
    fn likeness(&self, other: &Self) -> f64 {
        let weigh = |words: &BTreeSet<String>| words.iter().map(|word| says(word)).sum::<u32>();
        let shared: u32 = self.tokens.intersection(&other.tokens).map(|word| says(word)).sum();
        let total = weigh(&self.tokens) + weigh(&other.tokens);
        let mut likeness = 0.4 * ratio(&self.text, &other.text) / 100.0;
        likeness += 0.4 * (f64::from(2 * shared) / f64::from(total));
        likeness += 0.2 * size_likeness(self.size, other.size);
        if self.house && other.house {
            likeness += 0.05;
        } else if !self.brand.is_empty() && self.brand == other.brand {
            likeness += 0.1;
        }
        if self.tokens.contains("organic") != other.tokens.contains("organic") {
            likeness -= 0.15;
        }
        if self.kind != other.kind {
            likeness -= 0.3;
        }
        if !self.heads.iter().any(|head| other.heads.contains(head)) {
            likeness -= 0.2;
        }
        likeness
    }

    /// Whether this fits what's preferred: nothing, organic, the store's own, or a brand.
    fn allowed(&self, prefer: &str) -> bool {
        match prefer {
            "" => true,
            STORE_BRAND => self.house,
            ORGANIC => self.tokens.contains("organic"),
            _ => {
                let wanted = tokenize(prefer);
                let has = |word| self.brand.contains(word) || self.tokens.contains(word);
                !wanted.is_empty() && wanted.iter().all(has)
            }
        }
    }
}

pub const STORE_BRAND: &str = "store brand";
pub const ORGANIC: &str = "organic";

fn is_number(word: &str) -> bool {
    word.bytes().all(|byte| byte.is_ascii_digit())
}

/// How much a word says about what something is. Whole numbers, so that sums are exact.
fn says(word: &str) -> u32 {
    if is_number(word) {
        1
    } else if is_plain(word) {
        4
    } else {
        10
    }
}

/// Compare package sizes: 1 for the same size, 0.5 for half or double, and so on.
fn size_likeness(one: Option<(f64, Unit)>, other: Option<(f64, Unit)>) -> f64 {
    match (one, other) {
        (Some((a, unit)), Some((b, other_unit))) if unit == other_unit => a.min(b) / a.max(b),
        _ => 0.5, // Can't tell, so neither reward nor rule it out.
    }
}

pub struct SearchIndex {
    entries: Vec<Entry>,
    containing: HashMap<String, Vec<usize>>,
    vocabulary: HashSet<String>,
}

impl SearchIndex {
    pub fn new(products: &[Product]) -> Self {
        let entries: Vec<Entry> =
            products.iter().map(Entry::new).filter(|entry| !entry.tokens.is_empty()).collect();
        let mut containing: HashMap<String, Vec<usize>> = HashMap::new();
        let mut vocabulary = HashSet::new();
        for (number, entry) in entries.iter().enumerate() {
            for word in entry.tokens.iter().chain(&entry.joined).chain(&entry.brand) {
                containing.entry(word.clone()).or_default().push(number);
            }
            vocabulary.extend(entry.tokens.iter().chain(&entry.brand).cloned());
        }
        Self { entries, containing, vocabulary }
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
        let ranked = self.rank(query, prefer, like);
        ranked.into_iter().take(limit).map(|(_, entry)| entry.product.clone()).collect()
    }

    fn rank(&self, query: &str, prefer: &str, like: Option<&Product>) -> Vec<(f64, &Entry)> {
        let (wanted_size, name) = asked_size(query);
        let mut words = tokenize(&name);
        if words.is_empty() {
            words = tokenize(query);
        }
        let similar: HashMap<&str, HashMap<&str, f64>> = words
            .iter()
            .map(|word| {
                let meant = meaning(word);
                // A word that's on the shelves is spelled right: flour isn't a slip for four.
                let typos = !self.vocabulary.contains(word) && !self.vocabulary.contains(meant);
                let score = |known: &str| match word_score(word, known, typos) {
                    score if meant == word => score,
                    score => score.max(word_score(meant, known, typos)),
                };
                let known = self.vocabulary.iter().map(|known| (known.as_str(), score(known)));
                (word.as_str(), known.filter(|(_, score)| *score > 0.0).collect())
            })
            .collect();
        let mut main = words.iter().filter(|word| weight(word) == 1.0);
        let food = match (main.next(), main.next()) {
            (Some(food), None) => meaning(food),
            _ => "",
        };
        // Only products containing some matching word can score, which skips most of the catalog.
        let joined: Vec<String> = pairs(&words).collect();
        let candidates: BTreeSet<usize> = words
            .iter()
            .chain(&joined)
            .map(String::as_str)
            .chain(similar.values().flat_map(|scores| scores.keys().copied()))
            .filter_map(|word| self.containing.get(word))
            .flatten()
            .copied()
            .collect();

        let reference = like.map(Entry::new);
        let mut ranked: Vec<(f64, &Entry)> = Vec::new();
        for entry in candidates.into_iter().map(|number| &self.entries[number]) {
            if !entry.allowed(prefer) {
                continue;
            }
            let mut score = entry.score(&words, &similar, food);
            if score == 0.0 {
                continue;
            }
            if wanted_size.is_some() {
                score += SIZE_BONUS * size_likeness(wanted_size, entry.size);
            }
            if let Some(reference) = &reference {
                score += 1.2 * reference.likeness(entry);
            }
            ranked.push((score, entry));
        }
        ranked.sort_by(|(a_score, a), (b_score, b)| {
            let (a, b) = (&a.product, &b.product);
            b_score
                .total_cmp(a_score)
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
    let mut left: Vec<(Store, Vec<(f64, &Entry)>)> = indexes
        .iter()
        .map(|(&store, index)| {
            let mut ranked = index.rank(query, prefer, None);
            ranked.truncate(DEPTH);
            (store, ranked)
        })
        .collect();
    if sure {
        let best = left.iter().filter_map(|(_, ranked)| ranked.first()).map(|(score, _)| *score);
        let enough = SURE.min(best.fold(0.0, f64::max) - 0.2);
        for (_, ranked) in &mut left {
            ranked.retain(|(score, _)| *score >= enough);
        }
    }
    let mut known: HashMap<(*const Entry, *const Entry), f64> = HashMap::new();
    let mut result = Vec::new();
    while result.len() < rows && left.iter().any(|(_, ranked)| !ranked.is_empty()) {
        // The first of equally good rows, in store order.
        let (mut top, mut chosen) = (f64::MIN, Vec::new());
        for (at, (_, ranked)) in left.iter().enumerate() {
            for (place, &(score, anchor)) in ranked.iter().enumerate().take(ANCHORS) {
                // Build the best row around one product: each store's place in its results.
                let mut row = vec![None; left.len()];
                row[at] = Some(place);
                let mut total = 2.0 * score;
                for (other, (_, ranked)) in left.iter().enumerate().filter(|(n, _)| *n != at) {
                    let mut best = 0.0;
                    for (number, &(relevance, entry)) in ranked.iter().enumerate() {
                        let same = *known
                            .entry((std::ptr::from_ref(anchor), std::ptr::from_ref(entry)))
                            .or_insert_with(|| anchor.likeness(entry));
                        if same >= SAME_THING && relevance + same > best {
                            best = relevance + same;
                            row[other] = Some(number);
                        }
                    }
                    if row[other].is_some() {
                        total += 0.2 * best;
                    }
                }
                if total > top {
                    (top, chosen) = (total, row);
                }
            }
        }
        let taken = left.iter_mut().zip(chosen).filter_map(|((store, ranked), place)| {
            Some((*store, ranked.remove(place?).1.product.clone()))
        });
        result.push(taken.collect());
    }
    result
}
