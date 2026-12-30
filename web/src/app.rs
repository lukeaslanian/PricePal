//! The page itself.

use std::time::Duration;

use leptos::ev::{self, ClipboardEvent, KeyboardEvent, SubmitEvent};
use leptos::prelude::*;
use leptos::task::spawn_local;
use pricepal_web::models::money;

use crate::browser;
use crate::receipt::Receipt;
use crate::results::Results;
use crate::shelf::GroceryShelf;
use crate::state::{Notice, Shelves, State, names, store_class, things};
use crate::stores::{Stores, picture};
use crate::swap::SwapDialog;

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
        // This came with the page, to have something to show in the meantime.
        browser::remove("#loading");
    });
    move || match state.get() {
        None => ().into_any(),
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
                    <h2 id="find-title">"Add groceries"</h2>
                    <Search state />
                    <Show when=move || searching.get()>
                        <Results state />
                    </Show>
                    // Hidden rather than removed, so that its prices are only looked up once.
                    <div class="browse" hidden=searching>
                        <p>"Tap what you need. Each tag is the lowest price at your stores."</p>
                        <GroceryShelf state />
                        <Stores state />
                    </div>
                    <Bar state />
                </section>
                <Receipt state />
            </main>
            <footer>
                "PricePal isn't affiliated with any of these stores. Check the price before you buy. "
                <a href="https://github.com/lukeaslanian/PricePal">"Source code"</a>
            </footer>
            <Toast state />
            <SwapDialog state />
        </div>
    }
}

#[component]
fn Search(state: State) -> impl IntoView {
    let shelves = state.shelves.get_value();
    let count: usize = shelves.0.values().map(|shelf| shelf.catalog.products.len()).sum();
    let hint = format!("Search {},000 products", count / 1000);
    let to_results = move |event: SubmitEvent| {
        event.prevent_default();
        browser::focus(".results button");
    };
    let clear = move |_| {
        state.search(String::new());
        browser::focus("#search");
    };
    let paste = move |event: ClipboardEvent| {
        let text = event.clipboard_data().and_then(|data| data.get_data("text").ok());
        // The box only has room for one line, so a list goes straight on the receipt.
        if let Some(list) = text.filter(|text| text.trim().contains('\n')) {
            event.prevent_default();
            state.add_list(&list);
        }
    };
    view! {
        <form role="search" on:submit=to_results>
            <input
                id="search"
                type="search"
                aria-label="Search"
                placeholder=hint
                autocomplete="off"
                enterkeyhint="search"
                prop:value=state.query
                on:input=move |event| state.search(event_target_value(&event))
                on:paste=paste
            />
            <Show when=move || !state.query.read().is_empty()>
                <button type="button" class="clear quiet" on:click=clear>
                    "Clear"
                </button>
            </Show>
        </form>
    }
}

/// On phones, keeps the answer in sight at the bottom while adding groceries.
#[component]
fn Bar(state: State) -> impl IntoView {
    let filled = Memo::new(move |_| !state.basket.read().lines.is_empty());
    let plan = move || state.plan.get();
    let class = move || {
        plan().map_or("bar".to_owned(), |plan| format!("bar {}", store_class(plan.stores[0])))
    };
    let write = move |_| {
        browser::scroll_to(".mine");
        browser::focus("#list");
    };
    let answer = move || {
        let count = things(state.basket.read().lines.len());
        let (title, place) = match plan() {
            Some(plan) => (
                format!("Cheapest for {count}"),
                format!("{} {}", names(&plan.stores), money(plan.cents)),
            ),
            None => (count, state.why_no_plan().to_owned()),
        };
        view! {
            <small>{title}</small>
            <strong>{place}</strong>
        }
    };
    view! {
        <div class=class>
            <Show
                when=move || filled.get()
                fallback=move || {
                    view! {
                        <p>"Have a list already?"</p>
                        <button type="button" on:click=write>
                            "Write it"
                        </button>
                    }
                }
            >
                {move || {
                    plan()
                        .map(|plan| {
                            view! {
                                <span class="bag" aria-hidden="true" inner_html=picture(plan.stores[0])></span>
                            }
                        })
                }}
                <p>{answer}</p>
                <button
                    type="button"
                    class="main"
                    on:click=move |_| {
                        browser::scroll_to(".mine");
                        browser::focus("#receipt-title");
                    }
                >
                    "See list"
                </button>
            </Show>
        </div>
    }
}

/// What just happened, over the bottom of the page for a moment.
#[component]
fn Toast(state: State) -> impl IntoView {
    Effect::new(move |last: Option<Option<TimeoutHandle>>| {
        if let Some(waiting) = last.flatten() {
            waiting.clear();
        }
        if state.notice.read().text.is_empty() {
            return None;
        }
        let clear = move || state.notice.set(Notice::default());
        set_timeout_with_handle(clear, Duration::from_secs(8)).ok()
    });
    view! {
        <div class="toast" class:showing=move || !state.notice.read().text.is_empty()>
            <p role="status">{move || state.notice.read().text.clone()}</p>
            <Show when=move || state.notice.read().undo>
                <button type="button" on:click=move |_| state.undo()>
                    "Undo"
                </button>
            </Show>
        </div>
    }
}
