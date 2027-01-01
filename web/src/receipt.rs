//! The basket, printed as a receipt that says where to shop.

use std::time::Duration;

use leptos::prelude::*;
use leptos::task::spawn_local;
use pricepal_web::basket::{Line, Plan};
use pricepal_web::codes::{barcode, qr, secret};
use pricepal_web::models::{Store, money};

use crate::browser;
use crate::note::{Note, SaveForm};
use crate::state::{Notice, State, Trip, short_date, store_class, things};

/// The right side of the page: the list, and what can be done with all of it.
#[component]
pub fn Receipt(state: State) -> impl IntoView {
    let filled = Memo::new(move |_| !state.basket.read().lines.is_empty());
    let saving = RwSignal::new(false);
    let share = move |_| {
        let link = state.share_link();
        spawn_local(async move {
            if browser::share("Shopping list", &link).await {
                return;
            }
            state.tell(if browser::copy(&link).await {
                "Copied a link that opens this list".to_owned()
            } else {
                format!("Your link: {link}")
            });
        });
    };
    let dates = {
        let shelves = state.shelves.get_value();
        let dates = || shelves.0.values().map(|shelf| shelf.as_of.as_str());
        let (first, last) = (dates().min().map(short_date), dates().max().map(short_date));
        match (first, last) {
            (Some(first), Some(last)) if first != last => format!("{first} to {last}"),
            (first, _) => first.unwrap_or_default(),
        }
    };
    view! {
        <section class="mine" aria-labelledby="mine-title">
            <div class="title">
                <h2 id="mine-title">"Your list"</h2>
                <Show when=move || filled.get()>
                    <button
                        type="button"
                        aria-pressed=move || state.writing.get().to_string()
                        on:click=move |_| {
                            state.notice.set(Notice::default());
                            state.writing.update(|writing| *writing = !*writing);
                        }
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
                    <button type="button" on:click=share>
                        "Share"
                    </button>
                </Show>
            </div>
            <Show when=move || filled.get() && saving.get()>
                <SaveForm state saving />
            </Show>
            <div class="receipt">
                <div class="slot" aria-hidden="true"></div>
                <div class="paper">
                    <h3 id="receipt-title" tabindex="-1">
                        "PricePal"
                    </h3>
                    <p class="date">"DC area prices from " {dates}</p>
                    <Show
                        when=move || filled.get() && !state.writing.get()
                        fallback=move || view! { <Note state /> }
                    >
                        <Verdict state />
                        <Show when=move || state.has_plan()>
                            <EachStore state />
                        </Show>
                        <Lines state />
                        <Rest state />
                    </Show>
                    <Codes state />
                </div>
            </div>
        </section>
    }
}

/// Where to go, and how many stores to go to.
#[component]
fn Verdict(state: State) -> impl IntoView {
    let title = move || match (state.trip.get(), state.plan.read().as_ref()) {
        (_, None) => state.why_no_plan(),
        (Trip::At(_), Some(plan)) if state.advice.read().singles.first() != Some(plan) => {
            "The store you picked"
        }
        _ => "Cheapest for these items",
    };
    // Each store in its own color, with the total beside it if there's only one.
    let answer = move || {
        let plan = state.plan.get()?;
        let total = money(plan.cents);
        let mark = |store: Store, text| {
            view! { <span class=format!("mark {}", store_class(store))>{text}</span> " " }
        };
        Some(match plan.stores[..] {
            [store] => mark(store, format!("{} {total}", store.name())).into_any(),
            _ => {
                let stores = plan.stores.iter().map(|&store| mark(store, store.name().to_owned()));
                view! { <span class="marks">{stores.collect_view()}</span> <span>{total}</span> }
                    .into_any()
            }
        })
    };
    let notes = move || state.plan.read().as_ref().map(|plan| compare(state, plan).join("\n"));
    view! {
        <div class="verdict">
            <p role="status">
                <b>{title}</b>
                <strong>{answer}</strong>
                <small>{notes}</small>
            </p>
            <Show when=move || state.has_plan()>
                <div class="stops" role="group" aria-label="How many stores to go to">
                    <Stops state trip=Trip::Cheapest />
                    <Stops state trip=Trip::Two />
                    <Stops state trip=Trip::Three />
                </div>
            </Show>
        </div>
    }
}

/// How a plan compares with the others.
fn compare(state: State, plan: &Plan) -> Vec<String> {
    let advice = state.advice.read();
    let mut notes = Vec::new();
    let other = match (&plan.stores[..], &advice.singles[..]) {
        ([_], [first, next, ..]) if first == plan => Some((next, "")),
        ([_], [first, ..]) if first != plan => Some((first, "")),
        ([_, _, ..], [first, ..]) => Some((first, " alone")),
        _ => None,
    };
    if let Some((other, alone)) = other
        && let [name] = other.stores[..]
    {
        let name = name.name();
        let (more, fewer) = (other.missing > plan.missing, other.missing < plan.missing);
        if more && plan.stores.len() > 1 {
            let found = things(other.missing - plan.missing);
            notes.push(format!("{found} more than {name}{alone}"));
        } else if !more && !fewer {
            let word = if plan.cents > other.cents { "more" } else { "less" };
            let cents = (plan.cents - other.cents).abs();
            notes.push(if cents == 0 {
                format!("the same as {name}{alone}")
            } else {
                format!("{} {word} than {name}{alone}", money(cents))
            });
        }
    }
    if plan.missing > 0 {
        notes.push(format!("{} not sold there", things(plan.missing)));
    }
    notes
}

/// A choice of how many stores to go to, with what the list costs that way.
#[component]
fn Stops(state: State, trip: Trip) -> impl IntoView {
    let (count, name) = match trip {
        Trip::Cheapest | Trip::At(_) => (1, "1 store"),
        Trip::Two => (2, "2 stores"),
        Trip::Three => (3, "3 stores"),
    };
    let plan = Memo::new(move |_| {
        let advice = state.advice.read();
        match trip {
            Trip::Cheapest | Trip::At(_) => advice.singles.first().cloned(),
            Trip::Two => advice.pair.clone(),
            Trip::Three => advice.trio.clone(),
        }
    });
    let chosen = move || state.plan.read().as_ref().is_some_and(|plan| plan.stores.len() == count);
    let total =
        move || plan.read().as_ref().map_or("no cheaper".to_owned(), |plan| money(plan.cents));
    view! {
        <button
            type="button"
            aria-pressed=move || chosen().to_string()
            disabled=move || plan.read().is_none()
            on:click=move |_| state.trip.set(trip)
        >
            <b>{name}</b>
            <span>{total}</span>
        </button>
    }
}

/// What the list costs at each store. Choosing one shows what to buy there.
#[component]
fn EachStore(state: State) -> impl IntoView {
    let row = move |plan: Plan, most: i64, first: bool| {
        let store = *plan.stores.first()?;
        let trip = if first { Trip::Cheapest } else { Trip::At(store) };
        let share = format!("--share: {}", 100 * plan.cents / most.max(1));
        let missing = (plan.missing > 0).then(|| match missing_label(state, &plan) {
            Some(label) => format!("no {label}"),
            None => format!("{} missing", plan.missing),
        });
        let prime = (state.prime.get() && store == Store::WholeFoods).then_some("with Prime");
        let notes: Vec<_> = prime.map(str::to_owned).into_iter().chain(missing).collect();
        let total = money(plan.cents);
        let chosen = move || state.plan.read().as_ref() == Some(&plan);
        Some(view! {
            <li>
                <button
                    type="button"
                    class=store_class(store)
                    style=share
                    aria-pressed=move || chosen().to_string()
                    on:click=move |_| state.trip.set(trip)
                >
                    <span>{store.name()} " " <small>{notes.join(", ")}</small></span>
                    <span>{total}</span>
                </button>
            </li>
        })
    };
    let rows = move || {
        let singles = state.advice.get().singles;
        let most = singles.iter().map(|plan| plan.cents).max().unwrap_or_default();
        let rows = singles.into_iter().enumerate();
        rows.filter_map(|(place, plan)| row(plan, most, place == 0)).collect_view()
    };
    view! {
        <h4>"Each store's total"</h4>
        <ul class="each">{rows}</ul>
    }
}

/// What a plan leaves out, if it's only one thing.
fn missing_label(state: State, plan: &Plan) -> Option<String> {
    let (basket, prime) = (state.basket.read(), state.prime.get());
    let mut left = basket.lines.iter().filter(|line| line.cheapest(&plan.stores, prime).is_none());
    let label = left.next()?.label.clone();
    left.next().is_none().then_some(label)
}

/// What the receipt lists, in order.
#[derive(Clone, Copy, PartialEq, Eq, Hash)]
enum Entry {
    /// What to buy at this store comes next.
    At(Store),
    /// What none of the stores sell comes next.
    NotSold,
    Line(usize),
}

fn entries(state: State) -> Vec<Entry> {
    let (basket, plan, prime) = (state.basket.read(), state.plan.read(), state.prime.get());
    let stores = plan.as_ref().map_or(&[][..], |plan| &plan.stores);
    let mut entries = Vec::new();
    for store in stores.iter().copied().map(Some).chain([None]) {
        let here = |line: &Line| line.cheapest(stores, prime).map(|(_, store)| store) == store;
        let lines = basket.lines.iter().enumerate().filter(|(_, line)| here(line));
        let lines: Vec<_> = lines.map(|(index, _)| Entry::Line(index)).collect();
        match store {
            _ if lines.is_empty() => {}
            // With only one store, the top of the receipt says which.
            Some(store) if stores.len() > 1 => entries.push(Entry::At(store)),
            Some(_) => {}
            None if stores.is_empty() => {}
            None => entries.push(Entry::NotSold),
        }
        entries.extend(lines);
    }
    entries
}

/// What to buy, store by store.
#[component]
fn Lines(state: State) -> impl IntoView {
    let entries = Memo::new(move |_| entries(state));
    let total = move || state.plan.read().as_ref().map(|plan| money(plan.cents));
    // What to buy at one store, and what it comes to.
    let share = move |store: Store| {
        let (basket, plan, prime) = (state.basket.read(), state.plan.read(), state.prime.get());
        let stores = plan.as_ref().map_or(&[][..], |plan| &plan.stores);
        let found = basket.lines.iter().filter_map(|line| line.cheapest(stores, prime));
        found.filter(|(_, at)| *at == store).map(|(cents, _)| cents).sum()
    };
    view! {
        <h4>
            {move || things(state.basket.read().lines.len())}
            <small>"Tap one to change it"</small>
        </h4>
        <ul class="lines">
            <For each=move || entries.get() key=|entry| *entry let:entry>
                {match entry {
                    Entry::At(store) => {
                        view! {
                            <li class=format!("at {}", store_class(store))>
                                <b>{store.name()}</b>
                                <span class="price">{move || money(share(store))}</span>
                            </li>
                        }
                            .into_any()
                    }
                    Entry::NotSold => {
                        view! {
                            <li class="at">
                                <b>"Not sold there"</b>
                            </li>
                        }
                            .into_any()
                    }
                    Entry::Line(index) => view! { <ReceiptLine state index /> }.into_any(),
                }}
            </For>
        </ul>
        <Show when=move || state.has_plan()>
            <p class="total">
                <b>"Total"</b>
                <b>{total}</b>
            </p>
        </Show>
    }
}

/// How many of a product to buy, and its name: "2 × Whole milk, 64 fl oz".
fn times(line: &Line, store: Store) -> Option<String> {
    let packs = line.packs(store).saturating_mul(i64::from(line.quantity));
    let product = line.products.get(&store)?;
    let mut name = product.full_name();
    if !product.in_stock {
        name += " (out of stock)";
    }
    Some(if packs > 1 { format!("{packs} × {name}") } else { name })
}

#[component]
fn ReceiptLine(state: State, index: usize) -> impl IntoView {
    let line =
        Memo::new(move |_| state.basket.read().lines.get(index).cloned().unwrap_or_default());
    let printing = move || state.printing.get() && index + 1 == state.basket.read().lines.len();
    let open = Memo::new(move |_| state.open.get() == Some(index));
    let title = move || {
        let line = line.read();
        if line.prefer.is_empty() {
            line.label.clone()
        } else {
            format!("{} ({})", line.label, line.prefer)
        }
    };
    // What to buy, at the store the plan sends you to.
    let buy = Memo::new(move |_| {
        let plan = state.plan.read();
        let stores = plan.as_ref().map_or(&[][..], |plan| &plan.stores);
        line.read().cheapest(stores, state.prime.get())
    });
    let product = move || {
        let line = line.read();
        let Some((_, store)) = buy.get() else {
            let nowhere = line.products.is_empty();
            return nowhere.then(|| "No store has this. Try other words.".into_any());
        };
        let bargain = state.shelves.read_value().bargain(line.products.get(&store)?);
        let name = times(&line, store);
        Some(view! { {name} {bargain.map(|note| view! { <em>{note}</em> })} }.into_any())
    };
    // Whether another store has it for less.
    let less = move || {
        let (cents, store) = line.read().cheapest(&state.stores.read(), state.prime.get())?;
        buy.get().is_none_or(|(now, _)| cents < now).then(|| {
            view! {
                <span class=format!("less {}", store_class(store))>
                    {format!("{} at {}", money(cents), store.name())}
                </span>
            }
        })
    };
    let toggle = move |_| state.open.set((!open.get_untracked()).then_some(index));
    view! {
        <li class:printing=printing class:open=open>
            <button
                type="button"
                class="line"
                aria-expanded=move || open.get().to_string()
                on:click=toggle
            >
                <b>{title}</b>
                <span class="price">{move || buy.get().map(|(cents, _)| money(cents))}</span>
                <small>{product} {less}</small>
            </button>
            <Show when=move || open.get()>
                <Details state index line />
            </Show>
        </li>
    }
}

/// How much to buy, and what it costs everywhere.
#[component]
fn Details(state: State, index: usize, line: Memo<Line>) -> impl IntoView {
    let quantity = Memo::new(move |_| line.read().quantity);
    let set_quantity =
        move |quantity: u32| state.change_line(index, |line| line.quantity = quantity.max(1));
    let everywhere = move || {
        let (line, stores, prime) = (line.read(), state.stores.read(), state.prime.get());
        let mut prices: Vec<(i64, Store)> =
            stores.iter().filter_map(|&store| Some((line.total(store, prime)?, store))).collect();
        prices.sort_by_key(|(cents, _)| *cents);
        let least = prices.first().map(|(cents, _)| *cents);
        let row = |(cents, store): (i64, Store)| {
            view! {
                <li class=store_class(store) class:cheapest=Some(cents) == least>
                    <b>{store.name()}</b>
                    <span class="price">{money(cents)}</span>
                    <small>{times(&line, store)}</small>
                </li>
            }
        };
        prices.into_iter().map(row).collect_view()
    };
    view! {
        <div class="details">
            <div class="edit">
                <span class="count">
                    <button
                        type="button"
                        aria-label="Fewer"
                        disabled=move || quantity.get() == 1
                        on:click=move |_| set_quantity(quantity.get_untracked().saturating_sub(1))
                    >
                        "−"
                    </button>
                    <span aria-label="Quantity">{quantity}</span>
                    <button
                        type="button"
                        aria-label="More"
                        on:click=move |_| set_quantity(quantity.get_untracked().saturating_add(1))
                    >
                        "+"
                    </button>
                </span>
                <button type="button" on:click=move |_| state.changing.set(Some(index))>
                    "Swap"
                </button>
                <button type="button" on:click=move |_| state.remove(index)>
                    "Remove"
                </button>
            </div>
            <ul>{everywhere}</ul>
        </div>
    }
}

/// What people need least often.
#[component]
fn Rest(state: State) -> impl IntoView {
    view! {
        <div class="actions">
            <button type="button" on:click=move |_| state.start_over()>
                "Start over"
            </button>
            <button type="button" on:click=move |_| state.export()>
                "Export CSV"
            </button>
            <Show when=move || !state.undo.read().is_empty()>
                <button type="button" on:click=move |_| state.undo()>
                    "Undo"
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
            return Some(view! { <p>{text}</p> }.into_any());
        };
        // Leave the quiet zone that scanners need, and room for long lists to stay readable.
        let view_box = format!("-4 -4 {0} {0}", size + 8);
        let width = format!("width: {}px", (size * 3).clamp(144, 280));
        Some(
            view! {
                <figure>
                    <svg viewBox=view_box style=width role="img" aria-label="QR code">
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
