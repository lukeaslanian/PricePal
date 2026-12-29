//! The page itself.

use std::time::Duration;

use leptos::ev::{self, KeyboardEvent, SubmitEvent};
use leptos::prelude::*;
use leptos::task::spawn_local;

use crate::browser;
use crate::change::ChangeDialog;
use crate::home::{ShoppingList, Stores};
use crate::receipt::Receipt;
use crate::results::Results;
use crate::state::{Shelves, State};

#[component]
pub fn App() -> impl IntoView {
    let state = RwSignal::new(None::<Result<State, String>>);
    let owner = Owner::current();
    spawn_local(async move {
        let loaded = Shelves::load().await;
        // Signals made here have to last as long as the page does.
        let restore = move || loaded.map(State::restore);
        state.set(Some(
            owner.map_or_else(|| Err("no page".to_owned()), |owner| owner.with(restore)),
        ));
    });
    move || match state.get() {
        None => view! { <p class="status">"Loading prices…"</p> }.into_any(),
        Some(Err(error)) => {
            view! { <p class="status">"Couldn't load the prices. " {error}</p> }.into_any()
        }
        Some(Ok(state)) => view! { <Shop state /> }.into_any(),
    }
}

#[component]
fn Shop(state: State) -> impl IntoView {
    let on_link = window_event_listener(ev::hashchange, move |_| state.open_shared());
    on_cleanup(move || on_link.remove());

    // Messages are for a moment, so that they don't cover the page.
    Effect::new(move |last: Option<Option<TimeoutHandle>>| {
        if let Some(waiting) = last.flatten() {
            waiting.clear();
        }
        if state.notice.read().is_empty() {
            return None;
        }
        let clear = move || state.notice.set(String::new());
        set_timeout_with_handle(clear, Duration::from_secs(8)).ok()
    });

    let search_first = move |event: SubmitEvent| {
        event.prevent_default();
        browser::focus(".rows button");
    };
    let escape = move |event: KeyboardEvent| {
        if event.key() == "Escape" && state.changing.get_untracked().is_none() {
            state.search(String::new());
            browser::focus("#search");
        }
    };
    let searching = Memo::new(move |_| !state.query.read().trim().is_empty());

    view! {
        <div class="page" class:searching=searching on:keydown=escape>
            <header>
                <h1>"PricePal"</h1>
                <p>"Find the cheapest store for your groceries."</p>
            </header>
            <main>
                <section class="find" aria-labelledby="find-title">
                    <h2 id="find-title">
                        <label for="search">"Look up one item"</label>
                    </h2>
                    <form role="search" on:submit=search_first>
                        <input
                            id="search"
                            type="search"
                            placeholder="Try flour"
                            autocomplete="off"
                            autofocus=true
                            prop:value=state.query
                            on:input=move |event| state.search(event_target_value(&event))
                        />
                    </form>
                    <Show when=move || searching.get()>
                        <Results state />
                    </Show>
                </section>
                <section class="mine" aria-labelledby="list-title">
                    <ShoppingList state />
                    <Receipt state />
                </section>
                <Show when=move || !searching.get()>
                    <Stores state />
                </Show>
            </main>
            <footer>
                "PricePal isn't affiliated with any of these stores. Check the price before you buy. "
                <a href="https://github.com/lukeaslanian/PricePal">"Source code"</a>
            </footer>
            <p class="notice" role="status">
                {state.notice}
            </p>
            <ChangeDialog state />
        </div>
    }
}
