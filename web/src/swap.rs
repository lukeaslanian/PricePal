//! Choosing a different product for a line of the basket.

use leptos::ev::SubmitEvent;
use leptos::html;
use leptos::prelude::*;
use pricepal_web::models::{Product, Store};
use pricepal_web::search::{ORGANIC, STORE_BRAND};

use crate::results::notes;
use crate::state::{State, store_class};

#[component]
pub fn SwapDialog(state: State) -> impl IntoView {
    let dialog = NodeRef::<html::Dialog>::new();
    Effect::new(move || {
        let Some(dialog) = dialog.get() else { return };
        if state.changing.get().is_some() {
            let _ = dialog.show_modal();
        } else {
            dialog.close();
        }
    });
    let content = move || {
        let index = state.changing.get()?;
        // Keep the lists as they were when this opened, rather than moving with every choice.
        Some(view! { <Swap state index /> })
    };
    view! {
        <dialog
            node_ref=dialog
            aria-labelledby="swap-title"
            on:close=move |_| state.changing.set(None)
        >
            {content}
        </dialog>
    }
}

#[component]
fn Swap(state: State, index: usize) -> impl IntoView {
    let line =
        Memo::new(move |_| state.basket.read().lines.get(index).cloned().unwrap_or_default());
    let label = line.read_untracked().label.clone();
    let prefer = Memo::new(move |_| line.read().prefer.clone());
    let brand = move || {
        let prefer = prefer.get();
        if [ORGANIC, STORE_BRAND].contains(&prefer.as_str()) { String::new() } else { prefer }
    };
    let typed = RwSignal::new(brand());
    Effect::new(move || typed.set(brand()));
    let use_brand = move |event: SubmitEvent| {
        event.prevent_default();
        state.prefer(index, typed.get_untracked().trim().to_owned());
    };
    let kinds =
        [("Any", ""), ("Organic", ORGANIC), ("Store brand", STORE_BRAND)].map(|(name, kind)| {
            view! {
                <button
                    type="button"
                    aria-pressed=move || (*prefer.read() == kind).to_string()
                    on:click=move |_| state.prefer(index, kind.to_owned())
                >
                    {name}
                </button>
            }
        });
    let stores = state.stores.get_untracked();
    // Start where this is being bought.
    let planned = state.plan.with_untracked(|plan| {
        let stores = plan.as_ref().map_or(&[][..], |plan| &plan.stores);
        let found = line.read_untracked().cheapest(stores, state.prime.get_untracked());
        found.map(|(_, store)| store).or(stores.first().copied())
    });
    let at = RwSignal::new(planned.or(stores.first().copied()));
    let tab = move |store: Store| {
        let price = move || {
            let line = line.read();
            let product = line.products.get(&store);
            product.map_or("none".to_owned(), |product| product.price_text(state.prime.get()))
        };
        view! {
            <button
                type="button"
                class=store_class(store)
                aria-pressed=move || (at.get() == Some(store)).to_string()
                on:click=move |_| at.set(Some(store))
            >
                <b>{store.name()}</b>
                <span>{price}</span>
            </button>
        }
    };
    view! {
        <div class="title">
            <h2 id="swap-title">"Swap " {label}</h2>
            <button type="button" class="main" on:click=move |_| state.changing.set(None)>
                "Done"
            </button>
        </div>
        <form class="row" on:submit=use_brand>
            {kinds}
            <input
                type="text"
                aria-label="Brand"
                placeholder="Or a brand"
                prop:value=typed
                on:input=move |event| typed.set(event_target_value(&event))
            />
        </form>
        <div class="tabs" role="group" aria-label="Store">
            {stores.into_iter().map(tab).collect_view()}
        </div>
        {move || at.get().map(|store| view! { <Choices state index store prefer /> })}
    }
}

/// One store's closest products, to pick one or none.
#[component]
fn Choices(state: State, index: usize, store: Store, prefer: Memo<String>) -> impl IntoView {
    let current = Memo::new(move |_| {
        state.basket.read().lines.get(index).and_then(|line| line.products.get(&store).cloned())
    });
    let choices = Memo::new(move |_| {
        prefer.track();
        let basket = state.basket.read_untracked();
        let Some(line) = basket.lines.get(index) else { return Vec::new() };
        let mut found = state.shelves.read_value().choices(line, store);
        if let Some(product) = line.products.get(&store)
            && !found.contains(product)
        {
            found.insert(0, product.clone());
        }
        found
    });
    let choice = move |product: Option<Product>| {
        let chosen = {
            let product = product.clone();
            move || *current.read() == product
        };
        let text = product.as_ref().map_or_else(
            || view! { <span class="name">"Don't buy it here"</span> }.into_any(),
            |product| {
                let price = {
                    let product = product.clone();
                    move || {
                        let prime = state.prime.get();
                        view! {
                            <strong>{product.price_text(prime)}</strong>
                            " "
                            <small>{product.unit_price_text(prime)}</small>
                        }
                    }
                };
                view! {
                    <span class="name">
                        {product.full_name()} " " <small>{notes(product)}</small>
                    </span>
                    <span class="price">{price}</span>
                }
                .into_any()
            },
        );
        view! {
            <label>
                <input
                    type="radio"
                    name="choice"
                    prop:checked=chosen
                    on:change=move |_| state.pick(index, store, product.clone())
                />
                {text}
            </label>
        }
    };
    view! {
        <fieldset class=store_class(store) aria-label=store.name()>
            {move || choices.get().into_iter().map(Some).chain([None]).map(choice).collect_view()}
        </fieldset>
    }
}
