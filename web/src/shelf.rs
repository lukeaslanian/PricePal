//! Everyday groceries on a shelf, to tap instead of typing.

use std::time::Duration;

use leptos::prelude::*;
use pricepal_web::basket::Line;
use pricepal_web::models::money;

use crate::state::{State, store_class};

/// Everyday groceries, and what goes on the list for each.
const STAPLES: [(&str, &str); 18] = [
    ("Milk", "whole milk"),
    ("Eggs", "large eggs"),
    ("Butter", "unsalted butter"),
    ("Cheddar", "cheddar cheese"),
    ("Yogurt", "greek yogurt"),
    ("Chicken", "chicken breast"),
    ("Bananas", "bananas"),
    ("Apples", "apples"),
    ("Spinach", "baby spinach"),
    ("Tomatoes", "tomatoes"),
    ("Onions", "yellow onions"),
    ("Potatoes", "potatoes"),
    ("Bread", "white bread"),
    ("Pasta", "spaghetti"),
    ("Rice", "white rice"),
    ("Coffee", "ground coffee"),
    ("Peanut butter", "peanut butter"),
    ("Flour", "all-purpose flour"),
];

type Lines = StoredValue<Vec<RwSignal<Option<Line>>>>;

/// Look up one thing at a time, so that the page can be used in the meantime.
fn look_up_from(state: State, lines: Lines, at: usize) {
    if let (Some((_, label)), Some(line)) = (STAPLES.get(at), lines.read_value().get(at)) {
        line.set(Some(state.look_up(label)));
        set_timeout(move || look_up_from(state, lines, at + 1), Duration::ZERO);
    } else {
        state.stocked.set(true);
    }
}

#[component]
pub fn GroceryShelf(state: State) -> impl IntoView {
    let lines: Lines =
        StoredValue::new(STAPLES.iter().map(|_| RwSignal::new(None::<Line>)).collect());
    set_timeout(move || look_up_from(state, lines, 0), Duration::ZERO);
    let staples = STAPLES.into_iter().zip(lines.get_value());
    let labels = staples.map(|((name, label), line)| view! { <Label state name label line /> });
    view! { <ul class="shelf">{labels.collect_view()}</ul> }
}

/// A shelf label: what it is, and the lowest price, with its store below.
#[component]
fn Label(
    state: State,
    name: &'static str,
    label: &'static str,
    line: RwSignal<Option<Line>>,
) -> impl IntoView {
    // It may have been written on the list by its short name.
    let place = Memo::new(move |_| state.place(label).or_else(|| state.place(name)));
    let toggle = move |_| match place.get_untracked() {
        Some(index) => state.remove(index),
        None => state.print(line.get_untracked().unwrap_or_else(|| state.look_up(label))),
    };
    let lowest = Memo::new(move |_| {
        let (line, prime) = (line.read(), state.prime.get());
        let (cents, store) = line.as_ref()?.cheapest(&state.stores.read(), prime)?;
        let product = line.as_ref()?.products.get(&store)?;
        let each = product.price(prime) == cents;
        Some((if each { product.price_text(prime) } else { money(cents) }, store))
    });
    let price = move || match lowest.get() {
        Some((price, store)) => {
            // Shelf labels print the cents small: "$1.97/lb" is "$1", "97" and "/lb".
            let (dollars, cents) = price.split_once('.').unwrap_or((&price, ""));
            let (cents, unit) = cents.split_at(cents.len().min(2));
            view! {
                <strong>
                    {dollars.to_owned()} <span class="point">"."</span> <sup>{cents.to_owned()}</sup>
                    <small>{unit.to_owned()}</small>
                </strong>
                <span class=format!("at {}", store_class(store))>{store.name()}</span>
            }
            .into_any()
        }
        None => {
            let note = if line.read().is_some() { "Not sold" } else { "\u{a0}" };
            view! {
                <strong>"\u{a0}"</strong>
                <span class="at">{note}</span>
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
                <b>{name}</b>
                {price}
            </button>
        </li>
    }
}
