//! The words on labels and shopping lists, and what they mean.

use std::borrow::Cow;
use std::sync::LazyLock;

use rustc_hash::FxHashMap;

use crate::models::Aisle;

/// The terminal app reads this file too, so that both match products the same way.
const FILE: &str = include_str!("../../src/pricepal/words.ini");

/// The kinds of words that the file lists, which also says what each is for.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Filler,
    Plain,
    /// Every plain word is one too.
    Adjective,
    Part,
    Premium,
    Flavor,
    Imitation,
    Animal,
    Color,
    /// Doesn't make it another product, such as "organic".
    Either,
    /// Makes anything a different food, such as "pickled".
    Different,
}

impl Kind {
    fn named(name: &str) -> &'static [Kind] {
        match name {
            "filler" => &[Kind::Filler],
            "plain" => &[Kind::Plain, Kind::Adjective],
            "adjective" => &[Kind::Adjective],
            "part" => &[Kind::Part],
            "premium" => &[Kind::Premium],
            "flavor" => &[Kind::Flavor],
            "imitation" => &[Kind::Imitation],
            "animal" => &[Kind::Animal],
            "color" => &[Kind::Color],
            "either" => &[Kind::Either],
            _ => &[],
        }
    }
}

/// The kinds of words that one word is.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Kinds(u16);

impl Kinds {
    fn add(&mut self, kind: Kind) {
        self.0 |= 1 << kind as u16;
    }

    pub fn has(self, kind: Kind) -> bool {
        self.0 & 1 << kind as u16 != 0
    }
}

/// What one word means.
#[derive(Default)]
struct Meaning {
    kinds: Kinds,
    /// Names that start with this word, each with what to call it instead. Long ones come first.
    names: Vec<(Vec<String>, Vec<String>)>,
}

/// The file, by section and word.
#[derive(Default)]
struct Vocabulary {
    words: FxHashMap<String, Meaning>,
    counts: FxHashMap<String, f64>,
    typed: FxHashMap<String, String>,
    usual: FxHashMap<String, Vec<String>>,
    different: FxHashMap<String, Vec<String>>,
    weighs: FxHashMap<String, f64>,
    home: FxHashMap<String, Vec<Aisle>>,
    near: Vec<(Aisle, Aisle)>,
    aisles_of: FxHashMap<String, Vec<Aisle>>,
}

static VOCABULARY: LazyLock<Vocabulary> = LazyLock::new(|| Vocabulary::read(FILE));

impl Vocabulary {
    /// Read the file, skipping whatever makes no sense. The tests check that it all does.
    fn read(file: &str) -> Self {
        let mut entries: Vec<(&str, &str, String)> = Vec::new();
        let mut section = "";
        for line in file.lines() {
            let said = line.trim();
            if said.is_empty() || said.starts_with('#') {
                continue;
            }
            if let Some(name) = said.strip_prefix('[').and_then(|name| name.strip_suffix(']')) {
                section = name;
            } else if line.starts_with(' ') {
                // More of the line before.
                if let Some((_, _, value)) = entries.last_mut() {
                    *value += " ";
                    *value += said;
                }
            } else if let Some((word, value)) = said.split_once(':') {
                entries.push((section, word.trim(), value.trim().to_owned()));
            }
        }
        let mut found = Self::default();
        for (section, word, value) in entries {
            found.add(section, word, &value);
        }
        for meaning in found.words.values_mut() {
            meaning.names.sort_by_key(|(names, _)| std::cmp::Reverse(names.len()));
        }
        found
    }

    fn add(&mut self, section: &str, word: &str, value: &str) {
        let words = |text: &str| stems(text).map(Cow::into_owned).collect::<Vec<_>>();
        let aisles = || value.split_whitespace().filter_map(Aisle::from_name).collect::<Vec<_>>();
        let number = || value.parse().ok().map(|number| (word.to_owned(), number));
        let mut mark = |kinds: &[Kind]| {
            for each in words(value) {
                let meaning = self.words.entry(each).or_default();
                kinds.iter().for_each(|kind| meaning.kinds.add(*kind));
            }
        };
        match section {
            "words" => mark(Kind::named(word)),
            "different" if word == "anything" => mark(&[Kind::Different]),
            "counts" => self.counts.extend(number()),
            "weighs" => self.weighs.extend(number()),
            "same" => {
                let name = if word == "nothing" { vec![] } else { words(word) };
                for other in value.split(',').map(words) {
                    if let Some(first) = other.first().cloned() {
                        self.words.entry(first).or_default().names.push((other, name.clone()));
                    }
                }
            }
            "typed" => drop(self.typed.insert(word.to_owned(), stem(value).into_owned())),
            "usual" => drop(self.usual.insert(stem(word).into_owned(), words(value))),
            "different" => drop(self.different.insert(stem(word).into_owned(), words(value))),
            "home" => drop(self.home.insert(word.to_owned(), aisles())),
            "aisle" => drop(self.aisles_of.insert(word.to_owned(), aisles())),
            "near" => {
                let Some(aisle) = Aisle::from_name(word) else { return };
                for near in aisles() {
                    self.near.extend([(aisle, near), (near, aisle)]);
                }
            }
            _ => {}
        }
    }
}

/// A word on a label or a list, and what it means.
#[derive(Clone)]
pub struct Word<'a> {
    pub text: Cow<'a, str>,
    meaning: Option<&'static Meaning>,
}

impl<'a> Word<'a> {
    pub fn new(text: Cow<'a, str>) -> Self {
        Self { meaning: VOCABULARY.words.get(&*text), text }
    }

    pub fn kinds(&self) -> Kinds {
        self.meaning.map_or(Kinds::default(), |meaning| meaning.kinds)
    }

    pub fn is(&self, kind: Kind) -> bool {
        self.kinds().has(kind)
    }

    /// Names that start with this word, each with what to call it instead.
    fn names(&self) -> &'static [(Vec<String>, Vec<String>)] {
        self.meaning.map_or(&[], |meaning| &meaning.names)
    }
}

pub fn is(word: &str, kind: Kind) -> bool {
    Word::new(word.into()).is(kind)
}

/// Whether a word is a number, such as both in "80/20 ground beef".
pub fn is_number(word: &str) -> bool {
    word.bytes().all(|byte| byte.is_ascii_digit())
}

/// How much a word counts in a search. Low ones narrow it without ruling products out.
pub fn counts(word: &str) -> f64 {
    let word = if is_number(word) { "number" } else { word };
    VOCABULARY.counts.get(word).copied().unwrap_or(1.0)
}

/// What a word means, when people type something else than what labels say.
pub fn typed(word: &str) -> &str {
    VOCABULARY.typed.get(word).map_or(word, |meaning| meaning)
}

/// The everyday kinds of a food, for searches that name only the food.
pub fn usual(food: &str) -> &'static [String] {
    VOCABULARY.usual.get(food).map_or(&[], |words| words)
}

/// Words that make it a different food altogether.
pub fn different(food: &str) -> &'static [String] {
    VOCABULARY.different.get(food).map_or(&[], |words| words)
}

/// About how many ounces one weighs, for things sold both singly and by the pound.
pub fn weighs(food: &str) -> Option<f64> {
    VOCABULARY.weighs.get(food).copied()
}

/// The aisles to look in first for some foods.
pub fn home(food: &str) -> &'static [Aisle] {
    VOCABULARY.home.get(food).map_or(&[], |aisles| aisles)
}

/// What a word in a search, such as "frozen", says about the aisle.
pub fn aisles_of(word: &str) -> &'static [Aisle] {
    VOCABULARY.aisles_of.get(word).map_or(&[], |aisles| aisles)
}

/// Whether different stores put the same things in these two aisles.
pub fn near(one: Aisle, other: Aisle) -> bool {
    VOCABULARY.near.contains(&(one, other))
}

/// Fold plurals together: carrots/carrot, berries/berry, cookies/cookie, tomatoes/tomato.
pub fn stem(word: &str) -> Cow<'_, str> {
    // Short words such as "gas" and "pie" stay as they are.
    let word = match word.as_bytes() {
        [_, _, .., b's', b's'] => word,
        [_, _, .., _, b's'] => word.strip_suffix('s').unwrap_or(word),
        _ => word,
    };
    match word.as_bytes() {
        [_, _, .., b'i', b'e'] => [word.strip_suffix("ie").unwrap_or(word), "y"].concat().into(),
        [_, _, .., b'o' | b'x', b'e']
        | [_, .., b'c' | b's', b'h', b'e']
        | [_, .., b's', b's', b'e'] => word.strip_suffix('e').unwrap_or(word).into(),
        _ => word.into(),
    }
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

/// Put text in lower case, and drop its accents and apostrophes.
pub fn fold(text: &str) -> Cow<'_, str> {
    let plain = |byte: u8| byte.is_ascii() && !byte.is_ascii_uppercase() && byte != b'\'';
    if text.bytes().all(plain) {
        return text.into();
    }
    let mut folded =
        if text.is_ascii() { text.to_ascii_lowercase() } else { decompose(text).to_lowercase() };
    if !folded.is_ascii() || folded.contains('\'') {
        folded.retain(|c| !matches!(c, '\'' | '’' | '\u{300}'..='\u{36f}'));
    }
    folded.into()
}

/// The words in some text that's already folded, with plurals folded too. "2%" has two.
fn stems(folded: &str) -> impl Iterator<Item = Cow<'_, str>> {
    let in_word = |byte: u8| byte.is_ascii_lowercase() || byte.is_ascii_digit();
    let mut rest = folded;
    std::iter::from_fn(move || {
        let start = rest.bytes().position(|byte| in_word(byte) || byte == b'%')?;
        let (_, found) = rest.split_at_checked(start)?;
        let end = found.bytes().position(|byte| !in_word(byte)).unwrap_or(found.len());
        let (word, after) = found.split_at_checked(end.max(1))?;
        rest = after;
        Some(stem(word))
    })
}

/// The same without the likes of "and", which say nothing about a food.
pub fn split(folded: &str) -> Vec<Word<'_>> {
    let mut words = Vec::with_capacity(8); // Enough for most names.
    words.extend(stems(folded).map(Word::new).filter(|word| !word.is(Kind::Filler)));
    words
}

/// The name that some words start with: how many of them it takes, and what to call it instead.
fn name_first(words: &[Word]) -> Option<(usize, &'static [String])> {
    let same = |(said, _): &&(Vec<String>, Vec<String>)| {
        said.len() <= words.len() && said.iter().zip(words).all(|(said, word)| *said == word.text)
    };
    let (said, name) = words.first()?.names().iter().find(same)?;
    Some((said.len(), name))
}

/// Call everything by one name: garbanzo beans become chickpeas.
pub fn rename<'a, 'b>(words: &'b [Word<'a>]) -> Cow<'b, [Word<'a>]> {
    let mut ends = (0..words.len()).filter_map(|at| words.get(at..));
    if !ends.any(|rest| name_first(rest).is_some()) {
        return words.into(); // As most do.
    }
    let mut result = Vec::with_capacity(words.len());
    let mut rest = words;
    while let [first, after @ ..] = rest {
        if let Some((count, name)) = name_first(rest) {
            result.extend(name.iter().map(|word| Word::new(word.into())));
            rest = rest.get(count..).unwrap_or(after);
        } else {
            result.push(first.clone());
            rest = after;
        }
    }
    result.into()
}

/// The words in some text, with each thing called by one name.
pub fn tokenize(text: &str) -> Vec<String> {
    let text = fold(text);
    let said = split(&text);
    rename(&said).iter().map(|word| word.text.to_string()).collect()
}
