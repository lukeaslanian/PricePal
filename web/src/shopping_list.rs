//! Shopping lists as plain text, for typing, saving and sharing.
//!
//! Each line is an item: "2 whole milk", "eggs x3" or "1 lb ground beef". What to match goes in
//! square brackets, as in "butter [Kerrygold]", "kale [organic]" or "rice [store brand]". Products
//! picked by hand follow in braces, by store and product number, or a dash for none:
//! "bread {TJ:12345 LD:67890 HM:-}".

use std::collections::BTreeMap;

use crate::basket::Line;
use crate::models::{Product, Store};
use crate::search::{ORGANIC, STORE_BRAND, SearchIndex, asked_size};
use crate::text::{is_digit, split_while};

/// In place of a product number, when a store was left out by hand.
const NONE: &str = "-";

/// An item, with the product number picked at each store.
pub type Item = (Line, BTreeMap<Store, String>);

/// Take bullets, boxes and numbers off the start, as in "- [ ] milk" and "1. milk".
fn without_bullets(mut text: &str) -> &str {
    loop {
        let (number, after) = split_while(text, is_digit);
        let rest = if number.is_empty() {
            let bullets = ["-", "*", "•", "–", "[ ]", "[x]", "[X]", "[]"];
            bullets.iter().find_map(|bullet| text.strip_prefix(bullet))
        } else {
            after.strip_prefix(". ").or_else(|| after.strip_prefix(") "))
        };
        match rest {
            Some(rest) => text = rest.trim_start(),
            None => return text,
        }
    }
}

/// Take what's in brackets off the end of the text.
fn take_end<'a>(text: &mut &'a str, open: char, close: char) -> Option<&'a str> {
    let whole = text.trim_end().strip_suffix(close)?;
    let last = whole.rsplit(close).next()?;
    let (_, inside) = last.split_once(open)?;
    *text = whole.strip_suffix(inside)?.strip_suffix(open)?.trim();
    Some(inside)
}

/// Take a count such as "x3" off the end of the text.
fn take_times<'a>(text: &mut &'a str) -> Option<&'a str> {
    let rest = text.trim_end_matches(is_digit);
    let count = text.strip_prefix(rest)?;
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
    let (count, rest) = split_while(text, is_digit);
    let after = rest.strip_prefix(char::is_whitespace).unwrap_or(rest);
    let after = after.strip_prefix(['x', 'X', '×']).unwrap_or(rest);
    let after = if after.starts_with(char::is_whitespace) { after } else { rest };
    let item = after.trim_start();
    let split = (1..=3).contains(&count.len()) && !item.is_empty() && item.len() < after.len();
    split.then_some((count, item))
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
    while let Some((before, after)) = rest.split_once('%') {
        bytes.extend(before.bytes());
        let code = after.split_at_checked(2);
        let code = code.and_then(|(code, rest)| Some((u8::from_str_radix(code, 16).ok()?, rest)));
        let (byte, left) = code.unwrap_or((b'%', after));
        bytes.push(byte);
        rest = left;
    }
    bytes.extend(rest.bytes());
    Some(String::from_utf8_lossy(&bytes).into_owned())
}
