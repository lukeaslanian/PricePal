//! Swapping what a line of the basket is matched with.

use leptos::ev::SubmitEvent;
use leptos::html;
use leptos::prelude::*;
use pricepal_web::models::{Product, Store};
use pricepal_web::search::{ORGANIC, STORE_BRAND};

use crate::results::notes;
use crate::state::{State, store_class};

#[component]
pub fn ChangeDialog(state: State) -> impl IntoView {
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
        Some(view! { <Change state index /> })
    };
    view! {
        <dialog
            node_ref=dialog
            aria-labelledby="change-title"
            on:close=move |_| state.changing.set(None)
        >
            {content}
        </dialog>
    }
}

#[component]
fn Change(state: State, index: usize) -> impl IntoView {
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
        [("Any", ""), ("Store brand", STORE_BRAND), ("Organic", ORGANIC)].map(|(name, kind)| {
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
    let stores = stores.into_iter().map(|store| view! { <Choices state index store prefer /> });
    view! {
        <div class="title">
            <h2 id="change-title">"Change " {label}</h2>
            <button type="button" class="main" on:click=move |_| state.changing.set(None)>
                "Done"
            </button>
        </div>
        <form class="row" on:submit=use_brand>
            {kinds}
            <input
                type="text"
                aria-label="Exact brand"
                placeholder="A brand"
                prop:value=typed
                on:input=move |event| typed.set(event_target_value(&event))
            />
            <button type="submit">"Use brand"</button>
        </form>
        <div class="choices">{stores.collect_view()}</div>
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
            || view! { <span class="name">"Leave out"</span> }.into_any(),
            |product| {
                let price = {
                    let product = product.clone();
                    move || product.price_text(state.prime.get())
                };
                view! {
                    <strong class="price">{price}</strong>
                    <span class="name">
                        {product.full_name()} " " <small>{notes(product)}</small>
                    </span>
                }
                .into_any()
            },
        );
        view! {
            <label>
                <input
                    type="radio"
                    name=format!("choice-{}", store.code())
                    prop:checked=chosen
                    on:change=move |_| state.pick(index, store, product.clone())
                />
                {text}
            </label>
        }
    };
    view! {
        <fieldset class=store_class(store)>
            <legend>{store.name()}</legend>
            {move || choices.get().into_iter().map(Some).chain([None]).map(choice).collect_view()}
        </fieldset>
    }
}
