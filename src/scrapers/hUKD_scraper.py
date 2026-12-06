"""RSS and HTML parser for HotUKDeals UK grocery and Tesco supermarket tags."""

from __future__ import annotations

import html as html_lib
import json
import logging
import os
import re
import urllib.parse
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from typing import Any

from src.models import (
    ALL_KNOWN_SUPERMARKETS,
    RawDeal,
    canonicalise_store,
    infer_category,
    is_non_grocery_noise,
)
from src.scrapers._http_html import (
    HtmlElement,
    PoliteHttpClient,
    parse_html_document,
    strip_html_tags,
)

logger = logging.getLogger(__name__)

HUKD_BASE_URL = "https://www.hotukdeals.com"

DEFAULT_HUKD_RSS_FEEDS: tuple[tuple[str, bool], ...] = (
    ("https://www.hotukdeals.com/rss/tag/groceries", False),
    ("https://www.hotukdeals.com/rss/tag/supermarket", False),
    ("https://www.hotukdeals.com/rss/search?q=tesco", True),
    ("https://www.hotukdeals.com/rss/hot", True),
)

DEFAULT_HUKD_HTML_URLS: tuple[str, ...] = (
    "https://www.hotukdeals.com/tag/groceries",
    "https://www.hotukdeals.com/tag/tesco",
)

_EXPIRED_RE = re.compile(r"^\s*\[?\s*expired\s*\]?\b|\bdeal\s+expired\b", re.IGNORECASE)
_LEADING_TEMP_RE = re.compile(r"^\s*\[?\s*(-?\d+)\s*°\s*\]?\s*[-–:]?\s*")
_ANY_TEMP_RE = re.compile(r"(-?\d+)\s*°")
_GBP_RE = re.compile(r"£\s*\d+(?:\.\d{1,2})?|\b\d{1,2}\s*p\b", re.IGNORECASE)
_WAS_PRICE_RE = re.compile(
    r"(?:was|rrp|normally|usual(?:ly)?)\s*(£\s*\d+(?:\.\d{1,2})?)",
    re.IGNORECASE,
)
_AT_MERCHANT_RE = re.compile(
    r"(?:@|\bat\b)\s*(Tesco(?:\s+Groceries)?|Sainsbury'?s?|Asda|Morrison'?s?|Ocado|Waitrose|Aldi|Lidl|Co-?op|Iceland|M&S|Marks\s*&\s*Spencer)\b",
    re.IGNORECASE,
)
_DISCOUNT_HINT_RE = re.compile(
    r"(with\s+clubcard|clubcard\s+price|with\s+nectar|nectar\s+price|save\s+£?\d+(?:\.\d{1,2})?%?|\d+%\s+off|half\s+price|\b\d+\s+for\s+£?\d+(?:\.\d{1,2})?)",
    re.IGNORECASE,
)
_GROCERY_KEYWORD_RE = re.compile(
    r"\b(grocer(?:y|ies)|supermarket|clubcard|nectar|salmon|chicken|beef|pork|lamb|fish|"
    r"fillet|prawn|cheese|butter|lurpak|milk|eggs?|yogurt|yoghurt|coffee|tea|olive\s+oil|"
    r"pasta|rice|protein|nuts|almonds|pistachios|jerky|fruit|berries|veg|vegetables|steak|mince|bacon)\b",
    re.IGNORECASE,
)


def _local_tag_name(tag: str) -> str:
    """Strip XML namespace URI '{http://...}local' -> 'local'."""
    if "}" in tag:
        return tag.rsplit("}", 1)[1].lower()
    return tag.lower()


def _extract_prices_and_offer(
    title: str,
    description: str,
    explicit_price: str | None = None,
    explicit_was: str | None = None,
) -> tuple[str | None, str | None, str | None]:
    combined = f"{title} {description}"
    price_str = explicit_price
    if not price_str:
        m = _GBP_RE.search(title) or _GBP_RE.search(description)
        if m:
            price_str = re.sub(r"\s+", "", m.group(0))

    was_str = explicit_was
    if not was_str:
        was_m = _WAS_PRICE_RE.search(combined)
        if was_m:
            was_str = re.sub(r"\s+", "", was_m.group(1))
    if was_str and price_str and was_str == price_str:
        was_str = None

    disc_m = _DISCOUNT_HINT_RE.search(combined)
    discount_text = disc_m.group(1).strip() if disc_m else None

    return price_str, was_str, discount_text


def _is_relevant_grocery_item(
    title: str,
    store: str,
    categories: Sequence[str],
    description: str,
    require_grocery_match: bool,
) -> bool:
    if is_non_grocery_noise(title, description):
        return False

    if not require_grocery_match:
        return True

    cat_blob = " ".join(categories)
    probe = f"{title} {cat_blob} {description}"
    has_grocery_kw = bool(_GROCERY_KEYWORD_RE.search(probe))
    inferred = infer_category(title, description)
    has_specific_food_cat = inferred != "Store-Cupboard Staples & General Groceries"

    if store in ALL_KNOWN_SUPERMARKETS and (has_grocery_kw or has_specific_food_cat):
        return True
    cat_lower = cat_blob.lower()
    return "grocer" in cat_lower or "supermarket" in cat_lower or "food" in cat_lower


def parse_hukd_rss(
    xml_content: str,
    require_grocery_match: bool = False,
) -> list[RawDeal]:
    """Parse a HotUKDeals RSS 2.0 / Atom XML feed into deduplicated RawDeal objects."""
    if not xml_content or not xml_content.strip():
        return []

    try:
        root = ET.fromstring(xml_content.strip())
    except ET.ParseError as exc:
        logger.warning("Failed to parse HotUKDeals RSS XML: %s", exc)
        return []

    deals: list[RawDeal] = []
    seen: set[str] = set()

    item_nodes = [
        elem for elem in root.iter() if _local_tag_name(elem.tag) in ("item", "entry")
    ]

    for item in item_nodes:
        raw_title = ""
        link = ""
        pub_date = ""
        raw_desc = ""
        merchant_attr = ""
        explicit_price: str | None = None
        temperature: str | None = None
        expired_flag = False
        categories: list[str] = []

        for child in item:
            lname = _local_tag_name(child.tag)
            txt = (child.text or "").strip()
            if lname == "title" and txt:
                raw_title = html_lib.unescape(txt)
            elif lname == "link":
                link = txt or child.attrib.get("href", "").strip()
            elif lname in ("pubdate", "published", "updated") and txt:
                pub_date = txt
            elif lname in ("description", "summary", "content") and txt:
                raw_desc = txt
            elif lname == "category" and txt:
                categories.append(txt)
            elif lname == "merchant":
                merchant_attr = (
                    child.attrib.get("name")
                    or txt
                    or merchant_attr
                )
                if child.attrib.get("price"):
                    pm = _GBP_RE.search(child.attrib["price"])
                    explicit_price = pm.group(0) if pm else child.attrib["price"]
            elif lname == "temperature" and txt:
                temperature = f"{txt.rstrip('°')}°"
            elif lname == "expired" and txt.lower() in ("true", "1", "yes"):
                expired_flag = True

        if not raw_title or expired_flag or _EXPIRED_RE.search(raw_title):
            continue

        temp_match = _LEADING_TEMP_RE.match(raw_title)
        clean_title = raw_title
        if temp_match:
            temperature = temperature or f"{temp_match.group(1)}°"
            clean_title = raw_title[temp_match.end() :].strip()

        clean_desc = strip_html_tags(raw_desc)
        if not temperature:
            desc_temp = _ANY_TEMP_RE.search(clean_desc)
            if desc_temp:
                temperature = f"{desc_temp.group(1)}°"

        if not merchant_attr:
            at_match = _AT_MERCHANT_RE.search(clean_title) or _AT_MERCHANT_RE.search(clean_desc)
            if at_match:
                merchant_attr = at_match.group(1)

        store = canonicalise_store(merchant_attr, f"{clean_title} {' '.join(categories)}")
        if not _is_relevant_grocery_item(
            clean_title,
            store,
            categories,
            clean_desc,
            require_grocery_match=require_grocery_match,
        ):
            continue

        price_str, was_str, discount_text = _extract_prices_and_offer(
            clean_title,
            clean_desc,
            explicit_price=explicit_price,
        )
        if not price_str:
            price_str = discount_text or "Deal Offer"

        deal = RawDeal(
            title=clean_title,
            store=store,
            price=price_str,
            original_price=was_str,
            discount_text=discount_text,
            source="hotukdeals",
            url=link or None,
            temperature=temperature,
            published_at=pub_date or None,
            description=clean_desc[:280] if clean_desc else None,
        )
        key = deal.dedup_key()
        if key not in seen:
            seen.add(key)
            deals.append(deal)

    return deals


def _parse_vue_thread_payload(card: HtmlElement, base_url: str) -> RawDeal | None:
    """Extract deal metadata from HUKD's embedded data-vue2 JSON attribute when present."""
    vue_nodes = [card] if card.get("data-vue2") else []
    vue_nodes.extend(card.find_all(attrs={"data-vue2": None}))

    for vnode in vue_nodes:
        raw = vnode.get("data-vue2")
        if not raw:
            continue
        try:
            parsed: dict[str, Any] = json.loads(html_lib.unescape(raw))
        except json.JSONDecodeError:
            continue
        props = parsed.get("props")
        if not isinstance(props, dict):
            continue
        thread = props.get("thread")
        if not isinstance(thread, dict):
            continue

        if thread.get("isExpired") is True or str(thread.get("status", "")).lower() == "expired":
            return None

        title = str(thread.get("title") or "").strip()
        if not title or is_non_grocery_noise(title):
            return None

        merchant = thread.get("merchant")
        merchant_name = (
            merchant.get("merchantName") or merchant.get("name")
            if isinstance(merchant, dict)
            else None
        )
        store = canonicalise_store(merchant_name, title)

        price_val = thread.get("price")
        next_best = thread.get("nextBestPrice")
        price_str: str | None = None
        was_str: str | None = None
        if price_val not in (None, "", 0, "0"):
            try:
                price_str = f"£{float(price_val):.2f}"
            except (TypeError, ValueError):
                price_str = str(price_val)
        if next_best not in (None, "", 0, "0"):
            try:
                was_str = f"£{float(next_best):.2f}"
            except (TypeError, ValueError):
                was_str = str(next_best)

        temp_val = thread.get("temperature")
        temperature = f"{round(float(temp_val))}°" if isinstance(temp_val, (int, float)) else None

        url_val = thread.get("url") or thread.get("shareableLink")
        resolved_url = urllib.parse.urljoin(base_url, str(url_val)) if url_val else None

        _, inferred_was, discount_text = _extract_prices_and_offer(title, "", explicit_price=price_str, explicit_was=was_str)
        return RawDeal(
            title=title,
            store=store,
            price=price_str or discount_text or "Deal Offer",
            original_price=was_str or inferred_was,
            discount_text=discount_text,
            source="hotukdeals",
            url=resolved_url,
            temperature=temperature,
        )
    return None


def parse_hukd_html(
    html_content: str,
    base_url: str = HUKD_BASE_URL,
) -> list[RawDeal]:
    """Parse HotUKDeals tag/merchant HTML pages into deduplicated RawDeal objects."""
    if not html_content or not html_content.strip():
        return []

    root = parse_html_document(html_content)
    threads = root.find_all(tag="article", class_any=("thread", "deal-card"))
    if not threads:
        threads = root.find_all(tag="div", class_any=("threadGrid", "cept-thread-item"))

    deals: list[RawDeal] = []
    seen: set[str] = set()

    for card in threads:
        card_classes_str = " ".join(card.classes).lower()
        if "expired" in card_classes_str:
            continue

        vue_deal = _parse_vue_thread_payload(card, base_url=base_url)
        if vue_deal is not None:
            key = vue_deal.dedup_key()
            if key not in seen:
                seen.add(key)
                deals.append(vue_deal)
            continue

        title_el = (
            card.find(class_any=("thread-title", "cept-tt", "deal-title"))
            or card.find(tag=("h2", "h3"))
        )
        if not title_el:
            continue
        title = title_el.get_text()
        if not title or _EXPIRED_RE.search(title):
            continue

        desc_el = card.find(
            class_any=("userHtml-content", "cept-description-container", "thread-description", "description")
        )
        desc_text = desc_el.get_text() if desc_el else ""
        if is_non_grocery_noise(title, desc_text):
            continue

        merchant_el = card.find(
            class_any=("cept-merchant-name", "merchant", "retailer", "thread-merchant")
        )
        merchant_text = merchant_el.get_text() if merchant_el else ""
        if not merchant_text:
            at_m = _AT_MERCHANT_RE.search(title)
            if at_m:
                merchant_text = at_m.group(1)

        store = canonicalise_store(merchant_text, f"{title} {desc_text}")

        price_el = card.find(
            class_any=("thread-price", "cept-tp", "price", "deal-price")
        )
        was_el = card.find(
            class_any=("mute--text", "was-price", "old-price", "rrp")
        ) or card.find(tag=("del", "s"))
        temp_el = card.find(
            class_any=("cept-vote-temp", "vote-temp", "temperature", "temp")
        )

        explicit_price: str | None = None
        if price_el:
            pm = _GBP_RE.search(price_el.get_text())
            if pm:
                explicit_price = re.sub(r"\s+", "", pm.group(0))

        explicit_was: str | None = None
        if was_el:
            wm = _GBP_RE.search(was_el.get_text())
            if wm:
                explicit_was = re.sub(r"\s+", "", wm.group(0))

        temperature: str | None = None
        if temp_el:
            tm = _ANY_TEMP_RE.search(temp_el.get_text())
            if tm:
                temperature = f"{tm.group(1)}°"

        price_str, was_str, discount_text = _extract_prices_and_offer(
            title,
            desc_text,
            explicit_price=explicit_price,
            explicit_was=explicit_was,
        )
        if not price_str:
            price_str = discount_text or "Deal Offer"

        link_url: str | None = None
        title_anchor = title_el if title_el.tag == "a" else title_el.find(tag="a")
        anchors = ([title_anchor] if title_anchor else []) + card.find_all(tag="a")
        for anchor in anchors:
            href = anchor.get("href")
            if href and not href.startswith(("#", "javascript:")):
                link_url = urllib.parse.urljoin(base_url, href)
                break

        deal = RawDeal(
            title=title,
            store=store,
            price=price_str,
            original_price=was_str,
            discount_text=discount_text,
            source="hotukdeals",
            url=link_url,
            temperature=temperature,
            description=desc_text[:280] if desc_text else None,
        )
        key = deal.dedup_key()
        if key not in seen:
            seen.add(key)
            deals.append(deal)

    return deals


class HUKDScraper:
    """Respectful RSS and HTML parser for HotUKDeals UK grocery and Tesco offers."""

    def __init__(
        self,
        rss_feeds: Sequence[tuple[str, bool]] | None = None,
        html_urls: Sequence[str] | None = None,
        http_client: PoliteHttpClient | None = None,
        min_delay_seconds: float = 2.0,
        include_html_fallback: bool = True,
    ) -> None:
        env_rss = os.environ.get("HUKD_RSS_URLS", "").strip()
        if rss_feeds is not None:
            self.rss_feeds = list(rss_feeds)
        elif env_rss:
            self.rss_feeds = [(u.strip(), False) for u in env_rss.split(",") if u.strip()]
        else:
            self.rss_feeds = list(DEFAULT_HUKD_RSS_FEEDS)

        env_html = os.environ.get("HUKD_HTML_URLS", "").strip()
        if html_urls is not None:
            self.html_urls = list(html_urls)
        elif env_html:
            self.html_urls = [u.strip() for u in env_html.split(",") if u.strip()]
        else:
            self.html_urls = list(DEFAULT_HUKD_HTML_URLS)

        self.include_html_fallback = include_html_fallback
        self.http = http_client or PoliteHttpClient(min_delay_seconds=min_delay_seconds)

    def fetch_deals(self) -> list[RawDeal]:
        """Fetch HotUKDeals RSS feeds (and HTML tag pages as supplement/fallback) politely."""
        collected: list[RawDeal] = []
        seen: set[str] = set()

        for feed_url, require_grocery in self.rss_feeds:
            logger.info("Fetching HotUKDeals RSS feed: %s", feed_url)
            xml_body = self.http.get_text(feed_url)
            if not xml_body:
                continue
            rss_deals = parse_hukd_rss(xml_body, require_grocery_match=require_grocery)
            logger.info("Parsed %d grocery deals from RSS %s", len(rss_deals), feed_url)
            for deal in rss_deals:
                key = deal.dedup_key()
                if key not in seen:
                    seen.add(key)
                    collected.append(deal)

        if self.include_html_fallback and len(collected) < 10:
            for html_url in self.html_urls:
                logger.info("Fetching HotUKDeals HTML tag page: %s", html_url)
                html_body = self.http.get_text(html_url)
                if not html_body:
                    continue
                html_deals = parse_hukd_html(html_body, base_url=html_url)
                logger.info("Parsed %d deals from HTML %s", len(html_deals), html_url)
                for deal in html_deals:
                    key = deal.dedup_key()
                    if key not in seen:
                        seen.add(key)
                        collected.append(deal)

        logger.info("HUKDScraper total unique grocery deals collected: %d", len(collected))
        return collected
