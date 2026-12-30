//! Price catalogs: one store's products on one day.

use serde::Deserialize;

use crate::models::{Product, Store};

#[derive(Clone, Debug, Deserialize)]
pub struct Catalog {
    pub store: Store,
    pub location: String,
    /// YYYY-MM-DD
    pub as_of: String,
    pub products: Vec<Product>,
}

impl Catalog {
    /// Read a catalog, putting products back to their regular price once their sale is over.
    pub fn parse(json: &[u8], today: &str) -> Result<Self, serde_json::Error> {
        let mut catalog: Self = serde_json::from_slice(json)?;
        for product in &mut catalog.products {
            product.store = catalog.store;
            let ended = !product.sale_ends.is_empty() && product.sale_ends.as_str() < today;
            if let Some(regular) = product.regular_cents.filter(|_| ended) {
                product.cents = regular;
                product.regular_cents = None;
                product.prime_cents = None;
                product.sale_ends.clear();
            }
        }
        Ok(catalog)
    }
}
