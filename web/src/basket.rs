//! The shopping basket: matching products at every store, totals, saving and exporting.

use std::collections::{BTreeMap, BTreeSet};

use serde::{Deserialize, Serialize};

use crate::models::{Product, Store, dollars};
use crate::search::{Row, SearchIndex, asked_size, comparable, line_up};
use crate::sizes::{Amount, packs_for, usual_amount};

/// One thing on the shopping list, with its match at each store that sells it.
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct Line {
    pub label: String,
    pub quantity: u32,
    /// Which version to match: any, "store brand", "organic" or a brand's name.
    pub prefer: String,
    /// Stores where the product, or having none, was picked by hand. Matching leaves these alone.
    pub picked: BTreeSet<Store>,
    pub products: Row,
}

impl Line {
    pub fn new(label: &str) -> Self {
        Self { label: label.to_owned(), quantity: 1, ..Self::default() }
    }

    /// Make a line from a row of search results.
    ///
    /// Only what matching would have chosen differently counts as picked by hand, which keeps
    /// shared lists short.
    pub fn from_row(label: &str, row: Row, indexes: &BTreeMap<Store, &SearchIndex>) -> Self {
        let mut usual = Self::new(label);
        usual.find(indexes);
        let differs = |store: &&Store| row.get(store) != usual.products.get(store);
        let picked = indexes.keys().filter(differs).copied().collect();
        Self { picked, products: row, ..Self::new(label) }
    }

    /// Choose the likeliest product at each store, keeping what was picked by hand.
    pub fn find(&mut self, indexes: &BTreeMap<Store, &SearchIndex>) {
        let mut chosen =
            line_up(indexes, &self.label, &self.prefer, 1, true).pop().unwrap_or_default();
        for store in &self.picked {
            match self.products.remove(store) {
                Some(product) => chosen.insert(*store, product),
                None => chosen.remove(store),
            };
        }
        self.products = chosen;
    }

    /// How many packages to buy at each store, to get about the same amount everywhere.
    ///
    /// That amount is what the label says, or else the size that suits every store. That way a
    /// store isn't dearer just because it only sells avocados in fours.
    fn packs_by_store(&self) -> BTreeMap<Store, i64> {
        let sizes: Vec<(Store, Option<Amount>)> =
            self.products.iter().map(|(store, product)| (*store, comparable(product))).collect();
        let wanted = asked_size(&self.label).0.or_else(|| {
            let known: Vec<Amount> = sizes.iter().filter_map(|(_, size)| *size).collect();
            usual_amount(&known)
        });
        let packs = |size| match (wanted, size) {
            (Some((wanted, unit)), Some((each, sold))) if unit == sold => packs_for(wanted, each),
            _ => 1,
        };
        sizes.into_iter().map(|(store, size)| (store, i64::from(packs(size)))).collect()
    }

    /// How many packages make up about the same amount as at the other stores.
    pub fn packs(&self, store: Store) -> i64 {
        self.packs_by_store().get(&store).copied().unwrap_or(1)
    }

    /// What it costs at each store that sells it.
    pub fn totals(&self, prime: bool) -> BTreeMap<Store, i64> {
        let total = |((store, packs), product): ((Store, i64), &Product)| {
            let many = packs.saturating_mul(i64::from(self.quantity));
            (store, product.price(prime).saturating_mul(many))
        };
        self.packs_by_store().into_iter().zip(self.products.values()).map(total).collect()
    }

    pub fn total(&self, store: Store, prime: bool) -> Option<i64> {
        self.totals(prime).get(&store).copied()
    }

    /// The lowest total among some stores, and where it is.
    pub fn cheapest(&self, stores: &[Store], prime: bool) -> Option<(i64, Store)> {
        cheapest(&self.totals(prime), stores)
    }
}

fn cheapest(totals: &BTreeMap<Store, i64>, stores: &[Store]) -> Option<(i64, Store)> {
    let totals = stores.iter().filter_map(|store| Some((*totals.get(store)?, *store)));
    totals.min_by_key(|(total, _)| *total)
}

/// Price a set of stores, or return `None` if one of them has nothing cheapest. `lines` holds what
/// each line costs at each store.
fn plan(lines: &[BTreeMap<Store, i64>], stores: &[Store]) -> Option<Plan> {
    let found: Vec<(i64, Store)> =
        lines.iter().filter_map(|totals| cheapest(totals, stores)).collect();
    stores.iter().all(|store| found.iter().any(|(_, at)| at == store)).then(|| Plan {
        stores: stores.to_vec(),
        cents: found.iter().fold(0, |sum: i64, (cents, _)| sum.saturating_add(*cents)),
        missing: lines.len().saturating_sub(found.len()),
    })
}

/// Buying a basket at one or more stores, each item where it costs less.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Plan {
    pub stores: Vec<Store>,
    pub cents: i64,
    /// Items that none of these stores sell.
    pub missing: usize,
}

impl Plan {
    /// Having more of the list comes before costing less.
    fn order(&self) -> (usize, i64) {
        (self.missing, self.cents)
    }
}

#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize)]
pub struct Advice {
    /// Every store on its own, best first.
    pub singles: Vec<Plan>,
    /// The best two stores, if the list costs less there than at any one.
    pub pair: Option<Plan>,
    /// The same for three.
    pub trio: Option<Plan>,
}

/// Saved in the same format as the terminal app's basket.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Basket {
    version: u32,
    pub lines: Vec<Line>,
}

impl Default for Basket {
    fn default() -> Self {
        Self { version: 2, lines: Vec::new() }
    }
}

/// How baskets were saved when there were only two stores, both picked by hand.
#[derive(Deserialize)]
struct OldLine {
    label: String,
    quantity: u32,
    tj: Option<Product>,
    wf: Option<Product>,
}

impl From<OldLine> for Line {
    fn from(old: OldLine) -> Self {
        let products: Row =
            old.tj.into_iter().chain(old.wf).map(|product| (product.store, product)).collect();
        let picked = products.keys().copied().collect();
        Self { quantity: old.quantity, picked, products, ..Self::new(&old.label) }
    }
}

#[derive(Deserialize)]
struct Saved<T> {
    version: u32,
    lines: Vec<T>,
}

impl Basket {
    pub fn new(lines: Vec<Line>) -> Self {
        Self { lines, ..Self::default() }
    }

    /// Read a saved basket, or return `None` if it isn't one.
    pub fn parse(text: &str) -> Option<Self> {
        let lines = if let Ok(saved) = serde_json::from_str::<Saved<Line>>(text) {
            (saved.version == 2).then_some(saved.lines)?
        } else {
            let saved: Saved<OldLine> = serde_json::from_str(text).ok()?;
            (saved.version == 1).then_some(saved.lines)?.into_iter().map(Line::from).collect()
        };
        lines.iter().all(|line| line.quantity > 0).then(|| Self::new(lines))
    }

    /// Write the basket the way `parse` reads it.
    pub fn to_json(&self) -> Result<String, serde_json::Error> {
        serde_json::to_string(self)
    }

    fn totals(&self, prime: bool) -> Vec<BTreeMap<Store, i64>> {
        self.lines.iter().map(|line| line.totals(prime)).collect()
    }

    /// Price a set of stores, or return `None` if one of them has nothing cheapest.
    pub fn plan(&self, stores: &[Store], prime: bool) -> Option<Plan> {
        plan(&self.totals(prime), stores)
    }

    /// Find the cheapest store, pair and trio.
    ///
    /// A plan that has more of the list always beats a cheaper one that has less.
    pub fn advice(&self, stores: &[Store], prime: bool) -> Advice {
        let lines = self.totals(prime);
        let rank = |choices: Vec<Vec<Store>>| {
            let mut plans: Vec<Plan> =
                choices.iter().filter_map(|choice| plan(&lines, choice)).collect();
            plans.sort_by_key(Plan::order);
            plans
        };
        let (mut singles, mut pairs, mut trios) = (Vec::new(), Vec::new(), Vec::new());
        for (n, &a) in stores.iter().enumerate() {
            singles.push(vec![a]);
            for (m, &b) in stores.iter().enumerate().skip(n + 1) {
                pairs.push(vec![a, b]);
                trios.extend(stores.iter().skip(m + 1).map(|&c| vec![a, b, c]));
            }
        }
        // The best of some plans, if it beats one with fewer stops.
        let better = |choices, fewer: Option<&Plan>| {
            let best = rank(choices).into_iter().next();
            best.filter(|best| fewer.is_none_or(|fewer| best.order() < fewer.order()))
        };
        let singles = rank(singles);
        let pair = better(pairs, singles.first());
        let trio = better(trios, pair.as_ref().or(singles.first()));
        Advice { singles, pair, trio }
    }

    /// Swap in current prices, and match again whatever a store no longer lists.
    ///
    /// Returns what was picked by hand and is gone, each with what took its place.
    pub fn refresh(
        &mut self,
        indexes: &BTreeMap<Store, &SearchIndex>,
    ) -> Vec<(Product, Option<Product>)> {
        let mut gone = vec![];
        for line in &mut self.lines {
            let mut lost = vec![];
            for (store, product) in &mut line.products {
                let Some(index) = indexes.get(store) else { continue };
                let same = |now: &&Product| !now.sku.is_empty() && now.sku == product.sku;
                match index.products.iter().find(same) {
                    Some(now) => *product = now.clone(),
                    None => lost.push(*store),
                }
            }
            if lost.is_empty() {
                continue;
            }
            let mut usual = Line { prefer: line.prefer.clone(), ..Line::new(&line.label) };
            usual.find(indexes);
            for store in lost {
                let old = line.products.remove(&store);
                let mut new = usual.products.remove(&store);
                if let Some(old) = old.filter(|_| line.picked.contains(&store)) {
                    new = indexes.get(&store).and_then(|index| {
                        index.search(&line.label, Some(&old), 1, &line.prefer).pop()
                    });
                    gone.push((old, new.clone()));
                }
                match new {
                    Some(new) => drop(line.products.insert(store, new)),
                    None => drop(line.picked.remove(&store)),
                }
            }
        }
        gone
    }

    pub fn to_csv(&self, stores: &[Store], prime: bool) -> String {
        let quote = |text: &str| {
            if text.contains([',', '"', '\n', '\r']) {
                format!("\"{}\"", text.replace('"', "\"\""))
            } else {
                text.to_owned()
            }
        };
        let mut header = vec!["item".to_owned(), "quantity".to_owned()];
        for store in stores {
            let (name, code) = (store.name(), store.code());
            header.extend([name.to_owned(), format!("{name} packs"), format!("{code} total")]);
        }
        header.push("cheapest".to_owned());
        let mut rows = vec![header];
        for line in &self.lines {
            let mut row = vec![quote(&line.label), line.quantity.to_string()];
            for &store in stores {
                row.extend(match (line.products.get(&store), line.total(store, prime)) {
                    (Some(product), Some(total)) => [
                        quote(&product.full_name()),
                        line.packs(store).saturating_mul(i64::from(line.quantity)).to_string(),
                        dollars(total),
                    ],
                    _ => Default::default(),
                });
            }
            let cheapest = line.cheapest(stores, prime);
            row.push(cheapest.map_or(String::new(), |(_, store)| store.name().to_owned()));
            rows.push(row);
        }
        rows.into_iter().map(|row| row.join(",") + "\r\n").collect()
    }
}
