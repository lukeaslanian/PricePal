//! Comparing text letter by letter, to allow for typos and to tell how alike two names are.

/// Some text to compare others with.
///
/// A bit stands for each letter, so that 64 of them can be compared at once. RapidFuzz does the same
/// for the terminal app.
pub struct Letters {
    count: usize,
    blocks: Vec<Block>,
}

/// The places that each letter is in, among up to 64, and which of those are still free.
struct Block {
    places: [u64; 128],
    free: u64,
}

impl Block {
    fn new(letters: &[u8]) -> Self {
        let mut places = [0; 128];
        for (place, letter) in letters.iter().enumerate() {
            if let Some(places) = places.get_mut(usize::from(letter & 127)) {
                *places |= 1 << (place & 63);
            }
        }
        Self { places, free: 0 }
    }
}

impl Letters {
    pub fn new(text: &str) -> Self {
        Self { count: text.len(), blocks: text.as_bytes().chunks(64).map(Block::new).collect() }
    }

    /// How alike this is to another text, from 0 to 100, by the most letters they both have in the
    /// same order.
    pub fn ratio(&mut self, other: &str) -> f64 {
        let longest = self.count + other.len();
        if longest == 0 {
            return 100.0;
        }
        self.blocks.iter_mut().for_each(|block| block.free = u64::MAX);
        for letter in other.bytes() {
            let mut carry = false;
            for Block { places, free } in &mut self.blocks {
                let found = *free & places.get(usize::from(letter & 127)).copied().unwrap_or(0);
                let (sum, over) = free.overflowing_add(found);
                let (sum, again) = sum.overflowing_add(u64::from(carry));
                carry = over || again;
                *free = sum | (*free & !found);
            }
        }
        let shared: u32 = self.blocks.iter().map(|block| block.free.count_zeros()).sum();
        let distance = longest.saturating_sub(2 * shared as usize);
        (1.0 - distance as f64 / longest as f64) * 100.0
    }
}
