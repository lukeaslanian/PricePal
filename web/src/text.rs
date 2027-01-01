//! Taking text apart. None of this can cut a letter in two, which would stop the app.

use std::borrow::Cow;

/// Split text where it stops being like something, such as after the digits it starts with.
pub fn split_while(text: &str, like: impl Fn(char) -> bool) -> (&str, &str) {
    let end = text.find(|c| !like(c)).unwrap_or(text.len());
    text.split_at_checked(end).unwrap_or((text, ""))
}

pub fn is_digit(c: char) -> bool {
    c.is_ascii_digit()
}

/// Whether a letter or digit would join onto this to make one word.
pub fn in_word(c: char) -> bool {
    c.is_alphanumeric() || c == '_'
}

/// Put text in lower case, without copying it if it is already.
pub fn lower(text: &str) -> Cow<'_, str> {
    if text.bytes().all(|byte| byte.is_ascii() && !byte.is_ascii_uppercase()) {
        text.into()
    } else {
        text.to_lowercase().into()
    }
}
