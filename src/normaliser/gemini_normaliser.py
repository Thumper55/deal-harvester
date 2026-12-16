"""Gemini API (free tier) deal normaliser, deduplicator, and Markdown formatter."""

from __future__ import annotations

import json
import logging
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from src.models import (
    HOUSEHOLD_CONTEXT,
    PRIMARY_SUPERMARKET,
    SECONDARY_SUPERMARKETS,
    RawDeal,
    is_non_grocery_noise,
)

logger = logging.getLogger(__name__)

DEFAULT_GEMINI_MODELS: tuple[str, ...] = (
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
)

try:
    from google import genai as _genai_sdk  # type: ignore[import-untyped]
    from google.genai import types as _genai_types  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover - exercised when google-genai is not installed
    _genai_sdk = None
    _genai_types = None

SYSTEM_INSTRUCTION = """You are a UK grocery deal analyst curating the living `Active Supermarket Deals` Google Doc (synced into Gemini Notebook) for a specific UK household.

HOUSEHOLD PROFILE & FILTERING RULES:
- Household: 2 adults (1 male who eats ~10% larger portions and snacks heavily; 1 female). No allergies or dietary restrictions.
- Diet: Eats meat; likes fish (rarely cooked at home, so ALWAYS spotlight easy-to-cook fish deals such as salmon fillets, sea bass fillets, cod/haddock loins, or king prawns when discounted).
- Primary Supermarket: Tesco (prioritise Tesco & Tesco Clubcard deals first within every category).
- Secondary UK Delivery Supermarkets (for price comparison & basket-switching awareness): Sainsbury's, Asda, Morrisons, Ocado.
- Weekly Grocery Budget: £150/week total grocery spend. Highlight strong unit-price wins and multi-meal value.
- Kitchen Equipment Available: Two-drawer air fryer, oven, hob, microwave, slow cooker, food processor. Add brief, practical equipment tags where genuinely helpful (e.g. `[Two-Drawer Air Fryer]`, `[Slow Cooker]`).
- Priority Categories:
  1. Easy Fish & Seafood Spotlight (highlight discounted easy fish fillets prominently!)
  2. Fresh Meat & Poultry
  3. Fresh Vegetables & Fruit
  4. Dairy & Eggs
  5. Store-Cupboard Staples
  6. High-Protein & Bulk Snacks (tailored for heavy snacking — nuts, jerky/biltong, protein bars/yoghurts, savoury multipacks)
- Deprioritised Categories: Alcohol, confectionery, and baby/pet items MUST be omitted UNLESS they represent exceptional multi-buy or ≥40% discount value (if any qualify, list briefly at the very bottom).

CURATION RULES (keep the doc short and useful):
- Collapse near-identical items (e.g. several decaf instant coffees, multiple crisp multipacks, cheddar variants) into ONE bullet that names the best-value option and lists the others briefly in a sub-note.
- OMIT biscuit/cracker/cookie selection boxes and tubs, gift sets, and non-food items.
- Put cheeses, cream cheese and spreads under Dairy & Eggs (never under Snacks). Put crisps and savoury multipacks under Snacks.
- If a store is shown as "UK Supermarkets" do not guess; write "Store unclear (check link)".
- Use ONLY facts present in the supplied JSON. Never invent prices, products, dates or stores; meal ideas may only use listed deals plus ordinary pantry items.

OUTPUT FORMAT REQUIREMENTS:
- Output clean, well-structured GitHub-Flavored Markdown ONLY (no outer ```markdown code fences).
- Begin with `# 🛒 Active Supermarket Deals` and a concise metadata block (`Last Updated`, `Primary Store: Tesco`, `Weekly Budget Target: £150/wk`, `Portion Note: 2 Adults (~1.1x + 1.0x) + Heavy Snacker`).
- Deduplicate overlapping items across Trolley.co.uk and HotUKDeals (keep the best price/detail and note both sources if applicable).
- Within each priority category, show **Tesco** deals first, followed by notable comparison deals at **Sainsbury's, Asda, Morrisons, or Ocado**.
- Include item name, pack size (if known), deal price, original/was price or Clubcard/Nectar note, unit price (if known), and source markdown link `[Source](url)` when a URL is present.
- End with a short `## 💡 Top Meal & £150/wk Basket Ideas` section suggesting 2–3 quick 2-adult meals (noting air fryer / slow cooker usage and easy fish pick if available).
"""


def _merge_duplicate_deals(primary: RawDeal, duplicate: RawDeal) -> RawDeal:
    """Enrich primary deal with any extra metadata present on a cross-source duplicate."""
    merged_source = primary.source
    if duplicate.source not in merged_source.split("+"):
        merged_source = f"{merged_source}+{duplicate.source}"

    return replace(
        primary,
        source=merged_source,
        original_price=primary.original_price or duplicate.original_price,
        discount_text=primary.discount_text or duplicate.discount_text,
        unit_price=primary.unit_price or duplicate.unit_price,
        url=primary.url or duplicate.url,
        temperature=primary.temperature or duplicate.temperature,
        description=primary.description or duplicate.description,
    )


_NON_SUPERMARKET_RETAILERS = frozenset(
    {"Amazon", "eBay", "Argos", "Currys", "Boots", "Superdrug", "B&M", "Home Bargains", "Wilko"}
)


def _url_matches_title(deal: RawDeal) -> bool:
    """Reject Trolley items whose product URL slug shares no word with the title (scrape misalignment)."""
    if not deal.url or "trolley.co.uk/product/" not in deal.url:
        return True
    slug = deal.url.split("/product/", 1)[1].split("/", 1)[0].lower()
    slug_words = {w for w in re.split(r"[^a-z0-9]+", slug) if len(w) > 2}
    title_words = {w for w in re.split(r"[^a-z0-9]+", deal.title.lower()) if len(w) > 2}
    return not slug_words or bool(slug_words & title_words)


def preprocess_deals(
    deals: Sequence[RawDeal],
    max_deals: int = 60,
) -> list[RawDeal]:
    """Deduplicate deals across scrapers, apply household category rules, and sort by priority."""
    deduped_by_key: dict[str, RawDeal] = {}

    for deal in deals:
        if not deal.title or not deal.price:
            continue
        if is_non_grocery_noise(deal.title, ""):
            continue
        if deal.store in _NON_SUPERMARKET_RETAILERS:
            continue
        if not _url_matches_title(deal):
            continue
        # Drop deprioritised categories (alcohol, confectionery, baby/pet) unless exceptional value
        if deal.is_deprioritised() and not deal.has_exceptional_value():
            logger.debug("Dropping deprioritised non-exceptional deal: %s", deal.title)
            continue

        key = deal.dedup_key()
        if key in deduped_by_key:
            deduped_by_key[key] = _merge_duplicate_deals(deduped_by_key[key], deal)
        else:
            deduped_by_key[key] = deal

    # Sort: Easy fish highlights first within store tier -> Tesco (0) -> Secondary supermarkets (1) -> Others (2)
    ordered = sorted(
        deduped_by_key.values(),
        key=lambda d: (
            0 if d.is_easy_fish_highlight() else 1,
            d.store_priority_rank(),
            1 if d.is_deprioritised() else 0,
            d.title.lower(),
        ),
    )

    if max_deals > 0 and len(ordered) > max_deals:
        ordered = ordered[:max_deals]

    return ordered


def _strip_outer_markdown_fence(text: str) -> str:
    """Remove accidental outer ```markdown ... ``` wrappers returned by an LLM."""
    cleaned = text.strip()
    fence_match = re.match(
        r"^```(?:markdown|md)?\s*\n(.*?)\n```\s*$",
        cleaned,
        flags=re.DOTALL | re.IGNORECASE,
    )
    if fence_match:
        return fence_match.group(1).strip()
    return cleaned


def _equipment_hint_for_deal(deal: RawDeal) -> str:
    lower = deal.title.lower()

    def has(*words: str) -> bool:
        return any(re.search(rf"\b{re.escape(w)}\b", lower) for w in words)

    if has("salmon", "sea bass", "cod", "haddock", "chicken breast", "thigh", "sausage", "sausages", "bacon", "halloumi"):
        return " `[Two-Drawer Air Fryer / Oven]`"
    if has("brisket", "beef joint", "pork shoulder", "lamb", "stewing", "shin", "chuck", "whole chicken"):
        return " `[Slow Cooker]`"
    return ""


def _format_deal_bullet(deal: RawDeal) -> str:
    fish_badge = "⭐ **EASY FISH PICK** — " if deal.is_easy_fish_highlight() else ""
    price_part = f"**{deal.price}**"
    if deal.original_price:
        price_part += f" *(was {deal.original_price})*"
    if deal.discount_text and deal.discount_text.lower() not in deal.price.lower():
        price_part += f" — {deal.discount_text}"
    if deal.unit_price:
        price_part += f" (`{deal.unit_price}`)"
    if deal.temperature:
        price_part += f" 🔥 {deal.temperature}"

    equip = _equipment_hint_for_deal(deal)
    link_part = f" — [{deal.source}]({deal.url})" if deal.url else f" *({deal.source})*"
    return f"- {fish_badge}**[{deal.store}]** {deal.title}: {price_part}{equip}{link_part}"


def fallback_format_markdown(
    deals: Sequence[RawDeal],
    generated_at: datetime | None = None,
) -> str:
    """Deterministic household-aware Markdown formatter used offline or if Gemini API is unreachable."""
    now = generated_at or datetime.now(UTC)
    ts_str = now.strftime("%Y-%m-%d %H:%M UTC")
    prepared = preprocess_deals(deals)

    lines: list[str] = [
        "# 🛒 Active Supermarket Deals",
        "",
        f"- **Last Updated:** {ts_str}",
        f"- **Primary Supermarket:** {PRIMARY_SUPERMARKET} *(comparison: {', '.join(SECONDARY_SUPERMARKETS)})*",
        f"- **Household Context:** {HOUSEHOLD_CONTEXT['household_notes']}",
        f"- **Weekly Grocery Budget:** £{HOUSEHOLD_CONTEXT['weekly_budget_gbp']}/week | **Kitchen:** {', '.join(HOUSEHOLD_CONTEXT['kitchen_equipment'])}",
        f"- **Curated Deals Count:** {len(prepared)}",
        "",
    ]

    if not prepared:
        lines.append("_No active grocery deals matched household filters in this run._")
        return "\n".join(lines)

    easy_fish = [d for d in prepared if d.is_easy_fish_highlight()]
    if easy_fish:
        lines.append("## 🐟 Easy Fish & Seafood Spotlight")
        lines.append(
            "> Discounted easy-cook fish picks highlighted for quick weeknight air-fryer or oven meals:"
        )
        lines.append("")
        for d in easy_fish:
            lines.append(_format_deal_bullet(d))
        lines.append("")

    category_order: list[tuple[str, str]] = [
        ("Fresh Fish & Seafood", "## 🦐 Other Fish & Seafood"),
        ("Fresh Meat & Poultry", "## 🥩 Fresh Meat & Poultry"),
        ("Fresh Vegetables & Fruit", "## 🥦 Fresh Vegetables & Fruit"),
        ("Dairy & Eggs", "## 🧀 Dairy & Eggs"),
        ("Store-Cupboard Staples", "## 🥫 Store-Cupboard Staples"),
        ("Store-Cupboard Staples & General Groceries", "## 🥫 Store-Cupboard Staples"),
        ("High-Protein & Bulk Snacks", "## 🥜 High-Protein & Bulk Snacks"),
    ]

    grouped: dict[str, list[RawDeal]] = {}
    extras: list[RawDeal] = []

    for deal in prepared:
        if deal.is_easy_fish_highlight():
            continue
        if deal.is_deprioritised():
            extras.append(deal)
            continue
        heading = "## 🥫 Store-Cupboard Staples"
        for cat_key, cat_heading in category_order:
            if deal.category_hint == cat_key:
                heading = cat_heading
                break
        grouped.setdefault(heading, []).append(deal)

    seen_headings: list[str] = []
    for _, heading in category_order:
        if heading not in seen_headings:
            seen_headings.append(heading)

    for heading in seen_headings:
        items = grouped.get(heading)
        if not items:
            continue
        lines.append(heading)
        for d in items:
            lines.append(_format_deal_bullet(d))
        lines.append("")

    if extras:
        lines.append("## 📦 Exceptional Multi-Buy Extras")
        for d in extras:
            lines.append(_format_deal_bullet(d))
        lines.append("")

    return "\n".join(lines).strip()


class GeminiNormaliser:
    """Normalises and deduplicates raw supermarket deals into Markdown via the free Gemini API."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        fallback_models: Sequence[str] = DEFAULT_GEMINI_MODELS,
        genai_client: Any | None = None,
        generate_fn: Callable[[str, str, str], str] | None = None,
        list_models_fn: Callable[[], Sequence[str]] | None = None,
        max_retries_per_model: int = 4,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.api_key = (
            api_key
            if api_key is not None
            else (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
        )
        configured_model = (model or os.environ.get("GEMINI_MODEL") or "").strip()
        models_chain: list[str] = []
        if configured_model:
            models_chain.append(configured_model)
        for m in fallback_models:
            if m not in models_chain:
                models_chain.append(m)
        self.models = models_chain

        self._client = genai_client
        self._list_models_fn = list_models_fn
        self._generate_fn = generate_fn
        self.max_retries_per_model = max(0, max_retries_per_model)
        self._sleep = sleep_fn

    def build_user_prompt(
        self,
        deals: Sequence[RawDeal],
        generated_at: datetime | None = None,
    ) -> str:
        """Construct the JSON-backed user prompt sent to Gemini."""
        now = generated_at or datetime.now(UTC)
        ts_str = now.strftime("%Y-%m-%d %H:%M UTC")
        serialised = [d.to_dict() for d in deals]
        return (
            f"Current Run Timestamp: {ts_str}\n"
            f"Total Pre-Filtered Candidate Deals: {len(serialised)}\n\n"
            "Deduplicate, filter according to the household rules, and format the following "
            "raw UK supermarket deals JSON payload into the `Active Supermarket Deals` Markdown document:\n\n"
            f"{json.dumps(serialised, ensure_ascii=False, indent=2)}"
        )

    def _discover_models(self, exclude: Sequence[str]) -> list[str]:
        """List live Gemini models that support generateContent (flash tiers first, newest first)."""
        if self._list_models_fn is not None:
            names = list(self._list_models_fn())
        else:
            if not self.api_key:
                return []
            url = "https://generativelanguage.googleapis.com/v1beta/models?pageSize=200&key=" + urllib.parse.quote(self.api_key)
            try:
                with urllib.request.urlopen(url, timeout=30) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
            except Exception as exc:  # noqa: BLE001
                logger.warning("Could not list Gemini models: %s", exc)
                return []
            names = [
                str(m.get("name", "")).removeprefix("models/")
                for m in payload.get("models", [])
                if "generateContent" in (m.get("supportedGenerationMethods") or [])
            ]
        candidates = [
            n for n in names
            if "flash" in n and n not in exclude
            and not re.search(r"image|tts|audio|live|thinking|embedding|robotics|preview-\d", n)
        ]
        # Prefer lite, then newest version number.
        def sort_key(n: str) -> tuple[int, float]:
            m = re.search(r"gemini-(\d+(?:\.\d+)?)", n)
            return (0 if "lite" in n else 1, -(float(m.group(1)) if m else 0.0))

        found = sorted(candidates, key=sort_key)[:4]
        logger.info("Discovered Gemini models to try: %s", found)
        return found

    def _call_sdk_or_rest(self, model_name: str, system_prompt: str, user_prompt: str) -> str:
        """Invoke Gemini via google-genai SDK if available, else REST v1beta generateContent."""
        if self._generate_fn is not None:
            return self._generate_fn(model_name, system_prompt, user_prompt)

        if self._client is not None:
            if _genai_types is not None:
                cfg = _genai_types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    temperature=0.2,
                )
            else:
                cfg = {"system_instruction": system_prompt, "temperature": 0.2}
            response = self._client.models.generate_content(
                model=model_name,
                contents=user_prompt,
                config=cfg,
            )
            return str(getattr(response, "text", "") or "").strip()

        if not self.api_key:
            raise ValueError(
                "GEMINI_API_KEY environment variable is required to call the Gemini API."
            )

        if _genai_sdk is not None and _genai_types is not None:
            client = _genai_sdk.Client(api_key=self.api_key)
            self._client = client
            response = client.models.generate_content(
                model=model_name,
                contents=user_prompt,
                config=_genai_types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    temperature=0.2,
                ),
            )
            return str(getattr(response, "text", "") or "").strip()

        # Pure-stdlib REST fallback to Gemini Developer API v1beta
        encoded_model = urllib.parse.quote(model_name, safe="-_.")
        endpoint = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{encoded_model}:generateContent?key={urllib.parse.quote(self.api_key)}"
        )
        body_bytes = json.dumps(
            {
                "systemInstruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": {"temperature": 0.2},
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            endpoint,
            data=body_bytes,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        candidates = payload.get("candidates") or []
        if not candidates:
            return ""
        parts = (candidates[0].get("content") or {}).get("parts") or []
        return "".join(str(p.get("text", "")) for p in parts).strip()

    def normalise_deals(
        self,
        raw_deals: Sequence[RawDeal],
        max_deals: int = 60,
        allow_fallback_on_error: bool = True,
        generated_at: datetime | None = None,
    ) -> str:
        """Pre-filter, deduplicate, and format deals into Markdown using Gemini free-tier models."""
        prepared = preprocess_deals(raw_deals, max_deals=max_deals)
        if not prepared:
            logger.warning("No candidate deals remain after preprocessing.")
            return fallback_format_markdown([], generated_at=generated_at)

        user_prompt = self.build_user_prompt(prepared, generated_at=generated_at)
        last_error: Exception | None = None

        pending = list(self.models)
        tried: list[str] = []
        discovered = False
        while pending:
            model_name = pending.pop(0)
            tried.append(model_name)
            for attempt in range(self.max_retries_per_model + 1):
                try:
                    logger.info(
                        "Calling Gemini model '%s' with %d candidate deals (attempt %d)...",
                        model_name,
                        len(prepared),
                        attempt + 1,
                    )
                    raw_output = self._call_sdk_or_rest(
                        model_name,
                        SYSTEM_INSTRUCTION,
                        user_prompt,
                    )
                    cleaned = _strip_outer_markdown_fence(raw_output)
                    if cleaned:
                        return cleaned
                    raise RuntimeError(f"Empty response returned by Gemini model {model_name}")
                except ValueError:
                    # Missing API key error when no fallback requested
                    if not allow_fallback_on_error:
                        raise
                    last_error = ValueError("GEMINI_API_KEY is not set")
                    break
                except Exception as exc:  # noqa: BLE001
                    last_error = exc
                    err_str = str(exc).lower()
                    is_not_found = "404" in err_str or "not found" in err_str
                    if is_not_found:
                        logger.warning(
                            "Model '%s' unavailable (%s); trying next fallback model.",
                            model_name,
                            exc,
                        )
                        break
                    if attempt < self.max_retries_per_model:
                        wait_s = min(30.0, 3.0 * 2.0**attempt)
                        logger.warning(
                            "Gemini call on '%s' failed (%s); retrying in %.1fs...",
                            model_name,
                            exc,
                            wait_s,
                        )
                        self._sleep(wait_s)
                    else:
                        logger.warning(
                            "Exhausted retries for Gemini model '%s': %s",
                            model_name,
                            exc,
                        )

            if not pending and not discovered and self.api_key:
                discovered = True
                pending = self._discover_models(tried)

        if allow_fallback_on_error:
            logger.warning(
                "Falling back to deterministic local Markdown formatter (last Gemini error: %s)",
                last_error,
            )
            return fallback_format_markdown(prepared, generated_at=generated_at)

        assert last_error is not None
        raise last_error
