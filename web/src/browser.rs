//! The few things the app needs from the browser itself.

use gloo_net::http::Request;
use leptos::prelude::{document, window};
use wasm_bindgen::{JsCast, JsValue};
use wasm_bindgen_futures::JsFuture;
use web_sys::{
    Blob, BlobPropertyBag, HtmlAnchorElement, HtmlElement, RequestCache, ShareData, Storage, Url,
};

pub async fn fetch(address: &str) -> Result<String, String> {
    // Check for newer prices each time, but don't download them again if they haven't changed.
    let response = Request::get(address)
        .cache(RequestCache::NoCache)
        .send()
        .await
        .map_err(|error| error.to_string())?;
    if !response.ok() {
        return Err(format!("{address} returned error {}", response.status()));
    }
    response.text().await.map_err(|error| error.to_string())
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

pub fn remove(selector: &str) {
    if let Some(element) = find(selector) {
        element.remove();
    }
}

/// Whether there's a mouse. On phones, focusing the search box would open the keyboard.
pub fn has_mouse() -> bool {
    window().match_media("(pointer: fine)").ok().flatten().is_some_and(|media| media.matches())
}

pub fn download(name: &str, text: &str) -> Result<(), JsValue> {
    let options = BlobPropertyBag::new();
    options.set_type("text/csv;charset=utf-8");
    let parts = js_sys::Array::of1(&text.into());
    let address = Url::create_object_url_with_blob(&Blob::new_with_str_sequence_and_options(
        &parts, &options,
    )?)?;
    let link: HtmlAnchorElement = document().create_element("a")?.unchecked_into();
    link.set_href(&address);
    link.set_download(name);
    link.click();
    Url::revoke_object_url(&address)
}
