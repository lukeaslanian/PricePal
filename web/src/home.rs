//! The shopping list as text, and the stores to compare.

use leptos::prelude::*;
use pricepal_web::models::Store;

use crate::browser;
use crate::state::{State, short_date, store_class};

const EXAMPLE: &str = "2 whole milk
12 large eggs
unsalted butter
all-purpose flour
6 bananas
baby spinach
peanut butter
1 lb ground beef
sharp cheddar
tortilla chips";

/// A whole list to type or paste, and the lists saved earlier.
#[component]
pub fn ShoppingList(state: State) -> impl IntoView {
    let text = RwSignal::new(String::new());
    // Follow the basket, so that the list can be used to edit it.
    Effect::new(move || text.set(state.list_text()));
    let (editing, saving) = (RwSignal::new(false), RwSignal::new(false));
    let name = RwSignal::new(String::new());
    let empty = move || state.basket.read().lines.is_empty();

    let use_list = move |list: &str| {
        state.use_list(list);
        editing.set(false);
        browser::focus("#receipt-title");
    };
    let save = move |event: leptos::ev::SubmitEvent| {
        event.prevent_default();
        let list = pricepal_web::shopping_list::write(&state.basket.read_untracked().lines);
        let title = name.get_untracked().trim().to_owned();
        if !title.is_empty() {
            state.lists.update(|lists| {
                lists.insert(title.clone(), list);
            });
            name.set(String::new());
            saving.set(false);
            state.notice.set(format!("Saved {title}"));
        }
    };
    let saved = move || {
        let lists = state.lists.get().into_iter();
        lists
            .map(|(title, list)| {
                let (open, remove) = (title.clone(), title.clone());
                view! {
                    <li>
                        <button type="button" on:click=move |_| use_list(&list)>
                            {open}
                        </button>
                        <button
                            type="button"
                            class="quiet"
                            aria-label=format!("Delete {title}")
                            on:click=move |_| {
                                state
                                    .lists
                                    .update(|lists| {
                                        lists.remove(&remove);
                                    });
                            }
                        >
                            "×"
                        </button>
                    </li>
                }
            })
            .collect_view()
    };

    view! {
        <div class="list">
            <div class="title">
                <h2 id="list-title">"Your shopping list"</h2>
                <Show when=move || !empty()>
                    <button
                        type="button"
                        aria-pressed=move || editing.get().to_string()
                        on:click=move |_| editing.update(|editing| *editing = !*editing)
                    >
                        "Edit"
                    </button>
                    <button
                        type="button"
                        aria-pressed=move || saving.get().to_string()
                        on:click=move |_| saving.update(|saving| *saving = !*saving)
                    >
                        "Save"
                    </button>
                </Show>
            </div>
            <Show when=move || saving.get() && !empty()>
                <form class="row" on:submit=save>
                    <input
                        type="text"
                        aria-label="Name for this list"
                        placeholder="Weekly shop"
                        prop:value=name
                        on:input=move |event| name.set(event_target_value(&event))
                    />
                    <button type="submit" class="main">
                        "Save list"
                    </button>
                </form>
            </Show>
            <Show when=move || editing.get() || empty()>
                <label for="list">
                    "Write or paste it, one item per line. Add [organic], [store brand] or a [brand] to be choosy."
                </label>
                <textarea
                    id="list"
                    rows="8"
                    spellcheck="false"
                    placeholder="2 whole milk\neggs\nbutter [Kerrygold]\nkale [organic]"
                    prop:value=text
                    on:input=move |event| text.set(event_target_value(&event))
                ></textarea>
                <div class="row">
                    <button
                        type="button"
                        class="main"
                        on:click=move |_| use_list(&text.get_untracked())
                    >
                        {move || if empty() { "Find the cheapest store" } else { "Update list" }}
                    </button>
                    <Show when=empty>
                        <button type="button" on:click=move |_| use_list(EXAMPLE)>
                            "See an example"
                        </button>
                    </Show>
                </div>
                <Show when=move || !state.lists.read().is_empty()>
                    <h3>"Saved lists"</h3>
                    <ul class="saved">{saved}</ul>
                </Show>
            </Show>
        </div>
    }
}

/// Every store with prices, to choose which ones to compare.
#[component]
pub fn Stores(state: State) -> impl IntoView {
    let shelves = state.shelves.get_value();
    let stores = shelves
        .0
        .iter()
        .map(|(&store, shelf)| {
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
            let date = short_date(&shelf.catalog.as_of);
            let count = shelf.catalog.products.len();
            let count = format!("{},{:03}", count / 1000, count % 1000);
            let prime = move || {
                (store == Store::WholeFoods).then(|| {
                    view! {
                        <label class="check">
                            <input
                                type="checkbox"
                                prop:checked=state.prime
                                on:change=move |event| {
                                    state.prime.set(event_target_checked(&event));
                                }
                            />
                            <small>"I have Amazon Prime"</small>
                        </label>
                    }
                })
            };
            view! {
                <div class=format!("store {}", store_class(store)) class:off=move || !shown()>
                    <label class="check">
                        <input type="checkbox" prop:checked=shown on:change=toggle />
                        <b>{store.name()}</b>
                    </label>
                    <small>{shelf.catalog.location.clone()}</small>
                    <small>{format!("{count} products, {date}")}</small>
                    {prime}
                    <span class="bag" aria-hidden="true" inner_html=bag(store)></span>
                </div>
            }
        })
        .collect_view();
    view! {
        <section class="stores" aria-labelledby="stores-title">
            <h2 id="stores-title">"Stores to compare"</h2>
            <div>{stores}</div>
        </section>
    }
}

fn bag(store: Store) -> &'static str {
    match store {
        Store::TraderJoes | Store::Lidl | Store::HarrisTeeter => include_str!("../bag-carrots.svg"),
        Store::WholeFoods | Store::Wegmans | Store::HMart => include_str!("../bag-greens.svg"),
    }
}
