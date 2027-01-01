//! The stores to compare, as shop signs.

use leptos::prelude::*;
use pricepal_web::models::Store;

use crate::state::{State, store_class};

#[component]
pub fn Stores(state: State) -> impl IntoView {
    let shelves = state.shelves.get_value();
    let stores = shelves.0.iter().map(|(&store, shelf)| {
        // "Washington - Union Market District" is long, and the city is the same for them all.
        let place = shelf.location.rsplit(" - ").next().unwrap_or_default().to_owned();
        view! { <Sign state store place /> }
    });
    view! {
        <section class="stores" aria-labelledby="stores-title">
            <h2 id="stores-title">"Your stores"</h2>
            <p>"For now, prices are only for the DC area. H Mart's are from its online shop."</p>
            <p>"Tap a store to leave it out."</p>
            <ul>{stores.collect_view()}</ul>
        </section>
    }
}

#[component]
fn Sign(state: State, store: Store, place: String) -> impl IntoView {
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
            <label class="prime">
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
            <label>
                <input type="checkbox" prop:checked=shown on:change=toggle />
                <b>{store.name()}</b>
                <small>{place}</small>
            </label>
            {prime}
        </li>
    }
}
