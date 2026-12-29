//! Shopping lists as plain text, for typing, saving and sharing.
//!
//! Each line is an item: "2 whole milk", "eggs x3" or "1 lb ground beef". What to match goes in
//! square brackets, as in "butter [Kerrygold]", "kale [organic]" or "rice [store brand]". Products
//! picked by hand follow in braces, by store and product number, or a dash for none:
//! "bread {TJ:12345 LD:67890 HM:-}".

use std::collections::BTreeMap;
use std::sync::LazyLock;

use regex::Regex;

use crate::basket::Line;
use crate::models::{Product, Store, regex};
use crate::search::{ORGANIC, STORE_BRAND, SearchIndex, asked_size};

static BULLET: LazyLock<Regex> =
    LazyLock::new(|| regex(r"^(?:(?:[-*•–]|\[[ xX]?\]|\d+[.)] )\s*)+"));
static PICKED: LazyLock<Regex> = LazyLock::new(|| regex(r"\{([^}]*)\}\s*$"));
static PREFER: LazyLock<Regex> = LazyLock::new(|| regex(r"\[([^\]]*)\]\s*$"));
static TIMES_AFTER: LazyLock<Regex> = LazyLock::new(|| regex(r"(?i)\s+[x×]\s?(\d{1,3})$"));
static TIMES_BEFORE: LazyLock<Regex> =
    LazyLock::new(|| regex(r"(?i)^(\d{1,3})(?:\s?[x×]\s+|\s+)(.+)$"));
static EGGS: LazyLock<Regex> = LazyLock::new(|| regex(r"(?i)\beggs?$"));
static DOZEN: LazyLock<Regex> = LazyLock::new(|| regex(r"(?i)^(?:(?:a|one|1) )?dozen "));
/// In place of a product number, when a store was left out by hand.
const NONE: &str = "-";

/// An item, with the product number picked at each store.
pub type Item = (Line, BTreeMap<Store, String>);

/// Take what a pattern found off the end of the text, returning its first group.
fn take_end<'a>(text: &mut &'a str, pattern: &Regex) -> Option<&'a str> {
    let found = pattern.captures(text)?;
    let group = found.get(1)?.as_str();
    *text = text[..found.get_match().start()].trim();
    Some(group)
}

fn parse_item(text: &str) -> Option<Item> {
    let text = text.trim();
    let mut text = text[BULLET.find(text).map_or(0, |found| found.end())..].trim();
    let mut picked = BTreeMap::new();
    for each in take_end(&mut text, &PICKED).unwrap_or_default().split_whitespace() {
        if let Some((code, sku)) = each.split_once(':')
            && let Some(store) = Store::from_code(code)
            && !sku.is_empty()
        {
            picked.insert(store, sku.to_owned());
        }
    }
    let prefer = take_end(&mut text, &PREFER).unwrap_or_default();
    let mut prefer = prefer.split_whitespace().collect::<Vec<_>>().join(" ");
    if [ORGANIC, STORE_BRAND].contains(&prefer.to_lowercase().as_str()) {
        prefer = prefer.to_lowercase();
    }
    let mut quantity: u32 = 1;
    if let Some(times) = take_end(&mut text, &TIMES_AFTER) {
        quantity = times.parse().ok()?;
    } else if let Some(found) = TIMES_BEFORE.captures(text) {
        let (_, [times, rest]) = found.extract();
        if asked_size(text).0.is_none() {
            text = rest.trim();
            quantity = times.parse().ok()?;
            if EGGS.is_match(text) && quantity >= 6 {
                quantity = quantity.div_ceil(12); // "12 eggs" is one carton.
            }
        }
    }
    if let Some(dozen) = DOZEN.find(text).filter(|_| EGGS.is_match(text)) {
        text = &text[dozen.end()..];
    }
    let line = Line { quantity: quantity.max(1), prefer, ..Line::new(text) };
    (!text.is_empty()).then_some((line, picked))
}

/// Read a list, one item to a line, or separated by commas if it's all on one line.
pub fn parse(text: &str) -> Vec<Item> {
    let mut lines: Vec<&str> = text.lines().filter(|line| !line.trim().is_empty()).collect();
    if let [only] = lines[..] {
        lines = only.split(',').collect();
    }
    lines.into_iter().filter_map(parse_item).collect()
}

/// Match an item on a list at every store.
pub fn to_line(
    (mut line, picked): Item,
    indexes: &BTreeMap<Store, &SearchIndex>,
    find: impl Fn(Store, &str) -> Option<Product>,
) -> Line {
    for (store, sku) in picked {
        let product = find(store, &sku);
        if product.is_some() || sku == NONE {
            line.picked.insert(store);
        }
        line.products.extend(product.map(|product| (store, product)));
    }
    line.find(indexes);
    line
}

/// Write lines as a list that `parse` reads back.
pub fn write(lines: &[Line]) -> String {
    let write_line = |line: &Line| {
        let mut text = line.label.replace(['[', ']', '{', '}', ',', '\n'], " ").trim().to_owned();
        if line.quantity > 1 {
            text += &format!(" x{}", line.quantity);
        }
        if !line.prefer.is_empty() {
            text += &format!(" [{}]", line.prefer);
        }
        let picked: Vec<String> = line
            .picked
            .iter()
            .map(|store| {
                let sku = line.products.get(store).map_or(NONE, |product| &product.sku);
                format!("{}:{sku}", store.code())
            })
            .collect();
        if !picked.is_empty() {
            text += &format!(" {{{}}}", picked.join(" "));
        }
        text
    };
    lines.iter().map(write_line).collect::<Vec<_>>().join("\n")
}

/// The end of an address that opens this list in the web app.
pub fn share_hash(lines: &[Line]) -> String {
    // Labels never hold commas, so those can separate the items. They keep the address short.
    let mut hash = "#list=".to_owned();
    for byte in write(lines).replace('\n', ",").bytes() {
        match byte {
            b' ' => hash.push('+'),
            b'a'..=b'z' | b'A'..=b'Z' | b'0'..=b'9' | b'_' | b'.' | b'-' | b'~' | b',' | b':' => {
                hash.push(char::from(byte));
            }
            _ => hash += &format!("%{byte:02X}"),
        }
    }
    hash
}

/// The list in an address made by `share_hash`.
pub fn from_hash(hash: &str) -> Option<String> {
    let mut parts = hash.trim_start_matches('#').split('&');
    let list = parts.find_map(|part| part.strip_prefix("list="))?.replace('+', " ");
    let mut bytes = Vec::new();
    let mut rest = list.as_str();
    while let Some(at) = rest.find('%') {
        bytes.extend(rest[..at].bytes());
        let code = rest.get(at + 1..at + 3).and_then(|code| u8::from_str_radix(code, 16).ok());
        bytes.push(code.unwrap_or(b'%'));
        rest = &rest[at + if code.is_some() { 3 } else { 1 }..];
    }
    bytes.extend(rest.bytes());
    Some(String::from_utf8_lossy(&bytes).into_owned())
}
