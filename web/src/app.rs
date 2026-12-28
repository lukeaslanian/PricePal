use std::sync::Arc;

use leptos::ev::{KeyboardEvent, SubmitEvent};
use leptos::prelude::*;
use leptos::task::spawn_local;
use pricepal_web::basket::{Basket, Line};
use pricepal_web::catalog::Catalog;
use pricepal_web::models::{Product, Store, money};
use pricepal_web::search::SearchIndex;
use wasm_bindgen::JsCast;
use web_sys::HtmlElement;

use crate::browser;

const STORES: [Store; 2] = [Store::TraderJoes, Store::WholeFoods];
const BASKET_KEY: &str = "pricepal-basket";
const PRIME_KEY: &str = "pricepal-prime";
const MOST_RESULTS: usize = 50;
/// Staples that both stores sell in similar packages.
const EXAMPLE: [&str; 7] = [
    "peanut butter",
    "large eggs",
    "organic hummus",
    "black beans",
    "sharp cheddar",
    "baby spinach",
    "marinara sauce",
];

/// One store's prices, ready to search.
struct Shelf {
    catalog: Catalog,
    index: SearchIndex,
}

impl Shelf {
    async fn load(store: Store) -> Result<Self, String> {
        let text = browser::fetch(&format!("{}.json", store.code().to_lowercase())).await?;
        let catalog =
            Catalog::parse(&text, &browser::today()).map_err(|error| error.to_string())?;
        let index = SearchIndex::new(&catalog.products);
        Ok(Self { catalog, index })
    }
}

struct Shelves {
    tj: Shelf,
    wf: Shelf,
}

impl Shelves {
    /// Fill a basket with each example item's best match at both stores.
    fn example(&self) -> Vec<Line> {
        let line = |label: &&str| {
            let tj = self.tj.index.search(label, None, 1).pop()?;
            let wf = self.wf.index.search(label, Some(&tj), 1).pop()?;
            Some(Line { label: (*label).to_owned(), quantity: 1, tj: Some(tj), wf: Some(wf) })
        };
        EXAMPLE.iter().filter_map(line).collect()
    }

    fn get(&self, store: Store) -> &Shelf {
        match store {
            Store::TraderJoes => &self.tj,
            Store::WholeFoods => &self.wf,
        }
    }
}

/// Everything on the page that changes.
#[derive(Clone, Copy)]
struct State {
    query: RwSignal<String>,
    tj_pick: RwSignal<Option<Product>>,
    wf_pick: RwSignal<Option<Product>>,
    /// Phones only have room for one store at a time.
    showing: RwSignal<Store>,
    prime: RwSignal<bool>,
    basket: RwSignal<Basket>,
    undo: RwSignal<Vec<Basket>>,
    notice: RwSignal<String>,
    /// Whether the last line was just added, so the receipt can print it.
    printing: RwSignal<bool>,
}

impl State {
    fn restore(shelves: &Shelves) -> Self {
        let mut notice = String::new();
        let mut basket = Basket::default();
        if let Some(saved) = browser::read(BASKET_KEY) {
            if let Some(found) = Basket::parse(&saved) {
                basket = found;
            } else {
                browser::write("pricepal-basket-unreadable", &saved);
                notice = "Your saved basket couldn't be read, so this is a new one.".to_owned();
            }
        }
        let gone: usize = STORES
            .into_iter()
            .map(|store| basket.reprice(store, &shelves.get(store).catalog.products))
            .sum();
        if gone > 0 {
            notice =
                format!("Basket products no longer listed, so keeping their old price: {gone}");
        }
        Self {
            query: RwSignal::new(String::new()),
            tj_pick: RwSignal::new(None),
            wf_pick: RwSignal::new(None),
            showing: RwSignal::new(Store::TraderJoes),
            prime: RwSignal::new(browser::read(PRIME_KEY).as_deref() == Some("true")),
            basket: RwSignal::new(basket),
            undo: RwSignal::new(Vec::new()),
            notice: RwSignal::new(notice),
            printing: RwSignal::new(false),
        }
    }

    fn pick(&self, store: Store) -> RwSignal<Option<Product>> {
        match store {
            Store::TraderJoes => self.tj_pick,
            Store::WholeFoods => self.wf_pick,
        }
    }

    fn search(&self, query: String) {
        self.tj_pick.set(None);
        self.wf_pick.set(None);
        self.showing.set(Store::TraderJoes);
        self.notice.set(String::new());
        self.query.set(query);
    }

    /// Choose a product, or put it back if it was already chosen.
    fn toggle(&self, product: Product) {
        let store = product.store;
        let pick = self.pick(store);
        if pick.with_untracked(|picked| picked.as_ref() == Some(&product)) {
            pick.set(None);
            return;
        }
        pick.set(Some(product));
        let next = match store {
            Store::TraderJoes if self.wf_pick.with_untracked(Option::is_none) => {
                self.showing.set(Store::WholeFoods);
                "#wf-results button"
            }
            _ => "#add",
        };
        // Wait for the other store's list to be put in its new order.
        request_animation_frame(move || {
            let _ = browser::focus(next) || browser::focus("#add");
        });
    }

    fn add(&self) {
        let (tj, wf) = (self.tj_pick.get_untracked(), self.wf_pick.get_untracked());
        if tj.is_none() && wf.is_none() {
            return;
        }
        let label = self.query.get_untracked().trim().to_owned();
        let notice = format!("Added {label}");
        self.change_basket(|basket| basket.lines.push(Line { label, quantity: 1, tj, wf }));
        self.printing.set(true);
        self.search(String::new());
        self.notice.set(notice);
        if browser::has_mouse() {
            browser::focus("#search");
        }
    }

    fn change_basket(&self, change: impl FnOnce(&mut Basket)) {
        let before = self.basket.get_untracked();
        let mut after = before.clone();
        change(&mut after);
        if after != before {
            self.undo.update(|undo| undo.push(before));
            self.printing.set(false);
            self.basket.set(after);
            self.notice.set(String::new());
        }
    }

    fn undo(&self) {
        if let Some(before) = self.undo.try_update(Vec::pop).flatten() {
            self.printing.set(false);
            self.basket.set(before);
            self.notice.set(String::new());
        }
    }

    fn export(&self) {
        let csv = self.basket.with_untracked(|basket| basket.to_csv(self.prime.get_untracked()));
        let name = format!("pricepal-basket-{}.csv", browser::today());
        if browser::download(&name, &csv).is_err() {
            self.notice.set("Couldn't export the basket.".to_owned());
        }
    }
}

#[component]
pub fn App() -> impl IntoView {
    let shelves = RwSignal::new(None::<Result<Arc<Shelves>, String>>);
    spawn_local(async move {
        let loaded = async {
            let (tj, wf) = futures::join!(Shelf::load(STORES[0]), Shelf::load(STORES[1]));
            Ok(Arc::new(Shelves { tj: tj?, wf: wf? }))
        };
        shelves.set(Some(loaded.await));
    });
    move || match shelves.get() {
        None => view! { <p class="status">"Loading prices…"</p> }.into_any(),
        Some(Err(error)) => {
            view! { <p class="status">"Couldn't load the prices. " {error}</p> }.into_any()
        }
        Some(Ok(shelves)) => view! { <Shop shelves /> }.into_any(),
    }
}

#[component]
fn Shop(shelves: Arc<Shelves>) -> impl IntoView {
    let state = State::restore(&shelves);
    Effect::new(move || {
        let saved = state.basket.with(|basket| browser::write(BASKET_KEY, &basket.to_json()));
        browser::write(PRIME_KEY, &state.prime.get().to_string());
        if !saved {
            state.notice.set("This browser won't save your basket for next time.".to_owned());
        }
    });

    let search_first = move |event: SubmitEvent| {
        event.prevent_default();
        let _ = browser::focus("#tj-results button") || browser::focus("#wf-results button");
    };
    let escape = move |event: KeyboardEvent| {
        if event.key() == "Escape" {
            state.search(String::new());
            browser::focus("#search");
        }
    };
    let searching = move || state.query.with(|query| !query.trim().is_empty());
    let filled = move || state.basket.with(|basket| !basket.lines.is_empty());
    let receipt = shelves.clone();

    view! {
        <div class="page" class:searching=searching class:filled=filled on:keydown=escape>
            <header>
                <h1>"PricePal"</h1>
                <label class="prime">
                    <input
                        type="checkbox"
                        prop:checked=state.prime
                        on:change=move |event| state.prime.set(event_target_checked(&event))
                    />
                    "Prime prices"
                </label>
            </header>
            <form role="search" on:submit=search_first>
                <label for="search">"What are you shopping for?"</label>
                <input
                    id="search"
                    type="search"
                    placeholder="Try carrots"
                    autocomplete="off"
                    autofocus=true
                    prop:value=state.query
                    on:input=move |event| state.search(event_target_value(&event))
                />
                <p class="notice" role="status">
                    {state.notice}
                </p>
            </form>
            <main>
                <Show when=searching>
                    <div class="tabs">
                        {STORES
                            .map(|store| {
                                view! {
                                    <button
                                        type="button"
                                        aria-pressed=move || {
                                            (state.showing.get() == store).to_string()
                                        }
                                        on:click=move |_| state.showing.set(store)
                                    >
                                        {store.name()}
                                    </button>
                                }
                            })}
                    </div>
                </Show>
                <div class="stores">
                    {STORES
                        .map(|store| {
                            view! { <Results state store shelves=shelves.clone() /> }
                        })}
                </div>
                <Show when=move || STORES.iter().any(|&store| state.pick(store).read().is_some())>
                    <Picks state />
                </Show>
                <Receipt state shelves=receipt.clone() />
            </main>
            <footer>
                "PricePal isn't affiliated with Trader Joe's, Whole Foods Market or Amazon. "
                <a href="https://github.com/lukeaslanian/PricePal">"Source code"</a>
            </footer>
        </div>
    }
}

/// Let the up and down arrows move through a list of buttons.
fn move_through_list(event: KeyboardEvent) {
    let item = event
        .target()
        .and_then(|target| target.dyn_into::<HtmlElement>().ok())
        .and_then(|button| button.closest("li").ok().flatten());
    let next = item.and_then(|item| match event.key().as_str() {
        "ArrowDown" => item.next_element_sibling(),
        "ArrowUp" => item.previous_element_sibling(),
        _ => None,
    });
    let button = next.and_then(|item| item.query_selector("button").ok().flatten());
    if let Some(button) = button.and_then(|button| button.dyn_into::<HtmlElement>().ok()) {
        event.prevent_default();
        let _ = button.focus();
    }
}

#[component]
fn Results(state: State, store: Store, shelves: Arc<Shelves>) -> impl IntoView {
    let id = store_class(store);
    let Catalog { location, as_of, .. } = &shelves.get(store).catalog;
    let source = format!("{location}, {as_of}");
    let results = Memo::new(move |_| {
        // Once there's a Trader Joe's choice, list its closest matches at Whole Foods first.
        let like = if store == Store::WholeFoods { state.tj_pick.get() } else { None };
        let index = &shelves.get(store).index;
        state.query.with(|query| index.search(query, like.as_ref(), MOST_RESULTS))
    });
    let empty = move || {
        state.query.with(|query| match query.trim() {
            "" => format!("{} matches show up here.", store.name()),
            query => format!("Nothing matches “{query}”."),
        })
    };
    let bag = match store {
        Store::TraderJoes => include_str!("../bag-tj.svg"),
        Store::WholeFoods => include_str!("../bag-wf.svg"),
    };

    view! {
        <section
            class=format!("store {id}")
            class:showing=move || state.showing.get() == store
            aria-labelledby=format!("{id}-title")
        >
            <h2 id=format!("{id}-title")>{store.name()}</h2>
            <p class="source">{source}</p>
            <Show
                when=move || !results.read().is_empty()
                fallback=move || {
                    view! {
                        <p class="empty">{empty}</p>
                        <div class="bag" aria-hidden="true" inner_html=bag></div>
                    }
                }
            >
                <ul id=format!("{id}-results") on:keydown=move_through_list>
                    {move || {
                        results
                            .get()
                            .into_iter()
                            .map(|product| view! { <Match state product /> })
                            .collect_view()
                    }}
                </ul>
            </Show>
        </section>
    }
}

#[component]
fn Match(state: State, product: Product) -> impl IntoView {
    let pick = state.pick(product.store);
    let chosen = {
        let product = product.clone();
        move || pick.with(|picked| picked.as_ref() == Some(&product)).to_string()
    };
    let price = {
        let product = product.clone();
        move || {
            let prime = state.prime.get();
            view! {
                <span class="price">
                    <strong>{product.price_text(prime)}</strong>
                    <small>{product.unit_price_text(prime)}</small>
                </span>
            }
        }
    };
    let mut notes: Vec<String> = product.brand_name().map(str::to_owned).into_iter().collect();
    if let Some(regular) = product.regular_cents.filter(|&regular| regular > product.cents) {
        notes.push(format!("on sale, was {}", money(regular)));
    }
    if let Some(prime) = product.prime_cents {
        notes.push(format!("{} with Prime", money(prime)));
    }
    if !product.in_stock {
        notes.push("out of stock".to_owned());
    }
    let name = product.full_name();
    view! {
        <li>
            <button
                type="button"
                aria-pressed=chosen
                on:click=move |_| state.toggle(product.clone())
            >
                {price}
                <span class="name">{name} <small>{notes.join(" · ")}</small></span>
            </button>
        </li>
    }
}

/// What's chosen so far for the current search, with the button that adds it to the basket.
#[component]
fn Picks(state: State) -> impl IntoView {
    let side = move |store: Store| {
        let text = move || match state.pick(store).get() {
            Some(product) => {
                format!("{} {}", product.price_text(state.prime.get()), product.full_name())
            }
            None => "nothing chosen".to_owned(),
        };
        view! {
            <p>
                <b>{store.name()}</b>
                " "
                {text}
            </p>
        }
    };
    view! {
        <div class="picks">
            <div>{STORES.map(side)}</div>
            <button id="add" type="button" class="main" on:click=move |_| state.add()>
                "Add to basket"
            </button>
        </div>
    }
}

/// The basket, printed as a receipt with both stores' prices.
#[component]
fn Receipt(state: State, shelves: Arc<Shelves>) -> impl IntoView {
    let filled = move || state.basket.with(|basket| !basket.lines.is_empty());
    let dates = STORES.map(|store| {
        let date = &shelves.get(store).catalog.as_of;
        view! { <p>{format!("{} prices {date}", store.name())}</p> }
    });
    let verdict = move || {
        let summary = state.basket.with(|basket| basket.summary(state.prime.get()));
        match summary.cheaper() {
            _ if summary.compared == 0 => "Nothing to compare yet".to_owned(),
            None => "Both stores cost the same".to_owned(),
            Some(store) => {
                format!("{} is {} cheaper", store.name(), money((summary.wf - summary.tj).abs()))
            }
        }
    };
    let show_example = move |_| {
        let lines = shelves.example();
        state.change_basket(|basket| basket.lines = lines);
    };
    let lines = move || {
        let prime = state.prime.get();
        let printing = state.printing.get();
        let lines = state.basket.get().lines;
        let last = lines.len().saturating_sub(1);
        lines
            .into_iter()
            .enumerate()
            .map(|(index, line)| {
                view! { <ReceiptLine state index line prime printing=printing && index == last /> }
            })
            .collect_view()
    };
    view! {
        <section class="receipt" aria-labelledby="receipt-title">
            <div class="slot" aria-hidden="true"></div>
            <div class="shadow">
                <div class="paper">
                    <h2 id="receipt-title">"PricePal"</h2>
                    <div class="dates">{dates}</div>
                    <Show
                        when=filled
                        fallback=move || {
                            view! {
                                <p class="blank">
                                    "No items yet. Search for something, choose it at each store, and add it."
                                </p>
                                <button type="button" on:click=show_example.clone()>
                                    "See an example"
                                </button>
                            }
                        }
                    >
                        <p class="verdict" role="status">
                            {verdict}
                        </p>
                        <ul>{lines}</ul>
                        <Totals state />
                    </Show>
                    <div class="actions">
                        <Show when=move || !state.undo.read().is_empty()>
                            <button type="button" on:click=move |_| state.undo()>
                                "Undo"
                            </button>
                        </Show>
                        <Show when=filled>
                            <button type="button" on:click=move |_| state.export()>
                                "Export CSV"
                            </button>
                            <button
                                type="button"
                                on:click=move |_| state.change_basket(|basket| basket.lines.clear())
                            >
                                "Empty basket"
                            </button>
                        </Show>
                    </div>
                    <div class="barcode" aria-hidden="true"></div>
                </div>
            </div>
        </section>
    }
}

#[component]
fn Totals(state: State) -> impl IntoView {
    move || {
        let basket = state.basket.read();
        let summary = basket.summary(state.prime.get());
        let cheaper = summary.cheaper();
        let mut totals = Vec::new();
        if summary.compared > 0 {
            totals.push((Some(Store::TraderJoes), summary.tj));
            totals.push((Some(Store::WholeFoods), summary.wf));
            if summary.split < summary.tj.min(summary.wf) {
                totals.push((None, summary.split));
            }
        }
        let mut notes = Vec::new();
        let one_store = basket.lines.len() - summary.compared;
        if one_store > 0 {
            let cost = money(summary.tj_only + summary.wf_only);
            notes.push(format!("{one_store} at one store only, not in the totals ({cost})."));
        }
        if basket.lines.iter().any(|line| line.wf.as_ref().is_some_and(|wf| wf.per_lb)) {
            notes
                .push("For prices per pound, set the quantity to the number of pounds.".to_owned());
        }
        let totals = totals.into_iter().map(|(store, cents)| {
            let marked = store.is_some() && store == cheaper;
            view! {
                <div class=store.map_or("", store_class) class:cheaper=marked>
                    <dt>{store.map_or("Best of both", Store::name)}</dt>
                    <dd>{money(cents)}</dd>
                </div>
            }
        });
        view! {
            <div class="totals">
                <dl>{totals.collect_view()}</dl>
                {(!notes.is_empty()).then(|| view! { <p class="note">{notes.join(" ")}</p> })}
            </div>
        }
    }
}

fn store_class(store: Store) -> &'static str {
    match store {
        Store::TraderJoes => "tj",
        Store::WholeFoods => "wf",
    }
}

#[component]
fn ReceiptLine(
    state: State,
    index: usize,
    line: Line,
    prime: bool,
    printing: bool,
) -> impl IntoView {
    let cheaper = match line.difference(prime) {
        None | Some(0) => None,
        Some(gap) if gap > 0 => Some(Store::TraderJoes),
        Some(_) => Some(Store::WholeFoods),
    };
    let side = |store: Store| {
        let total = line.total(store, prime);
        let name = line.product(store).map_or("nothing chosen".to_owned(), |product| {
            let rate = product.per_lb.then(|| format!(" ({})", product.price_text(prime)));
            product.full_name() + &rate.unwrap_or_default()
        });
        view! {
            <p class=store_class(store) class:cheaper=cheaper == Some(store)>
                <abbr title=store.name()>{store.code()}</abbr>
                <span class="name">{name}</span>
                <span class="price">{total.map_or("–".to_owned(), money)}</span>
            </p>
        }
    };
    let sides = STORES.map(side);
    let quantity = line.quantity;
    let label = line.label;
    let set_quantity = move |quantity: u32| {
        state.change_basket(|basket| basket.lines[index].quantity = quantity.max(1));
    };
    view! {
        <li class:printing=printing>
            <h3>{label.clone()}</h3>
            {sides}
            <div class="edit">
                <button
                    type="button"
                    aria-label=format!("Fewer {label}")
                    disabled=quantity == 1
                    on:click=move |_| set_quantity(quantity - 1)
                >
                    "−"
                </button>
                <span aria-label="Quantity">{quantity}</span>
                <button
                    type="button"
                    aria-label=format!("More {label}")
                    on:click=move |_| set_quantity(quantity.saturating_add(1))
                >
                    "+"
                </button>
                <button
                    type="button"
                    class="remove"
                    aria-label=format!("Remove {label}")
                    on:click=move |_| {
                        state
                            .change_basket(|basket| {
                                basket.lines.remove(index);
                            })
                    }
                >
                    "Remove"
                </button>
            </div>
        </li>
    }
}
