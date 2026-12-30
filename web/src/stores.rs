//! The stores to compare, as grocery bags.

use leptos::prelude::*;
use pricepal_web::models::Store;

use crate::state::{State, store_class};

#[component]
pub fn Stores(state: State) -> impl IntoView {
    let shelves = state.shelves.get_value();
    let stores = shelves.0.iter().map(|(&store, shelf)| {
        // "Washington - Union Market District" is long, and the city is the same for them all.
        let place = shelf.catalog.location.rsplit(" - ").next().unwrap_or_default().to_owned();
        view! { <Bag state store place /> }
    });
    view! {
        <section class="stores" aria-labelledby="stores-title">
            <h2 id="stores-title">"Your stores"</h2>
            <p>"Tap a store to leave it out."</p>
            <ul>{stores.collect_view()}</ul>
        </section>
    }
}

#[component]
fn Bag(state: State, store: Store, place: String) -> impl IntoView {
    let shown = move || !state.hidden.read().contains(&store);
    let toggle = move |event| {
        let show = event_target_checked(&event);
        state.hidden.update(|hidden| {
            if show {
                hidden.remove(&store)
            } else {
                hidden.insert(store)
            };
        });
    };
    let prime = (store == Store::WholeFoods).then(|| {
        view! {
            <label class="check">
                <input
                    type="checkbox"
                    prop:checked=state.prime
                    on:change=move |event| state.prime.set(event_target_checked(&event))
                />
                "I have Prime"
            </label>
        }
    });
    view! {
        <li class=store_class(store) class:off=move || !shown()>
            <label class="bag">
                <input type="checkbox" prop:checked=shown on:change=toggle />
                <span aria-hidden="true" inner_html=picture(store)></span>
                <b>{store.name()}</b>
            </label>
            <small>{place}</small>
            {prime}
        </li>
    }
}

/// A bag of groceries in the store's color.
pub fn picture(store: Store) -> &'static str {
    match store {
        Store::TraderJoes | Store::Lidl | Store::HarrisTeeter => {
            include_str!("../art/bag-carrots.svg")
        }
        Store::WholeFoods | Store::Wegmans | Store::HMart => include_str!("../art/bag-greens.svg"),
    }
}
