//! Writing the whole list at once, and keeping lists for another day.

use leptos::ev::SubmitEvent;
use leptos::prelude::*;
use pricepal_web::shopping_list;

use crate::browser;
use crate::state::State;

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

/// The list as text on the receipt's paper, before it's printed.
#[component]
pub fn Note(state: State) -> impl IntoView {
    let text = RwSignal::new(String::new());
    // Follow the basket, so that this can be used to edit it.
    Effect::new(move || text.set(state.list_text()));
    let empty = move || state.basket.read().lines.is_empty();
    let print = move |list: &str| {
        state.use_list(list);
        state.writing.set(false);
        browser::focus("#receipt-title");
    };
    view! {
        <div class="note">
            <label for="list">
                {move || {
                    if empty() {
                        "Write or paste your list, one thing to a line."
                    } else {
                        "Change your list, one thing to a line."
                    }
                }}
            </label>
            <textarea
                id="list"
                rows="8"
                spellcheck="false"
                placeholder="2 whole milk\neggs\norganic kale\nKerrygold butter"
                prop:value=text
                on:input=move |event| text.set(event_target_value(&event))
            ></textarea>
            <div class="row">
                <button type="button" class="main" on:click=move |_| print(&text.get_untracked())>
                    {move || if empty() { "Find the cheapest store" } else { "Update prices" }}
                </button>
                <Show
                    when=empty
                    fallback=move || {
                        view! {
                            <button type="button" on:click=move |_| state.writing.set(false)>
                                "Cancel"
                            </button>
                        }
                    }
                >
                    <button type="button" on:click=move |_| print(EXAMPLE)>
                        "Try an example"
                    </button>
                </Show>
            </div>
            <SavedLists state />
        </div>
    }
}

/// Lists saved earlier, to open or delete.
#[component]
fn SavedLists(state: State) -> impl IntoView {
    let saved = move |title: String, list: String| {
        let remove = title.clone();
        view! {
            <li>
                <button
                    type="button"
                    on:click=move |_| {
                        state.use_list(&list);
                        state.writing.set(false);
                    }
                >
                    {title.clone()}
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
    };
    view! {
        <Show when=move || !state.lists.read().is_empty()>
            <h3>"Saved lists"</h3>
            <ul class="saved">
                {move || {
                    state.lists.get().into_iter().map(|(title, list)| saved(title, list)).collect_view()
                }}
            </ul>
        </Show>
    }
}

/// A name to save the list under.
#[component]
pub fn SaveForm(state: State, saving: RwSignal<bool>) -> impl IntoView {
    let name = RwSignal::new(String::new());
    let save = move |event: SubmitEvent| {
        event.prevent_default();
        let title = name.get_untracked().trim().to_owned();
        if title.is_empty() {
            return;
        }
        let list = shopping_list::write(&state.basket.read_untracked().lines);
        state.lists.update(|lists| {
            lists.insert(title.clone(), list);
        });
        saving.set(false);
        state.tell(format!("Saved {title}. Find it under Edit."));
    };
    Effect::new(|| {
        browser::focus(".mine form input");
    });
    view! {
        <form class="row" on:submit=save>
            <input
                type="text"
                aria-label="Name for this list"
                placeholder="Weekly shop"
                required
                prop:value=name
                on:input=move |event| name.set(event_target_value(&event))
            />
            <button type="submit" class="main">
                "Save list"
            </button>
        </form>
    }
}
