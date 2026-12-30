//! Search results: each row is the same thing at every store that sells it.

use leptos::ev::KeyboardEvent;
use leptos::prelude::*;
use pricepal_web::basket::Line;
use pricepal_web::models::{Product, Store, money};
use pricepal_web::search::Row;
use pricepal_web::shopping_list;
use wasm_bindgen::JsCast;
use web_sys::HtmlElement;

use crate::state::{State, store_class, things};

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
pub fn Results(state: State) -> impl IntoView {
    // Finding and drawing every match would slow down typing, and the likeliest come first.
    const FEW: usize = 10;
    const MANY: usize = 30;
    // The search to show many for.
    let many = RwSignal::new(None::<String>);
    let most = move || if many.read().as_ref() == Some(&*state.query.read()) { MANY } else { FEW };
    let shelves = state.shelves.get_value();
    let rows =
        Memo::new(move |_| shelves.line_up(&state.query.read(), &state.stores.read(), most() + 1));
    let more = Memo::new(move |_| most() == FEW && rows.read().len() > FEW);
    let columns = move || format!("--stores: {}", state.stores.read().len());
    let heads = move || {
        let stores = state.stores.get().into_iter();
        stores.map(|store| view! { <b class=store_class(store)>{store.name()}</b> }).collect_view()
    };
    let nothing = move || match state.stores.read().is_empty() {
        true => "Choose a store to compare.".to_owned(),
        false => format!("Nothing matches “{}”.", state.query.read().trim()),
    };
    // Someone may type a few things at once, as in "milk, eggs, bread".
    let count = Memo::new(move |_| shopping_list::parse(&state.query.read()).len());
    let add_all = move |_| state.add_list(&state.query.get_untracked());
    view! {
        <section class="results" style=columns aria-label="Matches">
            <Show when=move || { count.get() > 1 }>
                <button type="button" class="main" on:click=add_all>
                    {move || format!("Add these as {}", things(count.get()))}
                </button>
            </Show>
            <Show
                when=move || !rows.read().is_empty()
                fallback=move || {
                    (count.get() < 2).then(|| view! { <p class="empty">{nothing}</p> })
                }
            >
                <div class="heads" aria-hidden="true">
                    {heads}
                    <span></span>
                </div>
                <ul class="rows" on:keydown=move_through_list>
                    {move || {
                        let rows = rows.get().into_iter().take(most());
                        rows.map(|row| view! { <Match state row /> }).collect_view()
                    }}
                </ul>
                <Show when=move || more.get()>
                    <button
                        type="button"
                        class="more"
                        on:click=move |_| many.set(Some(state.query.get_untracked()))
                    >
                        "More matches"
                    </button>
                </Show>
            </Show>
        </section>
    }
}

#[component]
fn Match(state: State, row: Row) -> impl IntoView {
    let stores = state.stores.get();
    let line = Line { products: row.clone(), ..Line::new(&state.query.get_untracked()) };
    let cells = move || {
        let prime = state.prime.get();
        let cheapest = line.cheapest(&stores, prime).filter(|_| line.products.len() > 1);
        let cell = |&store: &Store| {
            let product = line.products.get(&store).cloned();
            let best = cheapest.is_some_and(|(_, cheapest)| cheapest == store);
            // Phones list the stores in each row from cheapest to dearest.
            let place = line.total(store, prime).unwrap_or(i64::MAX);
            view! { <Cell state store product prime best place /> }
        };
        stores.iter().map(cell).collect_view()
    };
    view! {
        <li>
            <button type="button" on:click=move |_| state.add(row.clone())>
                {cells}
                <span class="add">"Add"<span>" to list"</span></span>
            </button>
        </li>
    }
}

/// What else to know about a product: its brand, any sale, and so on.
pub fn notes(product: &Product) -> String {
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
    notes.join(" · ")
}

#[component]
fn Cell(
    state: State,
    store: Store,
    product: Option<Product>,
    prime: bool,
    best: bool,
    place: i64,
) -> impl IntoView {
    let class = store_class(store);
    let Some(product) = product else {
        return view! { <span class=format!("cell none {class}")></span> }.into_any();
    };
    let bargain = state.shelves.read_value().bargain(&product);
    view! {
        <span class=format!("cell {class}") class:best=best style=format!("--place: {place}")>
            <span class="at">{store.name()}</span>
            <span class="price">
                <strong>{product.price_text(prime)}</strong>
                " "
                <small>{product.unit_price_text(prime)}</small>
            </span>
            <span class="name">
                {product.full_name()} " " <small>{notes(&product)}</small>
                {bargain.map(|note| view! { <em>{note}</em> })}
            </span>
        </span>
    }
    .into_any()
}
