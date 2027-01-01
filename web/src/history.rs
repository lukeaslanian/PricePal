//! Price history, to tell when something is unusually cheap.

use std::collections::HashMap;

use serde::Deserialize;

use crate::models::{Product, money};

const WINDOW: i64 = 180; // Days that count towards the usual price.
const ENOUGH: i64 = 14; // Days of tracking before calling anything unusual.
const CHEAP: i64 = 90; // Percent of the usual price.

/// Products whose price has changed since tracking began, each with its price on that first day and
/// every change after it.
#[derive(Clone, Debug, Default, Deserialize)]
pub struct History {
    pub prices: HashMap<String, Vec<(String, i64)>>,
}

/// Count days in a way that makes dates easy to subtract.
fn day_number(date: &str) -> Option<i64> {
    let mut parts = date.split('-').map(|part| part.parse::<u16>().ok().map(i64::from));
    let (year, month, day) = (parts.next()??, parts.next()??, parts.next()??);
    // Start years in March, so that the leap day comes last.
    let (year, month) = if month > 2 { (year, month - 3) } else { (year - 1, month + 9) };
    Some(year * 365 + year / 4 - year / 100 + year / 400 + (month * 153 + 2) / 5 + day)
}

impl History {
    /// The middle price over the last months, or `None` if it's too soon to say.
    pub fn usual(&self, product: &Product, today: &str) -> Option<i64> {
        let changes = self.prices.get(&product.sku)?;
        let today = day_number(today)?;
        let mut spans = Vec::new();
        let mut end = today + 1;
        for (day, cents) in changes.iter().rev() {
            let start = day_number(day)?;
            let days = end - start.max(today - WINDOW);
            if days > 0 {
                spans.push((*cents, days));
            }
            end = start;
        }
        let total: i64 = spans.iter().map(|(_, days)| days).sum();
        if total < ENOUGH {
            return None;
        }
        spans.sort_unstable();
        let mut passed = 0;
        spans.into_iter().find_map(|(cents, days)| {
            passed += days;
            (passed * 2 >= total).then_some(cents)
        })
    }

    /// Say so if a price is well below usual, as in "25% below its usual $3.99".
    pub fn bargain(&self, product: &Product, today: &str) -> Option<String> {
        let usual = self.usual(product, today).filter(|usual| *usual > 0)?;
        let cheap = product.cents.saturating_mul(100) <= usual.saturating_mul(CHEAP);
        let percent = usual.saturating_sub(product.cents).saturating_mul(100) / usual;
        cheap.then(|| format!("{percent}% below its usual {}", money(usual)))
    }
}
