//! Product search that ranks what a thing *is* above what merely mentions it.
//!
//! Searching "carrots" should list bags of carrots before carrot cake. Product names put the noun
//! that says what the product is at the end of a phrase ("Organic Rainbow Carrots", "Butter,
//! Unsalted"), so matches on that word score higher than matches elsewhere in the name.

use std::collections::{BTreeSet, HashMap, HashSet};
use std::sync::LazyLock;

use regex::Regex;
use unicode_normalization::UnicodeNormalization;
use unicode_normalization::char::canonical_combining_class;

use crate::models::{Product, regex};

const STOPWORDS: [&str; 7] = ["a", "and", "for", "in", "of", "the", "with"];
/// Words that describe the ordinary version of a food. Other words usually mean a different
/// product, so "butter" ranks "Salted Butter" above "Fig Butter".
#[rustfmt::skip]
const PLAIN: [&str; 35] = [
    "baby", "boneless", "brown", "cage", "creamy", "crunchy", "cultured", "cut", "extra", "fat",
    "fine", "free", "fresh", "grade", "ground", "large", "lowfat", "medium", "natural", "nonfat",
    "organic", "pasture", "peeled", "raised", "raw", "reduced", "salted", "shredded", "skinless",
    "sliced", "small", "unsalted", "virgin", "white", "whole",
];

static PARENTHESES: LazyLock<Regex> = LazyLock::new(|| regex(r"\([^)]*\)"));
static SIZE: LazyLock<Regex> = LazyLock::new(|| {
    regex(concat!(
        r"\b\d+(?:\.\d+)?\s*-?(?:fl\.? ?oz|fz|oz|ounces?|pounds?|lbs?|gallons?|gl|gal",
        r"|quarts?|qt|pints?|pt|ml|liters?|lt|l|grams?|gr|g|count|ct|packs?|pk|each|ea)\b",
    ))
});
static SEGMENTS: LazyLock<Regex> = LazyLock::new(|| regex(r",|:|\s[-–]\s|/"));
static QUALIFIER: LazyLock<Regex> = LazyLock::new(|| regex(r"\b(?:with|in|for|from)\b|\w (no)\b"));

/// Trader Joe's sells mostly its own brand, so Whole Foods' own brands are the closest comparison.
/// "Produce" and the like are how Whole Foods labels loose fruit, vegetables, meat and fish.
const HOUSE_BRANDS: [&str; 5] = ["365", "whole foods", "produce", "meat", "seafood"];
const HOUSE_BRAND_BONUS: f64 = 0.05;
const PHRASE_BONUS: f64 = 0.1;
const SAME_SIZE_BONUS: f64 = 0.3;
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

fn word_score(query: &str, word: &str) -> f64 {
    if query == word {
        return 1.0;
    }
    let (short, long) = (query.len(), word.len());
    if short >= 2 && word.starts_with(query) {
        return 0.6 + 0.35 * short as f64 / long as f64;
    }
    // Words whose lengths differ this much can't reach the minimum, so don't compare them.
    let best_case = 200 * short.min(long) / (short + long);
    if short >= 4 && long >= 4 && best_case as f64 >= MIN_TYPO_RATIO - 1.0 {
        let ratio = ratio(query, word);
        if ratio >= MIN_TYPO_RATIO {
            return 0.8 * ratio / 100.0;
        }
    }
    0.0
}

struct Entry {
    product: Product,
    tokens: BTreeSet<String>,
    /// Adjacent words run together, so "almondmilk" finds "Almond Milk".
    joined: HashSet<String>,
    brand: HashSet<String>,
    text: String,
    head: String,
    other_heads: Vec<String>,
    bonus: f64,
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
        let mut heads = SEGMENTS.split(&cleaned).filter_map(|segment| {
            let end = QUALIFIER
                .captures(segment)
                .map_or(segment.len(), |found| found.get(1).unwrap_or(found.get_match()).start());
            // In "Peanut Butter Creamy Salted" the noun is "butter".
            let words = tokenize(&segment[..end]);
            words.iter().rfind(|word| !is_plain(word)).or(words.last()).cloned()
        });
        let head = heads.next().unwrap_or_default();
        let other_heads = heads.collect();
        let mut words = tokenize(&cleaned);
        if words.is_empty() {
            words = tokenize(&product.name);
        }
        let joined = pairs(&words).collect();
        let tokens: BTreeSet<String> = words.into_iter().collect();
        let brand = product.brand.to_lowercase();
        let house = HOUSE_BRANDS.iter().any(|name| brand.starts_with(name));
        Self {
            product: product.clone(),
            joined,
            brand: tokenize(&product.brand).into_iter().collect(),
            text: tokens.iter().map(String::as_str).collect::<Vec<_>>().join(" "),
            tokens,
            head,
            other_heads,
            bonus: if house { HOUSE_BRAND_BONUS } else { 0.0 },
        }
    }

    /// Score this product. `similar` holds, for each query word, the words that match it.
    fn score(&self, query: &[String], similar: &HashMap<&str, HashMap<&str, f64>>) -> f64 {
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
                if *best == self.head {
                    position = position.max(0.3 * score);
                } else if self.other_heads.contains(best) {
                    position = position.max(0.2 * score);
                }
            }
        }

        let coverage = earned / possible;
        if coverage < MIN_COVERAGE {
            return 0.0;
        }
        let unmatched = self.tokens.iter().filter(|token| !matched.contains(token));
        let (plain, other): (Vec<_>, Vec<_>) = unmatched
            .partition(|word| is_plain(word) || word.bytes().all(|byte| byte.is_ascii_digit()));
        let clutter = 0.005 * plain.len() as f64 + 0.03 * other.len() as f64;
        let phrase = pairs(query).any(|pair| self.joined.contains(&pair));
        let phrase = if phrase { PHRASE_BONUS } else { 0.0 };
        coverage + position + phrase + self.bonus - clutter.min(0.2)
    }
}

/// Compare package sizes: 1 for the same size, 0.5 for half or double, and so on.
fn size_likeness(one: &Product, other: &Product) -> f64 {
    match (one.amount(), other.amount()) {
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
    /// `like` is the product already chosen at the other store. Products that resemble it in name
    /// and package size move up, so its counterpart is usually the first result.
    pub fn search(&self, query: &str, like: Option<&Product>, limit: usize) -> Vec<Product> {
        let words = tokenize(query);
        let similar: HashMap<&str, HashMap<&str, f64>> = words
            .iter()
            .map(|word| {
                let known = self.vocabulary.iter().map(|known| (known, word_score(word, known)));
                let matches = known.filter(|(_, score)| *score > 0.0);
                (word.as_str(), matches.map(|(known, score)| (known.as_str(), score)).collect())
            })
            .collect();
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

        let reference = like.map(|product| (product, Entry::new(product)));
        let mut ranked: Vec<(f64, &Product)> = Vec::new();
        for entry in candidates.into_iter().map(|number| &self.entries[number]) {
            let mut score = entry.score(&words, &similar);
            if score == 0.0 {
                continue;
            }
            if let Some((like, reference)) = &reference {
                score += SAME_SIZE_BONUS * size_likeness(like, &entry.product);
                score += 0.8 * ratio(&reference.text, &entry.text) / 100.0;
                if reference.tokens.contains("organic") != entry.tokens.contains("organic") {
                    score -= 0.15;
                }
            }
            ranked.push((score, &entry.product));
        }
        ranked.sort_by(|(a_score, a), (b_score, b)| {
            b_score
                .total_cmp(a_score)
                .then_with(|| b.in_stock.cmp(&a.in_stock))
                .then_with(|| a.name.cmp(&b.name))
                .then_with(|| a.cents.cmp(&b.cents))
        });
        ranked.into_iter().take(limit).map(|(_, product)| product.clone()).collect()
    }
}
