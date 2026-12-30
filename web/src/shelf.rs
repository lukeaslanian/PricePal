//! Everyday groceries on a shelf, to tap instead of typing.

use std::time::Duration;

use leptos::prelude::*;
use pricepal_web::basket::Line;
use pricepal_web::models::money;

use crate::state::{State, store_class};

struct Staple {
    name: &'static str,
    /// What goes on the list.
    label: &'static str,
    picture: &'static str,
}

macro_rules! staples {
    ($($name:literal $label:literal $file:literal,)*) => {
        [$(Staple {
            name: $name,
            label: $label,
            picture: include_str!(concat!("../art/", $file, ".svg")),
        }),*]
    };
}

/// In the order they're shown. Phones leave out the last two, to fill whole shelves.
static STAPLES: [Staple; 18] = staples![
    "Milk" "whole milk" "milk",
    "Eggs" "large eggs" "eggs",
    "Butter" "unsalted butter" "butter",
    "Cheddar" "cheddar cheese" "cheese",
    "Yogurt" "greek yogurt" "yogurt",
    "Chicken" "chicken breast" "chicken",
    "Bananas" "bananas" "bananas",
    "Apples" "apples" "apples",
    "Spinach" "baby spinach" "spinach",
    "Tomatoes" "tomatoes" "tomatoes",
    "Onions" "yellow onions" "onions",
    "Potatoes" "potatoes" "potatoes",
    "Bread" "white bread" "bread",
    "Pasta" "spaghetti" "pasta",
    "Rice" "white rice" "rice",
    "Coffee" "ground coffee" "coffee",
    "Peanut butter" "peanut butter" "peanut-butter",
    "Flour" "all-purpose flour" "flour",
];

type Lines = StoredValue<Vec<RwSignal<Option<Line>>>>;

/// Look up one thing at a time, so that the page can be used in the meantime.
fn look_up_from(state: State, lines: Lines, at: usize) {
    if let (Some(staple), Some(line)) = (STAPLES.get(at), lines.read_value().get(at)) {
        line.set(Some(state.look_up(staple.label)));
        set_timeout(move || look_up_from(state, lines, at + 1), Duration::ZERO);
    }
}

#[component]
pub fn GroceryShelf(state: State) -> impl IntoView {
    let lines: Lines =
        StoredValue::new(STAPLES.iter().map(|_| RwSignal::new(None::<Line>)).collect());
    set_timeout(move || look_up_from(state, lines, 0), Duration::ZERO);
    let staples = STAPLES.iter().zip(lines.get_value());
    let items = staples.map(|(staple, line)| view! { <Item state staple line /> }).collect_view();
    view! { <ul class="shelf">{items}</ul> }
}

#[component]
fn Item(state: State, staple: &'static Staple, line: RwSignal<Option<Line>>) -> impl IntoView {
    // It may have been written on the list by its short name.
    let place = Memo::new(move |_| state.place(staple.label).or_else(|| state.place(staple.name)));
    let toggle = move |_| match place.get_untracked() {
        Some(index) => state.remove(index),
        None => {
            state.print(line.get_untracked().unwrap_or_else(|| state.look_up(staple.label)));
        }
    };
    // The lowest price, and where it is.
    let lowest = Memo::new(move |_| {
        let (line, prime) = (line.read(), state.prime.get());
        let (cents, store) = line.as_ref()?.cheapest(&state.stores.read(), prime)?;
        let product = &line.as_ref()?.products[&store];
        let each = product.price(prime) == cents;
        Some((if each { product.price_text(prime) } else { money(cents) }, store))
    });
    let tag = move || match lowest.get() {
        Some((price, store)) => view! {
            <span class=format!("tag {}", store_class(store))>
                <b>{staple.name}</b>
                <strong>{price}</strong>
                <small><span>"at "</span>{store.name()}</small>
            </span>
        }
        .into_any(),
        None => {
            let note = if line.read().is_some() { "not sold" } else { "\u{a0}" };
            view! {
                <span class="tag">
                    <b>{staple.name}</b>
                    <strong>"\u{a0}"</strong>
                    <small>{note}</small>
                </span>
            }
            .into_any()
        }
    };
    view! {
        <li>
            <button
                type="button"
                aria-pressed=move || place.get().is_some().to_string()
                on:click=toggle
            >
                <span class="art" aria-hidden="true" inner_html=staple.picture></span>
                {tag}
            </button>
        </li>
    }
}
