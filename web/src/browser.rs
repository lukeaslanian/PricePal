//! The few things the app needs from the browser itself.

use js_sys::{Array, Promise, Uint8Array};
use leptos::prelude::{document, window};
use wasm_bindgen::prelude::wasm_bindgen;
use wasm_bindgen::{JsCast, JsValue};
use wasm_bindgen_futures::JsFuture;
use web_sys::{
    Blob, BlobPropertyBag, HtmlAnchorElement, HtmlElement, HtmlInputElement, ShareData, Storage,
    Url,
};

#[wasm_bindgen]
extern "C" {
    /// The page starts downloading these before the app has arrived. See index.html.
    #[wasm_bindgen(thread_local_v2, js_name = files)]
    static FILES: Promise;

    /// Show two lines on the boards at the top, or else a welcome. A tab pushes what follows it to
    /// the right. See sign.js.
    pub fn sign(first: &str, second: &str);
}

/// What a store's prices are, and how they've changed.
pub struct Files {
    pub store: String,
    prices: Promise,
    history: Promise,
}

fn problem(error: JsValue) -> String {
    let message = error.dyn_ref::<js_sys::Error>().map(|error| String::from(error.message()));
    message.unwrap_or_else(|| "Try again later.".to_owned())
}

async fn read_file(file: Promise) -> Result<String, String> {
    let bytes = JsFuture::from(file).await.map_err(problem)?;
    String::from_utf8(Uint8Array::new(&bytes).to_vec()).map_err(|error| error.to_string())
}

/// Every store's files, once it's known which stores there are.
pub async fn files() -> Result<Vec<Files>, String> {
    let stores = JsFuture::from(FILES.with(Promise::clone)).await.map_err(problem)?;
    let files = |store: JsValue| {
        let [store, prices, history] = [0, 1, 2].map(|at| Array::from(&store).get(at));
        let (prices, history) = (prices.unchecked_into(), history.unchecked_into());
        Files { store: store.as_string().unwrap_or_default(), prices, history }
    };
    Ok(Array::from(&stores).iter().map(files).collect())
}

impl Files {
    pub async fn read(self) -> Result<(String, String), String> {
        // The app works without the history, so don't mind if it's missing.
        let history = read_file(self.history).await.unwrap_or_default();
        Ok((read_file(self.prices).await?, history))
    }
}

/// Today's date where the user is, as YYYY-MM-DD.
pub fn today() -> String {
    let now = js_sys::Date::new_0();
    format!("{}-{:02}-{:02}", now.get_full_year(), now.get_month() + 1, now.get_date())
}

fn storage() -> Option<Storage> {
    window().local_storage().ok().flatten()
}

pub fn read(key: &str) -> Option<String> {
    storage()?.get_item(key).ok().flatten()
}

/// Returns whether it was saved. Private windows and full disks can refuse.
pub fn write(key: &str, value: &str) -> bool {
    storage().is_some_and(|storage| storage.set_item(key, value).is_ok())
}

/// This page's address, without anything after the #.
pub fn address() -> String {
    let address = window().location().href().unwrap_or_default();
    address.split('#').next().unwrap_or_default().to_owned()
}

/// Whether the app is being worked on, rather than visited.
pub fn is_local() -> bool {
    let host = window().location().hostname().unwrap_or_default();
    ["localhost", "127.0.0.1", ""].contains(&host.as_str())
}

/// Take what follows the # out of the address, so that reloading doesn't use it again.
pub fn take_hash() -> String {
    let hash = window().location().hash().unwrap_or_default();
    if !hash.is_empty()
        && let Ok(history) = window().history()
    {
        let _ = history.replace_state_with_url(&JsValue::NULL, "", Some(&address()));
    }
    hash
}

pub async fn copy(text: &str) -> bool {
    JsFuture::from(window().navigator().clipboard().write_text(text)).await.is_ok()
}

/// Open the phone's menu for sending a link to someone. Returns whether there is one.
pub async fn share(title: &str, link: &str) -> bool {
    let navigator = window().navigator();
    if has_mouse() || !js_sys::Reflect::has(&navigator, &"share".into()).unwrap_or(false) {
        return false;
    }
    let data = ShareData::new();
    data.set_title(title);
    data.set_url(link);
    // This fails if the menu is closed without choosing anything, which is fine.
    let _ = JsFuture::from(navigator.share_with_data(&data)).await;
    true
}

fn find(selector: &str) -> Option<HtmlElement> {
    document().query_selector(selector).ok()??.dyn_into().ok()
}

pub fn focus(selector: &str) -> bool {
    find(selector).is_some_and(|element| element.focus().is_ok())
}

pub fn scroll_to(selector: &str) {
    if let Some(element) = find(selector) {
        element.scroll_into_view();
    }
}

/// What someone has typed before the app was ready.
pub fn typed_early() -> String {
    let input = find("#loading input").and_then(|input| input.dyn_into::<HtmlInputElement>().ok());
    input.map(|input| input.value()).unwrap_or_default()
}

/// Take away what the page shows until the app is ready.
pub fn remove_loading() {
    // Moving to the new search box before the old one goes keeps a phone's keyboard open.
    if find("#loading :focus").is_some() {
        focus("#search");
    }
    if let Some(loading) = find("#loading") {
        loading.remove();
    }
}

/// Whether there's a mouse. On phones, focusing the search box would open the keyboard.
pub fn has_mouse() -> bool {
    window().match_media("(pointer: fine)").ok().flatten().is_some_and(|media| media.matches())
}

pub fn download(name: &str, text: &str) -> Result<(), JsValue> {
    let options = BlobPropertyBag::new();
    options.set_type("text/csv;charset=utf-8");
    let parts = Array::of1(&text.into());
    let address = Url::create_object_url_with_blob(&Blob::new_with_str_sequence_and_options(
        &parts, &options,
    )?)?;
    let link: HtmlAnchorElement = document().create_element("a")?.unchecked_into();
    link.set_href(&address);
    link.set_download(name);
    link.click();
    Url::revoke_object_url(&address)
}
