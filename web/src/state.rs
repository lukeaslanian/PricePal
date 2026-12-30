//! The prices, and everything on the page that changes.

use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::sync::Arc;

use futures::future::join_all;
use leptos::prelude::*;
use pricepal_web::basket::{Advice, Basket, Line, Plan};
use pricepal_web::catalog::Catalog;
use pricepal_web::history::History;
use pricepal_web::models::{Product, Store};
use pricepal_web::search::{Row, SearchIndex, line_up};
use pricepal_web::shopping_list;
use serde::de::DeserializeOwned;

use crate::browser;

/// Where a daily job puts new prices. The copy published with the app is only a spare.
const LIVE: &str =
    "https://raw.githubusercontent.com/lukeaslanian/PricePal/master/src/pricepal/data/";
const SPARE: &str = "data/";
const HOME: &str = "https://lukeaslanian.com/pricepal/";
const BASKET_KEY: &str = "pricepal-basket";
const PRIME_KEY: &str = "pricepal-prime";
const HIDDEN_KEY: &str = "pricepal-hidden-stores";
const LISTS_KEY: &str = "pricepal-lists";
const MOST_ROWS: usize = 30;

/// One store's prices, ready to search.
pub struct Shelf {
    pub catalog: Catalog,
    index: SearchIndex,
    /// Notes on what's unusually cheap, by product number.
    bargains: HashMap<String, String>,
}

impl Shelf {
    async fn load(from: &str, store: Store) -> Result<Self, String> {
        let name = store.code().to_lowercase();
        let (prices, history) =
            (format!("{from}{name}.json"), format!("{from}history/{name}.json"));
        let (prices, history) = futures::join!(browser::fetch(&prices), browser::fetch(&history));
        let today = browser::today();
        let catalog = Catalog::parse(&prices?, &today).map_err(|error| error.to_string())?;
        // The app works without the history, so don't mind if it's missing.
        let history: History =
            history.ok().and_then(|text| serde_json::from_str(&text).ok()).unwrap_or_default();
        let bargain =
            |product: &Product| Some((product.sku.clone(), history.bargain(product, &today)?));
        let bargains = catalog.products.iter().filter_map(bargain).collect();
        Ok(Self { index: SearchIndex::new(&catalog.products), catalog, bargains })
    }
}

pub struct Shelves(pub BTreeMap<Store, Shelf>);

impl Shelves {
    pub async fn load() -> Result<Self, String> {
        if !browser::is_local()
            && let Ok(shelves) = Self::load_from(LIVE).await
        {
            return Ok(shelves);
        }
        Self::load_from(SPARE).await
    }

    async fn load_from(from: &str) -> Result<Self, String> {
        let codes = browser::fetch(&format!("{from}stores.json")).await?;
        let codes: Vec<String> = serde_json::from_str(&codes).map_err(|error| error.to_string())?;
        let stores = codes.iter().filter_map(|code| Store::from_code(code));
        let load = async |store| Ok((store, Shelf::load(from, store).await?));
        let shelves: Result<BTreeMap<_, _>, String> =
            join_all(stores.map(load)).await.into_iter().collect();
        shelves.map(Self)
    }

    fn indexes(&self) -> BTreeMap<Store, &SearchIndex> {
        self.0.iter().map(|(store, shelf)| (*store, &shelf.index)).collect()
    }

    pub fn bargain(&self, product: &Product) -> Option<String> {
        self.0.get(&product.store)?.bargains.get(&product.sku).cloned()
    }

    fn find(&self, store: Store, sku: &str) -> Option<Product> {
        let products = &self.0.get(&store)?.catalog.products;
        products.iter().find(|product| product.sku == sku).cloned()
    }

    pub fn line_up(&self, query: &str, stores: &[Store]) -> Vec<Row> {
        let mut indexes = self.indexes();
        indexes.retain(|store, _| stores.contains(store));
        line_up(&indexes, query, "", MOST_ROWS, false)
    }

    /// Products to choose from for a line at one store, most like what the other stores have.
    pub fn choices(&self, line: &Line, store: Store) -> Vec<Product> {
        const MOST: usize = 8;
        let like = line.products.iter().find(|(other, _)| **other != store);
        let index = &self.0[&store].index;
        index.search(&line.label, like.map(|(_, product)| product), MOST, &line.prefer)
    }
}

fn load<T: DeserializeOwned>(key: &str) -> Option<T> {
    serde_json::from_str(&browser::read(key)?).ok()
}

/// Where to shop.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Trip {
    /// The one store where the list costs least.
    Cheapest,
    /// One store, whatever it costs.
    At(Store),
    /// The two or three stores where the list costs least, buying each thing at the cheapest.
    Two,
    Three,
}

/// What just happened, and whether to offer to undo it.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Notice {
    pub text: String,
    pub undo: bool,
}

#[derive(Clone, Copy)]
pub struct State {
    pub shelves: StoredValue<Arc<Shelves>>,
    pub query: RwSignal<String>,
    pub prime: RwSignal<bool>,
    /// Stores the user doesn't shop at.
    pub hidden: RwSignal<BTreeSet<Store>>,
    /// The stores the user does shop at.
    pub stores: Memo<Vec<Store>>,
    pub trip: RwSignal<Trip>,
    pub basket: RwSignal<Basket>,
    pub undo: RwSignal<Vec<Basket>>,
    pub advice: Memo<Advice>,
    pub plan: Memo<Option<Plan>>,
    /// Saved shopping lists, by name.
    pub lists: RwSignal<BTreeMap<String, String>>,
    /// The line being changed.
    pub changing: RwSignal<Option<usize>>,
    /// The line whose prices at every store are showing.
    pub open: RwSignal<Option<usize>>,
    /// Whether the list is being written as text.
    pub writing: RwSignal<bool>,
    pub notice: RwSignal<Notice>,
    /// Whether the last line was just added, so the receipt can print it.
    pub printing: RwSignal<bool>,
}

impl State {
    pub fn restore(shelves: Shelves) -> Self {
        let known: Vec<Store> = shelves.0.keys().copied().collect();
        let prime = RwSignal::new(load(PRIME_KEY).unwrap_or(false));
        let hidden = RwSignal::new(load::<BTreeSet<Store>>(HIDDEN_KEY).unwrap_or_default());
        let trip = RwSignal::new(Trip::Cheapest);
        let basket = RwSignal::new(Basket::default());
        let stores = Memo::new(move |_| {
            let shown = known.iter().filter(|store| !hidden.read().contains(store));
            shown.copied().collect::<Vec<_>>()
        });
        let advice = Memo::new(move |_| {
            let Advice { singles, pair, trio } = basket.read().advice(&stores.read(), prime.get());
            // Another stop has to be worth it: a lower total, or more of the list.
            let rank = |plan: &Plan| (plan.missing, plan.cents);
            let beats =
                |plan: &Plan, best: Option<&Plan>| best.is_none_or(|best| rank(plan) < rank(best));
            let pair = pair.filter(|pair| beats(pair, singles.first()));
            let trio = trio.filter(|trio| beats(trio, pair.as_ref().or(singles.first())));
            Advice { singles, pair, trio }
        });
        let plan = Memo::new(move |_| {
            let Advice { mut singles, pair, trio } = advice.get();
            let wanted = match trip.get() {
                Trip::Cheapest => None,
                Trip::At(store) => singles.iter().find(|plan| plan.stores == [store]).cloned(),
                Trip::Two => pair,
                Trip::Three => trio.or(pair),
            };
            wanted.or_else(|| (!singles.is_empty()).then(|| singles.remove(0)))
        });
        let state = Self {
            shelves: StoredValue::new(Arc::new(shelves)),
            query: RwSignal::default(),
            prime,
            hidden,
            stores,
            trip,
            basket,
            undo: RwSignal::default(),
            advice,
            plan,
            lists: RwSignal::new(load(LISTS_KEY).unwrap_or_default()),
            changing: RwSignal::default(),
            open: RwSignal::default(),
            writing: RwSignal::new(false),
            notice: RwSignal::default(),
            printing: RwSignal::new(false),
        };
        state.restore_basket();
        state.open_shared();
        state.keep_saved();
        state
    }

    fn restore_basket(&self) {
        let Some(saved) = browser::read(BASKET_KEY) else { return };
        let Some(mut basket) = Basket::parse(&saved) else {
            browser::write("pricepal-basket-unreadable", &saved);
            self.tell("Your saved list couldn't be read, so this is a new one.");
            return;
        };
        let mut gone = 0;
        for (store, shelf) in &self.shelves.read_value().0 {
            // Baskets from before a store was added don't have its products yet.
            gone += basket.reprice(*store, &shelf.catalog.products);
        }
        let stores: BTreeSet<Store> =
            basket.lines.iter().flat_map(|line| line.products.keys()).copied().collect();
        if self.shelves.read_value().0.keys().any(|store| !stores.contains(store)) {
            basket.lines.iter_mut().for_each(|line| self.find(line));
        }
        if gone > 0 {
            self.tell(format!("Products no longer listed, so keeping their old price: {gone}"));
        }
        self.basket.set(basket);
    }

    /// Save every change for next time.
    fn keep_saved(self) {
        fn save<T: serde::Serialize>(key: &str, value: &T) {
            browser::write(key, &serde_json::to_string(value).unwrap_or_default());
        }
        Effect::new(move || {
            if !browser::write(BASKET_KEY, &self.basket.read().to_json()) {
                self.tell("This browser won't save your list for next time.");
            }
        });
        Effect::new(move || save(PRIME_KEY, &self.prime.get()));
        Effect::new(move || save(HIDDEN_KEY, &*self.hidden.read()));
        Effect::new(move || save(LISTS_KEY, &*self.lists.read()));
    }

    pub fn tell(&self, text: impl Into<String>) {
        self.notice.set(Notice { text: text.into(), undo: false });
    }

    /// Say what changed in the basket, and offer to undo it.
    fn tell_change(&self, text: impl Into<String>) {
        self.notice.set(Notice { text: text.into(), undo: true });
    }

    pub fn search(&self, query: String) {
        self.notice.set(Notice::default());
        self.query.set(query);
    }

    /// Match a line's products at every store.
    fn find(&self, line: &mut Line) {
        line.find(&self.shelves.read_value().indexes());
    }

    /// Match one thing at every store, without adding it to the basket.
    pub fn look_up(&self, label: &str) -> Line {
        let mut line = Line::new(label);
        self.find(&mut line);
        line
    }

    pub fn change_basket(&self, change: impl FnOnce(&mut Basket)) {
        let before = self.basket.get_untracked();
        let mut after = before.clone();
        change(&mut after);
        if after != before {
            // Lines may have moved, so whichever was open may not be the same one.
            if after.lines.len() < before.lines.len() {
                self.open.set(None);
            }
            self.undo.update(|undo| undo.push(before));
            self.printing.set(false);
            self.basket.set(after);
            self.notice.set(Notice::default());
        }
    }

    pub fn change_line(&self, index: usize, change: impl FnOnce(&mut Line)) {
        self.change_basket(|basket| {
            if let Some(line) = basket.lines.get_mut(index) {
                change(line);
            }
        });
    }

    pub fn undo(&self) {
        if let Some(before) = self.undo.try_update(Vec::pop).flatten() {
            self.open.set(None);
            self.printing.set(false);
            self.basket.set(before);
            self.notice.set(Notice::default());
        }
    }

    /// Print a new line on the receipt.
    pub fn print(&self, line: Line) {
        self.change_basket(|basket| basket.lines.push(line));
        self.printing.set(true);
    }

    /// Where something with this name is in the basket.
    pub fn place(&self, name: &str) -> Option<usize> {
        // Things sold by weight keep their count, as in "6 bananas".
        let count = |letter: char| letter.is_ascii_digit() || letter == ' ';
        let lines = &self.basket.read().lines;
        lines
            .iter()
            .position(|line| line.label.trim_start_matches(count).eq_ignore_ascii_case(name))
    }

    pub fn remove(&self, index: usize) {
        let label = self.basket.read_untracked().lines.get(index).map(|line| line.label.clone());
        if let Some(label) = label {
            self.change_basket(|basket| {
                basket.lines.remove(index);
            });
            self.tell_change(format!("Removed {label}"));
        }
    }

    pub fn start_over(&self) {
        self.change_basket(|basket| basket.lines.clear());
        self.trip.set(Trip::Cheapest);
        self.tell_change("Cleared your list");
    }

    /// Add a row of search results to the basket.
    pub fn add(&self, row: Row) {
        let label = self.query.get_untracked().trim().to_owned();
        let shelves = self.shelves.read_value();
        let mut line = Line::from_row(&label, row, &shelves.indexes());
        // The row only has the stores that are shown, so match the others too.
        line.picked.retain(|store| self.stores.read_untracked().contains(store));
        self.find(&mut line);
        self.print(line);
        self.search(String::new());
        self.tell_change(format!("Added {label}"));
        if browser::has_mouse() {
            browser::focus("#search");
        }
    }

    /// Match a different version of a line's product: organic, a brand and so on.
    pub fn prefer(&self, index: usize, prefer: String) {
        self.change_line(index, |line| {
            if line.prefer != prefer {
                // This replaces what was picked under the old preference.
                line.picked.clear();
                line.prefer = prefer;
                self.find(line);
            }
        });
    }

    /// Pick a product by hand, or no product at that store.
    pub fn pick(&self, index: usize, store: Store, product: Option<Product>) {
        self.change_line(index, |line| {
            line.picked.insert(store);
            match product {
                Some(product) => line.products.insert(store, product),
                None => line.products.remove(&store),
            };
        });
    }

    /// Replace the basket with a list. Lines already in the basket keep the products they have.
    pub fn use_list(&self, text: &str) {
        self.change_basket(|basket| {
            let mut old = std::mem::take(&mut basket.lines);
            self.write_in(basket, &mut old, text);
        });
        self.open.set(None);
    }

    /// Add a list to the end of the basket.
    pub fn add_list(&self, text: &str) {
        let before = self.basket.read_untracked().lines.len();
        self.change_basket(|basket| self.write_in(basket, &mut Vec::new(), text));
        let added = self.basket.read_untracked().lines.len() - before;
        self.search(String::new());
        self.tell_change(format!("Added {}", things(added)));
    }

    fn write_in(&self, basket: &mut Basket, old: &mut Vec<Line>, text: &str) {
        let shelves = self.shelves.read_value();
        basket.lines.extend(shopping_list::parse(text).into_iter().map(|(line, picked)| {
            let same = |old: &Line| old.label == line.label && old.prefer == line.prefer;
            match old.iter().position(same).filter(|_| picked.is_empty()) {
                Some(at) => Line { quantity: line.quantity, ..old.remove(at) },
                None => shopping_list::to_line((line, picked), &shelves.indexes(), |store, sku| {
                    shelves.find(store, sku)
                }),
            }
        }));
    }

    /// The basket as a list to edit, without the products picked by hand.
    pub fn list_text(&self) -> String {
        let mut lines = self.basket.get().lines;
        lines.iter_mut().for_each(|line| line.picked.clear());
        shopping_list::write(&lines)
    }

    /// Open the list in the page's address, if there is one.
    pub fn open_shared(&self) {
        if let Some(list) = shopping_list::from_hash(&browser::take_hash()) {
            self.use_list(&list);
            self.tell_change("Opened a shared list");
        }
    }

    pub fn share_link(&self) -> String {
        let home = if browser::is_local() { HOME.to_owned() } else { browser::address() };
        home + &shopping_list::share_hash(&self.basket.read().lines)
    }

    pub fn has_plan(&self) -> bool {
        self.plan.read().is_some()
    }

    pub fn why_no_plan(&self) -> &'static str {
        match self.stores.read().is_empty() {
            true => "Choose a store to compare",
            false => "None of your stores has this",
        }
    }

    /// What following the plan saves over the dearest store with as much of the list.
    pub fn saved(&self) -> i64 {
        let Some(plan) = self.plan.get() else { return 0 };
        let advice = self.advice.read();
        let as_full = advice.singles.iter().filter(|single| single.missing == plan.missing);
        as_full.map(|single| single.cents - plan.cents).max().unwrap_or(0).max(0)
    }

    pub fn export(&self) {
        let stores = self.stores.get_untracked();
        let csv = self.basket.read_untracked().to_csv(&stores, self.prime.get_untracked());
        let name = format!("pricepal-basket-{}.csv", browser::today());
        if browser::download(&name, &csv).is_err() {
            self.tell("Couldn't export the list.");
        }
    }
}

/// The class that gives something a store's colors.
pub fn store_class(store: Store) -> &'static str {
    match store {
        Store::TraderJoes => "tj",
        Store::WholeFoods => "wf",
        Store::Lidl => "ld",
        Store::Wegmans => "wg",
        Store::HarrisTeeter => "ht",
        Store::HMart => "hm",
    }
}

/// Write store names as a list: "Lidl, Wegmans and H Mart".
pub fn names(stores: &[Store]) -> String {
    let names: Vec<&str> = stores.iter().map(|store| store.name()).collect();
    match names.split_last() {
        Some((last, rest)) if !rest.is_empty() => format!("{} and {last}", rest.join(", ")),
        _ => names.concat(),
    }
}

/// Count things: "1 item", "2 items".
pub fn things(count: usize) -> String {
    format!("{count} item{}", if count == 1 { "" } else { "s" })
}

/// Shorten a date like 2026-12-29 to Dec 29.
pub fn short_date(date: &str) -> String {
    const MONTHS: [&str; 12] =
        ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
    let mut parts = date.split('-').skip(1).filter_map(|part| part.parse::<usize>().ok());
    match (parts.next().and_then(|month| MONTHS.get(month.wrapping_sub(1))), parts.next()) {
        (Some(month), Some(day)) => format!("{month}\u{a0}{day}"),
        _ => date.to_owned(),
    }
}
