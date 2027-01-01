//! The codes at the bottom of the receipt: a QR code that opens the list, and a barcode that hides
//! a message about what's in the basket.

use qrcodegen::{QrCode, QrCodeEcc};

use crate::basket::Basket;
use crate::words::{fold, split, stem};

/// The widths of the bars and spaces for each value in Code 128, starting with a bar.
#[rustfmt::skip]
const PATTERNS: [&str; 106] = [
    "212222", "222122", "222221", "121223", "121322", "131222", "122213", "122312", "132212",
    "221213", "221312", "231212", "112232", "122132", "122231", "113222", "123122", "123221",
    "223211", "221132", "221231", "213212", "223112", "312131", "311222", "321122", "321221",
    "312212", "322112", "322211", "212123", "212321", "232121", "111323", "131123", "131321",
    "112313", "132113", "132311", "211313", "231113", "231311", "112133", "112331", "132131",
    "113123", "113321", "133121", "313121", "211331", "231131", "213113", "213311", "213131",
    "311123", "311321", "331121", "312113", "312311", "332111", "314111", "221411", "431111",
    "111224", "111422", "121124", "121421", "141122", "141221", "112214", "112412", "122114",
    "122411", "142112", "142211", "241211", "221114", "413111", "241112", "134111", "111242",
    "121142", "121241", "114212", "124112", "124211", "411212", "421112", "421211", "212141",
    "214121", "412121", "111143", "111341", "131141", "114113", "114311", "411113", "411311",
    "113141", "114131", "311141", "411131", "211412", "211214", "211232",
];
const START: usize = 104; // For letters, digits and punctuation.
const STOP: &str = "2331112";

/// Draw text as a Code 128 barcode. Returns the bars, as (position, width), and the full width.
pub fn barcode(text: &str) -> (Vec<(u32, u32)>, u32) {
    let values: Vec<usize> =
        text.bytes().map(|byte| usize::from(byte.clamp(b' ', b'~') - b' ')).collect();
    let check = (1..).zip(&values).fold(START, |sum, (at, value)| (sum + at % 103 * value) % 103);
    let symbols = [START].into_iter().chain(values).chain([check]);
    let patterns = symbols.filter_map(|value| PATTERNS.get(value).copied()).chain([STOP]);
    let widths = patterns.flat_map(str::chars).filter_map(|digit| digit.to_digit(10));
    let (mut bars, mut at) = (Vec::new(), 0);
    for (width, is_bar) in widths.zip([true, false].into_iter().cycle()) {
        if is_bar {
            bars.push((at, width));
        }
        at += width;
    }
    (bars, at)
}

/// Draw text as a QR code. Returns an SVG path and the width, or `None` if it's too long to scan
/// from a screen.
pub fn qr(text: &str) -> Option<(String, i32)> {
    const LONGEST: usize = 900;
    if text.len() > LONGEST {
        return None;
    }
    let code = QrCode::encode_text(text, QrCodeEcc::Low).ok()?;
    let size = code.size();
    let dark = (0..size).flat_map(|y| (0..size).map(move |x| (x, y)));
    let path = dark
        .filter(|&(x, y)| code.get_module(x, y))
        .map(|(x, y)| format!("M{x} {y}h1v1h-1z"))
        .collect();
    Some((path, size))
}

/// Things that go together, and what the receipt has to say about them.
const PAIRINGS: [(&[&str], &str); 8] = [
    (&["egg", "flour", "sugar"], "I SMELL COOKIES"),
    (&["peanut", "jelly"], "PB & J DETECTED"),
    (&["avocado", "lime"], "YES, GUAC IS EXTRA"),
    (&["pasta", "tomato"], "MAMMA MIA"),
    (&["bread", "cheese"], "GRILLED CHEESE?"),
    (&["milk", "cereal"], "BREAKFAST FOR DINNER"),
    (&["egg", "bacon"], "BRUNCH O'CLOCK"),
    (&["chip", "salsa"], "PARTY FOR ONE"),
];
#[rustfmt::skip]
const PUNS: [(&str, &str); 48] = [
    ("apple", "HOW DO YOU LIKE THEM"),
    ("avocado", "LET'S AVOCUDDLE"),
    ("bacon", "BRINGING HOME THE..."),
    ("bagel", "HOLE LOTTA SAVINGS"),
    ("banana", "THIS IS BANANAS"),
    ("bean", "COOL BEANS"),
    ("beef", "NO BEEF WITH YOU"),
    ("berry", "BERRY NICE"),
    ("blueberry", "BLUE DA BA DEE"),
    ("bread", "LET'S GET THIS BREAD"),
    ("broccoli", "TINY TREES, BIG DEAL"),
    ("butter", "YOU BUTTER BELIEVE IT"),
    ("carrot", "14 CARROT GOLD"),
    ("cheddar", "THAT'S SHARP"),
    ("cheese", "SWEET DREAMS R MADE OF"),
    ("chicken", "WINNER WINNER"),
    ("chip", "ALL THAT & A BAG OF"),
    ("chocolate", "CHOC FULL OF LOVE"),
    ("coffee", "WORDS CAN'T ESPRESSO"),
    ("cookie", "ONE SMART COOKIE"),
    ("corn", "A-MAIZE-ING"),
    ("cream", "I SCREAM, YOU SCREAM"),
    ("egg", "EGGCELLENT CHOICE"),
    ("fish", "OFISHALLY A DEAL"),
    ("flour", "FLOUR POWER"),
    ("garlic", "VAMPIRES HATE THIS"),
    ("grape", "SOUNDS GRAPE"),
    ("honey", "HONEY, I'M HOME"),
    ("hummus", "HUMMUS WHERE U R"),
    ("kale", "ALL KALE THE KING"),
    ("lemon", "EASY PEASY"),
    ("lettuce", "LETTUCE CELEBRATE"),
    ("milk", "LEGEND-DAIRY"),
    ("mushroom", "WHAT A FUN-GUY"),
    ("oat", "GOAT? NO, OAT"),
    ("onion", "CRY NOW, SAVE LATER"),
    ("orange", "ORANGE YOU GLAD"),
    ("pasta", "PASTA LA VISTA"),
    ("pea", "WORLD PEAS"),
    ("pepper", "SPICE UP YOUR LIFE"),
    ("pickle", "KIND OF A BIG DILL"),
    ("potato", "SPUD-TACULAR"),
    ("rice", "THE PRICE IS RICE"),
    ("salmon", "UPSTREAM SAVINGS"),
    ("spinach", "POPEYE APPROVES"),
    ("tea", "TEA-RIFIC"),
    ("tofu", "TOFU TO BE TRUE"),
    ("tomato", "HEAD TO-MA-TOES"),
];

/// The message hidden in the barcode. It changes with every change to the basket.
pub fn secret(basket: &Basket, saved: i64) -> String {
    if basket.lines.is_empty() {
        return "FEED ME A LIST".to_owned();
    }
    let labels: Vec<_> = basket.lines.iter().map(|line| fold(&line.label)).collect();
    let foods: Vec<_> = labels.iter().flat_map(|label| split(label)).collect();
    let has = |food: &&str| foods.iter().any(|word| word.text == stem(food));
    let mut messages: Vec<String> = PAIRINGS
        .iter()
        .filter(|(together, _)| together.iter().all(&has))
        .map(|(_, message)| (*message).to_owned())
        .collect();
    messages.extend(PUNS.iter().filter(|(food, _)| has(food)).map(|(_, pun)| (*pun).to_owned()));
    if saved >= 100 {
        messages.push(format!("${} FOR ICE CREAM", saved / 100));
    }
    let items = basket.lines.iter().fold(0, |sum: u32, line| sum.saturating_add(line.quantity));
    if messages.is_empty() {
        let things = if items == 1 { "THING" } else { "THINGS" };
        messages.push(format!("{items} {things}, 0 REGRETS"));
    }
    let many = u32::try_from(messages.len()).unwrap_or(u32::MAX);
    let chosen = items.checked_rem(many).and_then(|at| messages.into_iter().nth(at as usize));
    chosen.unwrap_or_default()
}
