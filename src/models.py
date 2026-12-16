"""Shared data models, store canonicalisation, and household filtering rules."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

PRIMARY_SUPERMARKET = "Tesco"
SECONDARY_SUPERMARKETS: tuple[str, ...] = (
    "Sainsbury's",
    "Asda",
    "Morrisons",
    "Ocado",
)
OTHER_UK_SUPERMARKETS: tuple[str, ...] = (
    "Waitrose",
    "Aldi",
    "Lidl",
    "Co-op",
    "Iceland",
    "M&S",
)
ALL_KNOWN_SUPERMARKETS: tuple[str, ...] = (
    PRIMARY_SUPERMARKET,
    *SECONDARY_SUPERMARKETS,
    *OTHER_UK_SUPERMARKETS,
)

HOUSEHOLD_CONTEXT: dict[str, Any] = {
    "adults": 2,
    "household_notes": (
        "2 adults (1 male who eats ~10% more and snacks heavily; 1 female). "
        "No allergies or dietary restrictions."
    ),
    "diet": (
        "Eats meat; likes fish (rarely cooked at home, so highlight easy fish deals "
        "like salmon fillets, cod/haddock loins, sea bass, or king prawns when discounted)."
    ),
    "primary_supermarket": PRIMARY_SUPERMARKET,
    "secondary_supermarkets": list(SECONDARY_SUPERMARKETS),
    "weekly_budget_gbp": 150,
    "kitchen_equipment": [
        "Two-drawer air fryer",
        "Oven",
        "Hob",
        "Microwave",
        "Slow cooker",
        "Food processor",
    ],
    "priority_categories": [
        "Fresh Fish & Seafood",
        "Fresh Meat & Poultry",
        "Fresh Vegetables & Fruit",
        "Dairy & Eggs",
        "Store-Cupboard Staples",
        "High-Protein & Bulk Snacks",
    ],
    "deprioritised_categories": [
        "Alcohol",
        "Confectionery",
        "Baby",
        "Pet",
    ],
}

_STORE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(tesco|clubcard)\b", re.IGNORECASE), "Tesco"),
    (re.compile(r"\b(sainsbury'?s?|nectar)\b", re.IGNORECASE), "Sainsbury's"),
    (re.compile(r"\basda\b", re.IGNORECASE), "Asda"),
    (re.compile(r"\bmorrison'?s?\b", re.IGNORECASE), "Morrisons"),
    (re.compile(r"\bocado\b", re.IGNORECASE), "Ocado"),
    (re.compile(r"\bwaitrose\b", re.IGNORECASE), "Waitrose"),
    (re.compile(r"\baldi\b", re.IGNORECASE), "Aldi"),
    (re.compile(r"\blidl\b", re.IGNORECASE), "Lidl"),
    (re.compile(r"\bco-?op\b", re.IGNORECASE), "Co-op"),
    (re.compile(r"\biceland\b", re.IGNORECASE), "Iceland"),
    (re.compile(r"\b(m&s|marks\s*&\s*spencer)\b", re.IGNORECASE), "M&S"),
]

# Non-grocery Tesco/supermarket services to exclude early
_NON_GROCERY_NOISE_RE = re.compile(
    r"\b(tesco\s+mobile|sim\s+only|broadband|car\s+insurance|pet\s+insurance|"
    r"travel\s+money|credit\s+card|gaming\s+chair|nintendo\s+switch|playstation|xbox|"
    r"smart\s+tv|4k\s+tv|iphone|samsung\s+galaxy|lawnmower|trampoline|duvet\s+set|"
    r"razors?|shampoo|conditioner|body\s+wash|hand\s+wash|moisturis\w*|aveeno|foundation|"
    r"nail\s+polish|contact\s+lens|self\s+tanning|acnecide|neutrogena|voltarol|mousse\s+200ml|"
    r"fish\s+oil|omega-?3|tractor|inlet\s+valve|dog\s+treats?|pet\s+grooming|spin\s+mop|"
    r"kitchen\s+(?:towel|roll)s?|screenwash|laundry|washing\s+(?:liquid|powder)|persil|"
    r"night\s+cream|face\s+cream|eucerin|anti-pigment|batteries|bento|gift\s+(?:box|set)s?|gonk|lidl\s+points|spend\s+at|off\s+£\d+\s+spend|"
    r"\d+\s+off\s+£?\d+\s+spend)\b",
    re.IGNORECASE,
)

_EASY_FISH_RE = re.compile(
    r"\b(salmon|sea\s*bass|cod\s+fillets?|cod\s+loins?|haddock|trout\s+fillets?|"
    r"king\s+prawns?|tiger\s+prawns?|tuna\s+steaks?|mackerel\s+fillets?|fish\s+fillets?)\b",
    re.IGNORECASE,
)

_CATEGORY_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "Deprioritised (Baby & Pet)",
        re.compile(
            r"\b(nappies|nappy|pampers|huggies|baby\s+wipes|infant\s+formula|aptamil|"
            r"cat\s+food|dog\s+food|felix|whiskas|pedigree|lily'?s\s+kitchen|cat\s+litter|dental\s+sticks\s+for\s+dogs?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "Deprioritised (Alcohol)",
        re.compile(
            r"\b(vodka|gin|whisky|whiskey|rum|tequila|prosecco|champagne|red\s+wine|"
            r"white\s+wine|rose\s+wine|sauvignon|malbec|pinot\s+grigio|lager|ipa\s+beer|"
            r"cider|guinness|heineken|carling|budweiser|baileys|aperol|brandy|port|wine|"
            r"spumante|spirit|spritz|liqueur|sherry|beer|ale|alcohol[\s-]free|0\.0%|sparkling\s+ros[eé])\b",
            re.IGNORECASE,
        ),
    ),
    (
        "Deprioritised (Confectionery)",
        re.compile(
            r"\b(haribo|skittles|starburst|cadbury\s+heroes|celebrations\s+tub|"
            r"quality\s+street|ferrero\s+rocher|toblerone|lindt\s+lindor|easter\s+egg|"
            r"pick\s+and\s+mix|gummy\s+bears|marshmallows?|chocolates?|truffles|toffifee|"
            r"liquorice|allsorts|celebrations|roses|heroes|biscuit\s+selection|biscuits?\s+assortment|"
            r"gingerbread|sweets|advent|oreo)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "Fresh Fish & Seafood",
        re.compile(
            r"\b(salmon|cod|haddock|prawns?|seafood|sea\s*bass|trout|mackerel|tuna\s+steaks?|pollock|hake|fish\s+fillets?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "Fresh Meat & Poultry",
        re.compile(
            r"\b(chicken|beef|steak|mince|pork|lamb|turkey|sausage|bacon|gammon|"
            r"meatball|salami|chorizo|ham|duck|venison|brisket|sirloin|ribeye|rump|fillet\s+steak|thigh|drumstick)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "High-Protein & Bulk Snacks",
        re.compile(
            r"\b(protein\s+bar|protein\s+pudding|protein\s+shake|grenade|trek\s+bar|"
            r"jerky|biltong|almonds?|cashews?|pistachios?|walnuts?|mixed\s+nuts|peanut\s+butter|"
            r"hummus|houmous|oatcake|rice\s+cake|popcorn|multipack\s+crisps|crisps|pringles|twiglets|graze|nakd|snack\s+pack)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "Store-Cupboard Staples",
        re.compile(
            r"\b(olive\s+oil|rapeseed\s+oil|pasta|spaghetti|penne|rice|basmati|noodles|"
            r"chopped\s+tomatoes|passata|baked\s+beans|chickpeas|kidney\s+beans|lentils|"
            r"tuna\s+chunks|tinned\s+tuna|flour|oats|porridge|cereal|weetabix|coffee|nescafe|"
            r"tea\s+bags|yorkshire\s+tea|stock\s+cubes|soy\s+sauce|mayonnaise|ketchup|bread|wraps|bagels)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "Fresh Vegetables & Fruit",
        re.compile(
            r"\b(apple|banana|berry|berries|strawberr|blueberr|raspberr|grape|orange|"
            r"mango|avocado|tomato|potato|broccoli|carrot|spinach|salad|pepper|onion|"
            r"mushroom|courgette|cauliflower|cucumber|veg|vegetable|fruit|asparagus|beans\s+trimmed|pomegranates?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "Dairy & Eggs",
        re.compile(
            r"\b(milk|cheese|cheddar|mozzarella|parmesan|halloumi|feta|butter|lurpak|"
            r"yogurt|yoghurt|greek\s+style|eggs?|free\s+range\s+egg|cream|kefir|skyr)\b",
            re.IGNORECASE,
        ),
    ),
]

_PRICE_RE = re.compile(r"£\s*(\d+(?:\.\d{1,2})?)|(?<!\w)(\d{1,2})\s*p\b", re.IGNORECASE)
_PERCENT_OFF_RE = re.compile(r"(\d{1,2})\s*%\s*(?:off|save|saving|cheaper)", re.IGNORECASE)
_MULTIBUY_RE = re.compile(
    r"\b(\d+\s+for\s+£\d+(?:\.\d{1,2})?|buy\s+\d+\s+get\s+\d+|half\s+price|save\s+1/2|save\s+50%|bogof)\b",
    re.IGNORECASE,
)
_TEMP_RE = re.compile(r"(-?\d+)\s*°")


def canonicalise_store(raw_store: str | None, fallback_text: str = "") -> str:
    """Normalise retailer strings to canonical UK supermarket names."""
    probe = f"{raw_store or ''} {fallback_text}".strip()
    for pattern, canonical in _STORE_PATTERNS:
        if pattern.search(probe):
            return canonical
    if raw_store and raw_store.strip():
        return raw_store.strip()
    return "UK Supermarkets"


def extract_gbp_amount(text: str | None) -> float | None:
    """Parse a GBP price string like '£3.50' or '85p' into float pounds."""
    if not text:
        return None
    match = _PRICE_RE.search(text)
    if not match:
        return None
    if match.group(1) is not None:
        return float(match.group(1))
    if match.group(2) is not None:
        return round(float(match.group(2)) / 100.0, 2)
    return None


def infer_category(title: str, description: str = "") -> str:
    """Infer household priority or deprioritised category from item text."""
    # Title only: descriptions often list flavours/ingredients that mis-trigger categories.
    for category, pattern in _CATEGORY_PATTERNS:
        if pattern.search(title):
            return category
    return "Store-Cupboard Staples & General Groceries"


def is_non_grocery_noise(title: str, description: str = "") -> bool:
    """Return True if text clearly describes non-grocery products (telecom, electronics, insurance)."""
    return bool(_NON_GROCERY_NOISE_RE.search(f"{title} {description}"))


@dataclass
class RawDeal:
    """Standardised deal item collected by Trolley or HotUKDeals scrapers."""

    title: str
    store: str
    price: str
    source: str
    original_price: str | None = None
    discount_text: str | None = None
    unit_price: str | None = None
    category_hint: str | None = None
    url: str | None = None
    temperature: str | None = None
    published_at: str | None = None
    description: str | None = None

    def __post_init__(self) -> None:
        self.title = re.sub(r"\s+", " ", self.title).strip()
        self.store = canonicalise_store(self.store, self.title)
        self.price = re.sub(r"\s+", " ", self.price).strip()
        if not self.category_hint:
            self.category_hint = infer_category(self.title, self.description or "")

    def is_easy_fish_highlight(self) -> bool:
        """True if this deal matches easy-to-cook fish items prized by the household."""
        return bool(_EASY_FISH_RE.search(f"{self.title} {self.description or ''}"))

    def is_deprioritised(self) -> bool:
        """True if item belongs to alcohol, confectionery, or baby/pet categories."""
        return bool(self.category_hint and self.category_hint.startswith("Deprioritised"))

    def has_exceptional_value(self) -> bool:
        """True if a deprioritised item has exceptional discount (>=40% off, strong multibuy, or >=300° HUKD heat)."""
        combined = " ".join(
            filter(None, [self.title, self.discount_text, self.description])
        )
        pct_match = _PERCENT_OFF_RE.search(combined)
        if pct_match and int(pct_match.group(1)) >= 40:
            return True

        now_gbp = extract_gbp_amount(self.price)
        was_gbp = extract_gbp_amount(self.original_price)
        if now_gbp and was_gbp and was_gbp > 0 and (was_gbp - now_gbp) / was_gbp >= 0.40:
            return True

        if self.temperature:
            temp_match = _TEMP_RE.search(self.temperature)
            if temp_match and int(temp_match.group(1)) >= 300:
                return True

        return bool(
            _MULTIBUY_RE.search(combined)
            and (
                "half price" in combined.lower()
                or "50%" in combined.lower()
                or "bogof" in combined.lower()
            )
        )

    def store_priority_rank(self) -> int:
        """Sort key: Tesco first (0), secondary delivery supermarkets (1), others (2)."""
        if self.store == PRIMARY_SUPERMARKET:
            return 0
        if self.store in SECONDARY_SUPERMARKETS:
            return 1
        return 2

    def dedup_key(self) -> str:
        """Canonical key for cross-source deduplication (strips HUKD price/promo/@store suffixes)."""
        cleaned = self.title
        # Remove parenthetical was/rrp notes, @ store suffixes, prices, and loyalty phrases
        cleaned = re.sub(r"\([^)]*(?:was|rrp|save|off)[^)]*\)", " ", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(
            r"(?:@|\bat\b)\s*(?:tesco|sainsbury'?s?|asda|morrison'?s?|ocado|waitrose|aldi|lidl|co-?op|iceland|m&s).*$",
            " ",
            cleaned,
            flags=re.IGNORECASE,
        )
        cleaned = re.sub(r"£\s*\d+(?:\.\d{1,2})?|\b\d{1,2}\s*p\b", " ", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(
            r"\b(with\s+clubcard|clubcard\s+price|with\s+nectar|nectar\s+price|was|rrp)\b",
            " ",
            cleaned,
            flags=re.IGNORECASE,
        )

        norm_title = re.sub(r"[^a-z0-9]+", " ", cleaned.lower()).strip()
        store_token = re.sub(r"[^a-z0-9]+", " ", self.store.lower()).strip()
        if store_token and norm_title.startswith(store_token + " "):
            norm_title = norm_title[len(store_token) + 1 :].strip()
        amount = extract_gbp_amount(self.price)
        price_token = f"{amount:.2f}" if amount is not None else self.price.lower()
        return f"{self.store.lower()}|{norm_title}|{price_token}"

    def to_dict(self) -> dict[str, Any]:
        """Compact dictionary representation for Gemini JSON prompt input."""
        payload: dict[str, Any] = {
            "title": self.title,
            "store": self.store,
            "price": self.price,
            "source": self.source,
        }
        if self.original_price:
            payload["original_price"] = self.original_price
        if self.discount_text:
            payload["discount_text"] = self.discount_text
        if self.unit_price:
            payload["unit_price"] = self.unit_price
        if self.category_hint:
            payload["category_hint"] = self.category_hint
        if self.is_easy_fish_highlight():
            payload["easy_fish_highlight"] = True
        if self.temperature:
            payload["temperature"] = self.temperature
        if self.url:
            payload["url"] = self.url
        if self.description:
            payload["description"] = self.description[:240]
        return payload
