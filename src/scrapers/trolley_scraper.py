"""Respectful crawler and parser for Trolley.co.uk explore and offer pages."""

from __future__ import annotations

import json
import logging
import os
import re
import urllib.parse
from collections.abc import Sequence
from typing import Any

from src.models import (
    ALL_KNOWN_SUPERMARKETS,
    RawDeal,
    canonicalise_store,
    is_non_grocery_noise,
)
from src.scrapers._http_html import (
    HtmlElement,
    PoliteHttpClient,
    parse_html_document,
)

logger = logging.getLogger(__name__)

TROLLEY_BASE_URL = "https://www.trolley.co.uk"

DEFAULT_TROLLEY_URLS: tuple[str, ...] = (
    "https://www.trolley.co.uk/deals/",
    "https://www.trolley.co.uk/explore/",
)

_GBP_TOKEN_RE = re.compile(r"£\s*\d+(?:\.\d{1,2})?|\b\d{1,2}\s*p\b", re.IGNORECASE)
_UNIT_PRICE_RE = re.compile(
    r"(£\s*\d+(?:\.\d{1,2})?\s*(?:/|per\s+)(?:100\s*g|100\s*ml|kg|litre|l|each|item)|\b\d+(?:\.\d+)?\s*p\s*(?:/|per\s+)(?:100\s*g|100\s*ml|each))",
    re.IGNORECASE,
)
_PROMO_TEXT_RE = re.compile(
    r"(clubcard[^|,\n]*|nectar[^|,\n]*|save\s+£?\d+(?:\.\d{1,2})?%?|any\s+\d+\s+for\s+£\d+(?:\.\d{1,2})?|half\s+price|\d+%\s+off|buy\s+\d+\s+get\s+\d+[^|,\n]*)",
    re.IGNORECASE,
)


def _extract_first_price(text: str) -> str | None:
    match = _GBP_TOKEN_RE.search(text or "")
    if not match:
        return None
    return re.sub(r"\s+", "", match.group(0))


def _detect_store_in_node(card: HtmlElement, fallback_text: str) -> str:
    store_el = card.find(
        class_any=("_store", "store-name", "store", "retailer", "supermarket", "merchant")
    )
    if store_el:
        txt = store_el.get_text()
        if txt:
            return canonicalise_store(txt, fallback_text)

    for attr_key in ("data-store", "data-retailer", "data-merchant"):
        val = card.get(attr_key)
        if val:
            return canonicalise_store(val, fallback_text)

    for img in card.find_all(tag="img"):
        alt_or_title = f"{img.get('alt', '')} {img.get('title', '')} {img.get('src', '')}"
        for known in ALL_KNOWN_SUPERMARKETS:
            if known.lower().replace("'", "") in alt_or_title.lower().replace("'", ""):
                return known

    return canonicalise_store(None, fallback_text)


def _parse_card_element(card: HtmlElement, base_url: str) -> RawDeal | None:
    brand_el = card.find(class_any=("_brand", "brand", "product-brand"))
    title_el = card.find(
        class_any=(
            "_desc",
            "_title",
            "product-title",
            "product-name",
            "deal-title",
            "item-name",
        )
    ) or card.find(tag=("h2", "h3", "h4"))
    size_el = card.find(class_any=("_size", "size", "weight", "pack-size"))

    brand = brand_el.get_text() if brand_el else ""
    raw_title = title_el.get_text() if title_el else ""
    if not raw_title:
        for anchor in card.find_all(tag="a"):
            candidate = anchor.get("title") or anchor.get_text()
            if candidate and len(candidate.strip()) > 3:
                raw_title = candidate.strip()
                break

    size_text = size_el.get_text() if size_el else ""
    title_parts = [p for p in (brand, raw_title, size_text) if p]
    # Avoid duplicating brand or size if already inside raw_title
    if brand and raw_title and raw_title.lower().startswith(brand.lower()):
        title_parts = [raw_title] + ([size_text] if size_text and size_text.lower() not in raw_title.lower() else [])
    elif raw_title and size_text and size_text.lower() in raw_title.lower():
        title_parts = ([brand] if brand else []) + [raw_title]

    full_title = " ".join(title_parts).strip()
    if len(full_title) < 3:
        return None

    full_card_text = card.get_text()
    if is_non_grocery_noise(full_title, full_card_text):
        return None

    # Extract current price
    price_el = card.find(
        class_any=("_price", "price-now", "current-price", "sale-price", "deal-price", "price")
    )
    unit_el = card.find(class_any=("_per-item", "unit-price", "price-per-unit", "per-unit"))
    was_el = card.find(class_any=("_was", "was-price", "old-price", "rrp")) or card.find(
        tag=("del", "s")
    )
    promo_el = card.find(
        class_any=(
            "_promo",
            "_save",
            "offer-badge",
            "promo-badge",
            "discount-badge",
            "save-badge",
            "clubcard",
            "offer",
        )
    )

    price_str = _extract_first_price(price_el.get_text()) if price_el else None
    if not price_str:
        price_str = _extract_first_price(full_card_text)
    if not price_str:
        return None

    was_str = _extract_first_price(was_el.get_text()) if was_el else None
    if was_str == price_str:
        was_str = None

    unit_price = unit_el.get_text() if unit_el else None
    if not unit_price:
        unit_match = _UNIT_PRICE_RE.search(full_card_text)
        if unit_match:
            unit_price = unit_match.group(1).strip()

    discount_text = promo_el.get_text() if promo_el else None
    if not discount_text:
        promo_match = _PROMO_TEXT_RE.search(full_card_text)
        if promo_match:
            discount_text = promo_match.group(1).strip()

    link_url: str | None = None
    for anchor in card.find_all(tag="a"):
        href = anchor.get("href")
        if href and not href.startswith(("#", "javascript:")):
            link_url = urllib.parse.urljoin(base_url, href)
            break

    store = _detect_store_in_node(card, f"{full_title} {discount_text or ''} {full_card_text}")

    return RawDeal(
        title=full_title,
        store=store,
        price=price_str,
        original_price=was_str,
        discount_text=discount_text,
        unit_price=unit_price,
        source="trolley",
        url=link_url,
    )


def _extract_json_ld_deals(root: HtmlElement, base_url: str) -> list[RawDeal]:
    """Extract Product/ItemList structured data from <script type='application/ld+json'>."""
    deals: list[RawDeal] = []
    for script in root.find_all(tag="script", attrs={"type": "application/ld+json"}):
        raw_json = script.raw_inner_text().strip()
        if not raw_json:
            continue
        try:
            data = json.loads(raw_json)
        except json.JSONDecodeError:
            continue

        candidates: list[dict[str, Any]] = []
        items_to_scan = data if isinstance(data, list) else [data]
        for entry in items_to_scan:
            if not isinstance(entry, dict):
                continue
            etype = str(entry.get("@type", ""))
            if etype == "Product":
                candidates.append(entry)
            elif etype == "ItemList" and isinstance(entry.get("itemListElement"), list):
                for li in entry["itemListElement"]:
                    if isinstance(li, dict):
                        inner = li.get("item") if isinstance(li.get("item"), dict) else li
                        if isinstance(inner, dict):
                            candidates.append(inner)

        for prod in candidates:
            name = str(prod.get("name", "")).strip()
            if not name or is_non_grocery_noise(name):
                continue
            offers = prod.get("offers")
            offer_list = offers if isinstance(offers, list) else ([offers] if isinstance(offers, dict) else [])
            for off in offer_list:
                raw_price = off.get("price")
                if raw_price is None:
                    continue
                try:
                    price_fmt = f"£{float(raw_price):.2f}"
                except (TypeError, ValueError):
                    price_fmt = str(raw_price)
                    if not price_fmt.startswith("£"):
                        price_fmt = f"£{price_fmt}"
                seller = off.get("seller")
                seller_name = (
                    seller.get("name")
                    if isinstance(seller, dict)
                    else (str(seller) if seller else None)
                )
                url = off.get("url") or prod.get("url")
                resolved_url = urllib.parse.urljoin(base_url, str(url)) if url else None
                desc = str(off.get("description") or prod.get("description") or "").strip() or None
                deals.append(
                    RawDeal(
                        title=name,
                        store=canonicalise_store(seller_name, name),
                        price=price_fmt,
                        discount_text=desc if desc and len(desc) < 80 else None,
                        source="trolley",
                        url=resolved_url,
                        description=desc,
                    )
                )
    return deals


def parse_trolley_api_json(payload: dict[str, Any]) -> list[RawDeal]:
    """Parse Trolley JSON API / XHR product items payload into RawDeal objects."""
    deals: list[RawDeal] = []
    if not isinstance(payload, dict):
        return deals

    items: list[Any] = []
    data_block = payload.get("data")
    if isinstance(data_block, dict):
        products_block = data_block.get("products")
        if isinstance(products_block, dict) and isinstance(products_block.get("items"), list):
            items = products_block["items"]
        elif isinstance(data_block.get("items"), list):
            items = data_block["items"]
    elif isinstance(payload.get("items"), list):
        items = payload["items"]
    elif isinstance(payload.get("products"), list):
        items = payload["products"]

    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("title") or "").strip()
        brand = str(item.get("brand") or "").strip()
        size = str(item.get("size") or "").strip()
        if not name:
            continue
        title = name
        if brand and not title.lower().startswith(brand.lower()):
            title = f"{brand} {title}"
        if size and size.lower() not in title.lower():
            title = f"{title} {size}"

        if is_non_grocery_noise(title):
            continue

        raw_price = item.get("price")
        if raw_price is None:
            continue
        try:
            price_str = f"£{float(raw_price):.2f}"
        except (TypeError, ValueError):
            price_str = _extract_first_price(str(raw_price)) or str(raw_price)

        was_raw = item.get("was_price") or item.get("original_price")
        was_str: str | None = None
        if was_raw is not None:
            try:
                was_str = f"£{float(was_raw):.2f}"
            except (TypeError, ValueError):
                was_str = _extract_first_price(str(was_raw))

        unit_price = str(item.get("price_per_item") or item.get("unit_price") or "").strip() or None
        url = str(item.get("url") or "").strip() or None
        if url:
            url = urllib.parse.urljoin(TROLLEY_BASE_URL, url)

        promos = item.get("promos")
        if isinstance(promos, list) and promos:
            for promo_obj in promos:
                if isinstance(promo_obj, dict):
                    store_name = canonicalise_store(promo_obj.get("store_name"), title)
                    promo_txt = str(promo_obj.get("promo") or "").strip() or None
                    deals.append(
                        RawDeal(
                            title=title,
                            store=store_name,
                            price=price_str,
                            original_price=was_str,
                            discount_text=promo_txt,
                            unit_price=unit_price,
                            source="trolley",
                            url=url,
                        )
                    )
        else:
            store_name = canonicalise_store(item.get("store") or item.get("store_name"), title)
            promo_txt = str(item.get("promo") or item.get("discount_text") or "").strip() or None
            deals.append(
                RawDeal(
                    title=title,
                    store=store_name,
                    price=price_str,
                    original_price=was_str,
                    discount_text=promo_txt,
                    unit_price=unit_price,
                    source="trolley",
                    url=url,
                )
            )
    return deals


def parse_trolley_html(html_content: str, base_url: str = TROLLEY_BASE_URL) -> list[RawDeal]:
    """Parse Trolley.co.uk explore/deals HTML page into deduplicated RawDeal items."""
    if not html_content or not html_content.strip():
        return []

    # Support accidental JSON response passed directly
    stripped = html_content.lstrip()
    if stripped.startswith("{"):
        try:
            return parse_trolley_api_json(json.loads(stripped))
        except json.JSONDecodeError:
            pass

    root = parse_html_document(html_content)
    seen_keys: set[str] = set()
    results: list[RawDeal] = []

    card_candidates = root.find_all(
        tag=("div", "article", "li"),
        class_any=("product-item", "product-card", "_product", "deal-card", "offer-card", "_item"),
    )
    if not card_candidates:
        card_candidates = root.find_all(attrs={"data-product-id": None}) or root.find_all(
            attrs={"data-id": None}
        )

    for card in card_candidates:
        deal = _parse_card_element(card, base_url=base_url)
        if deal is not None:
            key = deal.dedup_key()
            if key not in seen_keys:
                seen_keys.add(key)
                results.append(deal)

    for ld_deal in _extract_json_ld_deals(root, base_url=base_url):
        key = ld_deal.dedup_key()
        if key not in seen_keys:
            seen_keys.add(key)
            results.append(ld_deal)

    return results


class TrolleyScraper:
    """Respectful crawler for Trolley.co.uk supermarket offer and explore pages."""

    def __init__(
        self,
        urls: Sequence[str] | None = None,
        http_client: PoliteHttpClient | None = None,
        min_delay_seconds: float = 2.0,
    ) -> None:
        env_urls = os.environ.get("TROLLEY_URLS", "").strip()
        if urls is not None:
            self.urls = list(urls)
        elif env_urls:
            self.urls = [u.strip() for u in env_urls.split(",") if u.strip()]
        else:
            self.urls = list(DEFAULT_TROLLEY_URLS)

        self.http = http_client or PoliteHttpClient(min_delay_seconds=min_delay_seconds)

    def fetch_deals(self) -> list[RawDeal]:
        """Crawl configured Trolley URLs politely and return deduplicated grocery deals."""
        collected: list[RawDeal] = []
        seen: set[str] = set()

        for url in self.urls:
            logger.info("Fetching Trolley deals page: %s", url)
            body = self.http.get_text(url)
            if not body:
                continue
            page_deals = parse_trolley_html(body, base_url=url)
            logger.info("Parsed %d deals from %s", len(page_deals), url)
            for deal in page_deals:
                key = deal.dedup_key()
                if key not in seen:
                    seen.add(key)
                    collected.append(deal)

        logger.info("TrolleyScraper total unique deals collected: %d", len(collected))
        return collected
