//! The shopping basket: matched product pairs, totals, saving and exporting.

use std::collections::HashMap;

use serde::{Deserialize, Serialize};

use crate::models::{Product, Store};

/// One thing on the shopping list, with the product chosen at each store.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Line {
    pub label: String,
    pub quantity: u32,
    pub tj: Option<Product>,
    pub wf: Option<Product>,
}

impl Line {
    pub fn product(&self, store: Store) -> Option<&Product> {
        match store {
            Store::TraderJoes => self.tj.as_ref(),
            Store::WholeFoods => self.wf.as_ref(),
        }
    }

    pub fn total(&self, store: Store, prime: bool) -> Option<i64> {
        self.product(store).map(|product| product.price(prime) * i64::from(self.quantity))
    }

    /// Whole Foods minus Trader Joe's, so positive means Trader Joe's is cheaper.
    pub fn difference(&self, prime: bool) -> Option<i64> {
        Some(self.total(Store::WholeFoods, prime)? - self.total(Store::TraderJoes, prime)?)
    }
}

/// Basket totals.
///
/// `tj` and `wf` only count lines found at both stores. Adding a one-store item to a single side
/// would make the other store look cheaper just for not stocking it.
#[derive(Debug, Default, PartialEq, Serialize)]
pub struct Summary {
    pub tj: i64,
    pub wf: i64,
    pub split: i64,
    pub compared: usize,
    pub tj_only: i64,
    pub wf_only: i64,
}

impl Summary {
    pub fn cheaper(&self) -> Option<Store> {
        match self.wf - self.tj {
            0 => None,
            1.. => Some(Store::TraderJoes),
            _ => Some(Store::WholeFoods),
        }
    }
}

/// Saved in the same format as the terminal app's basket.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Basket {
    version: u32,
    pub lines: Vec<Line>,
}

impl Default for Basket {
    fn default() -> Self {
        Self { version: 1, lines: Vec::new() }
    }
}

impl Basket {
    /// Read a saved basket, or return `None` if it isn't one.
    pub fn parse(text: &str) -> Option<Self> {
        let basket: Self = serde_json::from_str(text).ok()?;
        let valid = |line: &Line| line.quantity > 0 && (line.tj.is_some() || line.wf.is_some());
        basket.lines.iter().all(valid).then_some(basket)
    }

    pub fn to_json(&self) -> String {
        serde_json::to_string(self).expect("a basket is always valid JSON")
    }

    pub fn summary(&self, prime: bool) -> Summary {
        let mut summary = Summary::default();
        for line in &self.lines {
            match (line.total(Store::TraderJoes, prime), line.total(Store::WholeFoods, prime)) {
                (Some(tj), Some(wf)) => {
                    summary.tj += tj;
                    summary.wf += wf;
                    summary.split += tj.min(wf);
                    summary.compared += 1;
                }
                (tj, wf) => {
                    summary.tj_only += tj.unwrap_or(0);
                    summary.wf_only += wf.unwrap_or(0);
                }
            }
        }
        summary
    }

    /// Swap in current prices from one store. Returns how many lines it no longer sells.
    pub fn reprice(&mut self, store: Store, products: &[Product]) -> usize {
        let by_sku: HashMap<&str, &Product> = products
            .iter()
            .filter(|product| !product.sku.is_empty())
            .map(|product| (product.sku.as_str(), product))
            .collect();
        let mut missing = 0;
        for line in &mut self.lines {
            let side = match store {
                Store::TraderJoes => &mut line.tj,
                Store::WholeFoods => &mut line.wf,
            };
            if let Some(old) = side {
                match by_sku.get(old.sku.as_str()) {
                    Some(&current) => *old = current.clone(),
                    None => missing += 1,
                }
            }
        }
        missing
    }

    pub fn to_csv(&self, prime: bool) -> String {
        let quote = |text: &str| {
            if text.contains([',', '"', '\n', '\r']) {
                format!("\"{}\"", text.replace('"', "\"\""))
            } else {
                text.to_owned()
            }
        };
        let dollars = |cents: Option<i64>| {
            cents.map_or(String::new(), |cents| format!("{}.{:02}", cents / 100, cents % 100))
        };
        let mut csv =
            "item,quantity,trader_joes,tj_total,whole_foods,wf_total,cheaper\r\n".to_owned();
        for line in &self.lines {
            let mut cells = vec![quote(&line.label), line.quantity.to_string()];
            for store in [Store::TraderJoes, Store::WholeFoods] {
                let product = line.product(store);
                cells.push(product.map_or(String::new(), |product| quote(&product.full_name())));
                cells.push(dollars(line.total(store, prime)));
            }
            cells.push(match line.difference(prime) {
                None => String::new(),
                Some(0) => "same".to_owned(),
                Some(difference) if difference > 0 => Store::TraderJoes.code().to_owned(),
                Some(_) => Store::WholeFoods.code().to_owned(),
            });
            csv += &(cells.join(",") + "\r\n");
        }
        csv
    }
}
