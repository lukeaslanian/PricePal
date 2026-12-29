//! The basket, printed as a receipt that says where to shop.

use std::time::Duration;

use leptos::prelude::*;
use leptos::task::spawn_local;
use pricepal_web::basket::Plan;
use pricepal_web::codes::{barcode, qr, secret};
use pricepal_web::models::{Store, money};

use crate::browser;
use crate::state::{State, names, short_date, store_class};

const TRIPS: [i64; 5] = [0, 300, 500, 1000, 2000];

#[component]
pub fn Receipt(state: State) -> impl IntoView {
    let count = Memo::new(move |_| state.basket.read().lines.len());
    let filled = move || count.get() > 0;
    let dates = {
        let shelves = state.shelves.get_value();
        let dates = || shelves.0.values().map(|shelf| shelf.catalog.as_of.as_str());
        let (first, last) = (dates().min().map(short_date), dates().max().map(short_date));
        match (first, last) {
            (Some(first), Some(last)) if first != last => format!("Prices from {first} to {last}"),
            (first, _) => format!("Prices from {}", first.unwrap_or_default()),
        }
    };
    view! {
        <section class="receipt" aria-labelledby="receipt-title">
            <div class="slot" aria-hidden="true"></div>
            <div class="shadow">
                <div class="paper">
                    <h2 id="receipt-title" tabindex="-1">
                        "PricePal"
                    </h2>
                    <p class="date">{dates}</p>
                    <Show
                        when=filled
                        fallback=|| {
                            view! {
                                <p class="blank">
                                    "Nothing on your list yet."
                                </p>
                            }
                        }
                    >
                        <Verdict state />
                        <ul>
                            <For each=move || 0..count.get() key=|index| *index let:index>
                                <ReceiptLine state index />
                            </For>
                        </ul>
                        <Totals state />
                    </Show>
                    <Actions state />
                    <Codes state />
                </div>
            </div>
        </section>
    }
}

/// Where to go, and how many stops to make.
#[component]
fn Verdict(state: State) -> impl IntoView {
    let verdict = move || {
        let Some(plan) = state.plan.get() else {
            return ("No store has any of this".to_owned(), String::new());
        };
        let advice = state.advice.read();
        let mut notes = Vec::new();
        if let [only] = plan.stores[..] {
            let next = advice.singles.iter().find(|single| single.stores[0] != only);
            if let Some(next) = next.filter(|next| next.missing == plan.missing) {
                let less = money(next.cents - plan.cents);
                notes.push(format!("{less} less than {}", next.stores[0].name()));
            }
            // Say why the plan stops at one store, when two would cost a little less.
            let pair = advice.pair.as_ref().filter(|pair| pair.missing == plan.missing);
            if let Some(less) = pair.map(|pair| plan.cents - pair.cents).filter(|less| *less > 0) {
                notes.push(format!("A second stop saves {} more", money(less)));
            }
        } else if let Some(single) = advice.singles.first() {
            let (saved, name) = (single.cents - plan.cents, single.stores[0].name());
            if single.missing > plan.missing {
                let more = single.missing - plan.missing;
                notes.push(format!("{more} more of your list than {name} alone"));
            } else if saved > 0 {
                notes.push(format!("{} less than {name} alone", money(saved)));
            }
        }
        if plan.missing > 0 {
            notes.push(format!("{} not sold there", plan.missing));
        }
        (format!("{} {}", names(&plan.stores), money(plan.cents)), notes.join("\n"))
    };
    let stops =
        [(0, "Best"), (1, "1 stop"), (2, "2 stops"), (3, "3 stops")].map(|(stops, name)| {
            view! {
                <button
                    type="button"
                    aria-pressed=move || (state.stops.get() == stops).to_string()
                    on:click=move |_| state.stops.set(stops)
                >
                    {name}
                </button>
            }
        });
    view! {
        <div class="verdict">
            <p role="status">
                <Show when=move || state.plan.read().is_some()>
                    <b>"Cheapest for these items"</b>
                </Show>
                <strong>{move || verdict().0}</strong>
                <small>{move || verdict().1}</small>
            </p>
            <div class="stops" role="group" aria-label="How many stores to visit">
                {stops}
            </div>
        </div>
    }
}

#[component]
fn ReceiptLine(state: State, index: usize) -> impl IntoView {
    let line =
        Memo::new(move |_| state.basket.read().lines.get(index).cloned().unwrap_or_default());
    let label = Memo::new(move |_| line.read().label.clone());
    let quantity = Memo::new(move |_| line.read().quantity);
    let printing = move || state.printing.get() && index + 1 == state.basket.read().lines.len();
    let title = move || {
        let line = line.read();
        if line.prefer.is_empty() {
            line.label.clone()
        } else {
            format!("{} ({})", line.label, line.prefer)
        }
    };
    // What to buy, at the store the plan sends you to.
    let buy = move || {
        let (line, prime) = (line.read(), state.prime.get());
        let plan = state.plan.read();
        let stores = plan.as_ref().map_or(&[][..], |plan| &plan.stores);
        let Some((total, store)) = line.cheapest(stores, prime) else {
            let text = if line.products.is_empty() { "Not found" } else { "Not sold there" };
            return view! { <p class="buy">{text}</p> }.into_any();
        };
        let product = &line.products[&store];
        let packs = line.packs(store) * i64::from(line.quantity);
        let times = if packs > 1 { format!("{packs} × ") } else { String::new() };
        let bargain = state.shelves.read_value().bargain(product);
        view! {
            <p class=format!("buy {}", store_class(store))>
                <abbr title=store.name()>{store.code()}</abbr>
                <span class="name">
                    {format!("{times}{}", product.full_name())}
                    {bargain.map(|note| view! { <em>{note}</em> })}
                </span>
                <span class="price">{money(total)}</span>
            </p>
        }
        .into_any()
    };
    let everywhere = move || {
        let (line, stores, prime) = (line.read(), state.stores.read(), state.prime.get());
        let cheapest = line.cheapest(&stores, prime).map(|(cents, _)| cents);
        let prices = stores.iter().filter_map(|&store| {
            let total = line.total(store, prime)?;
            let name = line.products[&store].full_name();
            Some(view! {
                <span
                    class=store_class(store)
                    class:cheapest=Some(total) == cheapest
                    title=format!("{}: {name}", store.name())
                >
                    <abbr title=store.name()>{store.code()}</abbr>
                    " "
                    {money(total)}
                </span>
            })
        });
        prices.collect_view()
    };
    let set_quantity =
        move |quantity: u32| state.change_line(index, |line| line.quantity = quantity.max(1));
    view! {
        <li class:printing=printing>
            <h3>{title}</h3>
            {buy}
            <p class="everywhere">{everywhere}</p>
            <div class="edit">
                <button
                    type="button"
                    aria-label=move || format!("Fewer {}", label.read())
                    disabled=move || quantity.get() == 1
                    on:click=move |_| set_quantity(quantity.get_untracked() - 1)
                >
                    "−"
                </button>
                <span aria-label="Quantity">{quantity}</span>
                <button
                    type="button"
                    aria-label=move || format!("More {}", label.read())
                    on:click=move |_| set_quantity(quantity.get_untracked().saturating_add(1))
                >
                    "+"
                </button>
                <button
                    type="button"
                    aria-label=move || format!("Change {}", label.read())
                    on:click=move |_| state.changing.set(Some(index))
                >
                    "Change"
                </button>
                <button
                    type="button"
                    aria-label=move || format!("Remove {}", label.read())
                    on:click=move |_| {
                        state
                            .change_basket(|basket| {
                                basket.lines.remove(index);
                            })
                    }
                >
                    "Remove"
                </button>
            </div>
        </li>
    }
}

/// The whole basket at every store, and at the best two and three.
#[component]
fn Totals(state: State) -> impl IntoView {
    let row = move |plan: Plan, title: Option<&str>| {
        let followed = state.plan.read().as_ref() == Some(&plan);
        let stores = names(&plan.stores);
        let name = title.map_or(stores.clone(), |title| format!("{title}: {stores}"));
        let class = plan.stores.first().filter(|_| title.is_none()).map_or("", |s| store_class(*s));
        let prime = state.prime.get() && title.is_none() && plan.stores == [Store::WholeFoods];
        let mut notes = Vec::new();
        if prime {
            notes.push("with\u{a0}Prime".to_owned());
        }
        if plan.missing > 0 {
            notes.push(format!("{}\u{a0}missing", plan.missing));
        }
        view! {
            <div class=class class:followed=followed>
                <dt>{name} <small>{notes.join(", ")}</small></dt>
                <dd>{money(plan.cents)}</dd>
            </div>
        }
    };
    let rows = move || {
        let advice = state.advice.get();
        let mut rows: Vec<_> = advice.singles.into_iter().map(|plan| row(plan, None)).collect();
        rows.extend(advice.pair.map(|plan| row(plan, Some("Best two"))));
        rows.extend(advice.trio.map(|plan| row(plan, Some("Best three"))));
        rows.collect_view()
    };
    let options = TRIPS.map(|cents| {
        let text = if cents == 0 { "anything".to_owned() } else { money(cents) };
        view! {
            <option value=cents.to_string() selected=move || state.trip.get() == cents>
                {text}
            </option>
        }
    });
    let set_trip = move |event| {
        if let Ok(cents) = event_target_value(&event).parse() {
            state.trip.set(cents);
        }
    };
    view! {
        <div class="totals">
            <dl>{rows}</dl>
            <label>
                "Another stop is worth it if it saves " <select on:change=set_trip>{options}</select>
            </label>
        </div>
    }
}

#[component]
fn Actions(state: State) -> impl IntoView {
    let filled = move || !state.basket.read().lines.is_empty();
    let share = move |_| {
        let link = state.share_link();
        spawn_local(async move {
            let notice = if browser::copy(&link).await {
                "Copied a link that opens this list.".to_owned()
            } else {
                format!("Your link: {link}")
            };
            state.notice.set(notice);
        });
    };
    view! {
        <div class="actions">
            <Show when=move || !state.undo.read().is_empty()>
                <button type="button" on:click=move |_| state.undo()>
                    "Undo"
                </button>
            </Show>
            <Show when=filled>
                <button type="button" on:click=share>
                    "Copy link"
                </button>
                <button type="button" on:click=move |_| state.export()>
                    "Export CSV"
                </button>
                <button
                    type="button"
                    on:click=move |_| state.change_basket(|basket| basket.lines.clear())
                >
                    "Empty basket"
                </button>
            </Show>
        </div>
    }
}

/// A QR code that opens the list, and a barcode that keeps a secret until it's scanned.
#[component]
fn Codes(state: State) -> impl IntoView {
    let code = move || {
        if state.basket.read().lines.is_empty() {
            return None;
        }
        let Some((path, size)) = qr(&state.share_link()) else {
            let text = "This list is too long for a QR code. Copy its link instead.";
            return Some(view! { <p class="note">{text}</p> }.into_any());
        };
        // Leave the quiet zone that scanners need, and room for long lists to stay readable.
        let view_box = format!("-4 -4 {0} {0}", size + 8);
        let width = format!("width: {}px", (size * 3).clamp(144, 280));
        Some(
            view! {
                <figure>
                    <svg class="qr" viewBox=view_box style=width role="img" aria-label="QR code">
                        <path d=path></path>
                    </svg>
                    <figcaption>"Scan to open this list on your phone"</figcaption>
                </figure>
            }
            .into_any(),
        )
    };
    let message = Memo::new(move |_| secret(&state.basket.read(), state.saved()));
    let (scanning, revealed) = (RwSignal::new(false), RwSignal::new(false));
    Effect::new(move || {
        message.track();
        scanning.set(false);
        revealed.set(false);
    });
    let scan = move |_| {
        if scanning.get_untracked() {
            return;
        }
        revealed.set(false);
        scanning.set(true);
        let reveal = move || {
            if scanning.get_untracked() {
                scanning.set(false);
                revealed.set(true);
            }
        };
        set_timeout(reveal, Duration::from_millis(900));
    };
    let bars = move || {
        let (bars, width) = barcode(&message.read());
        let path: String =
            bars.iter().map(|(at, wide)| format!("M{at} 0h{wide}v1h-{wide}z")).collect();
        // One pixel for the thinnest bar, so that every bar is sharp.
        view! {
            <svg
                viewBox=format!("0 0 {width} 1")
                preserveAspectRatio="none"
                style=format!("width: {width}px")
            >
                <path d=path></path>
            </svg>
        }
    };
    view! {
        <div class="codes">
            {code}
            <button
                type="button"
                class="barcode"
                class:scanning=scanning
                aria-label="Scan the barcode"
                on:click=scan
            >
                {bars}
            </button>
            <p class="secret" role="status">
                {move || revealed.get().then(|| message.get())}
            </p>
        </div>
    }
}
