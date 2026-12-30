//! Shopping lists as plain text, for typing, saving and sharing.
//!
//! Each line is an item: "2 whole milk", "eggs x3" or "1 lb ground beef". What to match goes in
//! square brackets, as in "butter [Kerrygold]", "kale [organic]" or "rice [store brand]". Products
//! picked by hand follow in braces, by store and product number, or a dash for none:
//! "bread {TJ:12345 LD:67890 HM:-}".

use std::collections::BTreeMap;

use crate::basket::Line;
use crate::models::{Product, Store, in_word};
use crate::search::{ORGANIC, STORE_BRAND, SearchIndex, asked_size};

/// In place of a product number, when a store was left out by hand.
const NONE: &str = "-";

/// An item, with the product number picked at each store.
pub type Item = (Line, BTreeMap<Store, String>);

/// Take bullets, boxes and numbers off the start, as in "- [ ] milk" and "1. milk".
fn without_bullets(mut text: &str) -> &str {
    loop {
        let number = text.trim_start_matches(|c: char| c.is_ascii_digit());
        let rest = if number.len() < text.len() {
            number.strip_prefix(". ").or_else(|| number.strip_prefix(") "))
        } else {
            let bullets = ["-", "*", "•", "–", "[ ]", "[x]", "[X]", "[]"];
            bullets.iter().find_map(|bullet| text.strip_prefix(bullet))
        };
        match rest {
            Some(rest) => text = rest.trim_start(),
            None => return text,
        }
    }
}

/// Take what's in brackets off the end of the text.
fn take_end<'a>(text: &mut &'a str, open: char, close: char) -> Option<&'a str> {
    let inside = text.trim_end().strip_suffix(close)?;
    let last = inside.rfind(close).map_or(0, |at| at + 1);
    let start = last + inside[last..].find(open)?;
    *text = text[..start].trim();
    Some(&inside[start + 1..])
}

/// Take a count such as "x3" off the end of the text.
fn take_times<'a>(text: &mut &'a str) -> Option<&'a str> {
    let rest = text.trim_end_matches(|c: char| c.is_ascii_digit());
    let count = &text[rest.len()..];
    let rest = rest.strip_suffix(char::is_whitespace).unwrap_or(rest);
    let rest = rest.strip_suffix(['x', 'X', '×'])?;
    if !(1..=3).contains(&count.len()) || !rest.ends_with(char::is_whitespace) {
        return None;
    }
    *text = rest.trim();
    Some(count)
}

/// Split "2 milk", "2x milk" or "2 x milk" into the count and the rest.
fn split_times(text: &str) -> Option<(&str, &str)> {
    let rest = text.trim_start_matches(|c: char| c.is_ascii_digit());
    let count = &text[..text.len() - rest.len()];
    let after = rest.strip_prefix(char::is_whitespace).unwrap_or(rest);
    let after = after.strip_prefix(['x', 'X', '×']).unwrap_or(rest);
    let after = if after.starts_with(char::is_whitespace) { after } else { rest };
    let item = after.trim_start();
    let split = (1..=3).contains(&count.len()) && !item.is_empty() && item.len() < after.len();
    split.then_some((count, item))
}

fn is_eggs(text: &str) -> bool {
    let last = text.rsplit(|c| !in_word(c)).next().unwrap_or_default();
    last.eq_ignore_ascii_case("egg") || last.eq_ignore_ascii_case("eggs")
}

/// Leave out "dozen", because eggs come by the dozen anyway.
fn without_dozen(text: &str) -> &str {
    let starts = ["dozen ", "a dozen ", "one dozen ", "1 dozen "];
    let known = |start: &&&str| {
        text.get(..start.len()).is_some_and(|found| found.eq_ignore_ascii_case(start))
    };
    starts.iter().find(known).map_or(text, |start| &text[start.len()..])
}

fn parse_item(text: &str) -> Option<Item> {
    let mut text = without_bullets(text.trim()).trim();
    let mut picked = BTreeMap::new();
    for each in take_end(&mut text, '{', '}').unwrap_or_default().split_whitespace() {
        if let Some((code, sku)) = each.split_once(':')
            && let Some(store) = Store::from_code(code)
            && !sku.is_empty()
        {
            picked.insert(store, sku.to_owned());
        }
    }
    let prefer = take_end(&mut text, '[', ']').unwrap_or_default();
    let mut prefer = prefer.split_whitespace().collect::<Vec<_>>().join(" ");
    if [ORGANIC, STORE_BRAND].contains(&prefer.to_lowercase().as_str()) {
        prefer = prefer.to_lowercase();
    }
    let mut quantity: u32 = 1;
    if let Some(times) = take_times(&mut text) {
        quantity = times.parse().ok()?;
    } else if let Some((times, rest)) = split_times(text)
        && asked_size(text).0.is_none()
    {
        text = rest.trim();
        quantity = times.parse().ok()?;
        if is_eggs(text) && quantity >= 6 {
            quantity = quantity.div_ceil(12); // "12 eggs" is one carton.
        }
    }
    if is_eggs(text) {
        text = without_dozen(text);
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
