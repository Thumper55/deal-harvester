"""Comprehensive pytest unit tests with mock HTML, RSS XML, and JSON payloads."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from src.drive_sync.gdocs_updater import (
    GMAIL_PROMOS_END_MARKER,
    GMAIL_PROMOS_START_MARKER,
    SCRAPED_DEALS_END_MARKER,
    SCRAPED_DEALS_START_MARKER,
    AppsScriptWebhookUpdater,
    GoogleDocsUpdater,
    build_replace_body_requests,
    create_deals_updater,
    extract_document_text_and_end_index,
    merge_scraped_with_existing_doc,
    parse_service_account_info,
)
from src.main import main as cli_main
from src.main import run_pipeline
from src.models import RawDeal, canonicalise_store
from src.normaliser.gemini_normaliser import (
    SYSTEM_INSTRUCTION,
    GeminiNormaliser,
    preprocess_deals,
)
from src.scrapers._http_html import PoliteHttpClient, SimpleHttpResponse
from src.scrapers.hUKD_scraper import HUKDScraper, parse_hukd_html, parse_hukd_rss
from src.scrapers.trolley_scraper import (
    TrolleyScraper,
    parse_trolley_api_json,
    parse_trolley_html,
)

FIXED_NOW = datetime(2026, 12, 6, 6, 0, tzinfo=UTC)

# ---------------------------------------------------------------------------
# Realistic Mock HTML, RSS XML, and JSON Payloads
# ---------------------------------------------------------------------------

MOCK_TROLLEY_HTML = """<!DOCTYPE html>
<html lang="en-GB">
<head>
  <title>Supermarket Deals - Trolley.co.uk</title>
  <script type="application/ld+json">
  {
    "@context": "https://schema.org",
    "@type": "ItemList",
    "itemListElement": [
      {
        "@type": "ListItem",
        "position": 1,
        "item": {
          "@type": "Product",
          "name": "Lurpak Slightly Salted Spreadable Butter 400g",
          "url": "/product/lurpak-slightly-salted/LRP400",
          "offers": {
            "@type": "Offer",
            "price": "2.75",
            "priceCurrency": "GBP",
            "description": "Save £1.25",
            "seller": {"@type": "Organization", "name": "Ocado"}
          }
        }
      }
    ]
  }
  </script>
</head>
<body>
  <div class="deals-grid">
    <div class="product-item" data-id="SAL240">
      <img src="/imgs/stores/tesco.svg" alt="Tesco" />
      <div class="_brand">Tesco Finest</div>
      <div class="_desc"><a href="/product/tesco-finest-salmon-fillets/SAL240">Scottish Salmon Fillets</a></div>
      <div class="_size">240g</div>
      <div class="_price">£3.50</div>
      <div class="_was">£5.25</div>
      <div class="_promo">Clubcard Price</div>
      <div class="_per-item">£14.58 per kg</div>
    </div>

    <div class="product-item" data-id="CHK640">
      <span class="_store">Sainsbury's</span>
      <div class="_brand">Sainsbury's</div>
      <div class="_desc"><a href="/product/sainsburys-chicken-breast/CHK640">British Chicken Breast Fillets</a></div>
      <div class="_size">640g</div>
      <div class="_price">£4.25</div>
      <div class="_was">£5.50</div>
      <div class="offer-badge">With Nectar</div>
      <div class="_per-item">£6.64/kg</div>
    </div>

    <div class="product-item" data-id="GRN720">
      <span class="_store">Tesco</span>
      <div class="_brand">Grenade</div>
      <div class="_desc"><a href="/product/grenade-protein-bar-multipack/GRN720">High Protein Bar Selection Box 12x60g</a></div>
      <div class="_price">£15.00</div>
      <div class="_was">£24.00</div>
      <div class="_promo">Clubcard Save £9.00</div>
    </div>

    <!-- Non-grocery noise that must be ignored -->
    <div class="product-item" data-id="NOISE1">
      <span class="_store">Tesco</span>
      <div class="_desc"><a href="/product/tesco-mobile-sim/NOISE1">Tesco Mobile SIM Only 50GB Contract</a></div>
      <div class="_price">£10.00</div>
    </div>
  </div>
</body>
</html>
"""

MOCK_TROLLEY_JSON_PAYLOAD: dict[str, Any] = {
  "status": "success",
  "data": {
    "products": {
      "pagination": {"page": 1, "per_page": 20, "total_items": 3, "total_pages": 1},
      "items": [
        {
          "product_id": "AVO004",
          "name": "Ripe & Ready Large Avocados 4 Pack",
          "brand": "Tesco",
          "size": "4 pack",
          "price": 2.20,
          "was_price": 3.00,
          "price_per_item": "55p each",
          "promos": [{"store_name": "Tesco", "promo": "Clubcard Price"}],
          "url": "/product/tesco-ripe-avocados/AVO004",
        },
        {
          "product_id": "DOG999",
          "name": "Pedigree Dentastix Daily Dental Sticks for Dogs",
          "brand": "Pedigree",
          "size": "270g",
          "price": 1.80,
          "was_price": 2.00,
          "promos": [{"store_name": "Asda", "promo": "Save 20p"}],
          "url": "/product/pedigree-dentastix/DOG999",
        },
      ],
    }
  },
}

MOCK_HUKD_RSS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:pepper="http://www.hotukdeals.com/rss/pepper">
  <channel>
    <title>HotUKDeals - Groceries</title>
    <item>
      <title>385° - Tesco Finest Scottish Salmon Fillets 240g £3.50 (was £5.25) with Clubcard @ Tesco</title>
      <link>https://www.hotukdeals.com/deals/tesco-finest-salmon-fillets-44001</link>
      <pubDate>Sun, 06 Dec 2026 05:30:00 +0000</pubDate>
      <category>Groceries</category>
      <pepper:merchant name="Tesco" price="£3.50" />
      <description><![CDATA[<p>Great easy air fryer salmon deal at Tesco with Clubcard.</p>]]></description>
    </item>
    <item>
      <title>240° - Roasted Pistachios &amp; Mixed Nuts 1kg £7.50 (was £11.00) @ Morrisons</title>
      <link>https://www.hotukdeals.com/deals/morrisons-pistachios-mixed-nuts-44002</link>
      <pubDate>Sun, 06 Dec 2026 05:15:00 +0000</pubDate>
      <category>Groceries</category>
      <description><![CDATA[<p>Bulk high-protein snack bag reduced in store &amp; online.</p>]]></description>
    </item>
    <item>
      <title>[EXPIRED] 190° - Free Range Large Eggs 12 Pack £1.50 @ Asda</title>
      <link>https://www.hotukdeals.com/deals/expired-eggs-44003</link>
      <category>Groceries</category>
      <description>Deal has ended.</description>
    </item>
    <item>
      <title>95° - Pampers Baby Dry Nappies Size 4 £8.50 (was £9.50) @ Tesco</title>
      <link>https://www.hotukdeals.com/deals/pampers-nappies-44004</link>
      <category>Groceries</category>
      <description>Standard small baby aisle reduction.</description>
    </item>
    <item>
      <title>610° - Baileys Original Irish Cream 1 Litre £9.50 (was £22.00 - 56% off with Clubcard) @ Tesco</title>
      <link>https://www.hotukdeals.com/deals/baileys-1l-tesco-44005</link>
      <category>Groceries</category>
      <description>Exceptional >50% off festive Clubcard deal.</description>
    </item>
  </channel>
</rss>
"""

MOCK_HUKD_HTML = """<!DOCTYPE html>
<html>
<body>
  <article class="thread cept-thread-item">
    <span class="cept-vote-temp">312°</span>
    <h2 class="thread-title">
      <a href="/deals/tesco-beef-brisket-joint-44100">Tesco British Beef Brisket Joint 1kg</a>
    </h2>
    <span class="thread-price">£6.50</span>
    <del class="mute--text">£9.50</del>
    <span class="cept-merchant-name">Tesco</span>
    <div class="userHtml-content">Half price / Clubcard Price - ideal for slow cooker batch prep.</div>
  </article>

  <article class="thread thread--expired">
    <h2 class="thread-title"><a href="/deals/old-milk">Cravendale Milk 2L £1.20</a></h2>
    <span class="thread-price">£1.20</span>
  </article>

  <article class="thread">
    <div data-vue2='{"props":{"thread":{"title":"King Prawns Raw Peeled 300g with Nectar","price":3.25,"nextBestPrice":5.00,"temperature":275,"isExpired":false,"url":"/deals/sainsburys-king-prawns-44101","merchant":{"merchantName":"Sainsburys"}}}}'></div>
  </article>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# 1. Trolley.co.uk HTML, JSON-LD & API JSON Parser Tests
# ---------------------------------------------------------------------------


def test_parse_trolley_html_extracts_cards_and_json_ld_while_filtering_noise() -> None:
    deals = parse_trolley_html(MOCK_TROLLEY_HTML)
    titles = [d.title for d in deals]

    assert len(deals) == 4
    assert any("Scottish Salmon Fillets" in t for t in titles)
    assert any("Chicken Breast Fillets" in t for t in titles)
    assert any("High Protein Bar Selection Box" in t for t in titles)
    assert any("Lurpak Slightly Salted" in t for t in titles)
    # Non-grocery Tesco Mobile SIM must be excluded
    assert not any("SIM Only" in t for t in titles)

    salmon = next(d for d in deals if "Salmon" in d.title)
    assert salmon.store == "Tesco"
    assert salmon.price == "£3.50"
    assert salmon.original_price == "£5.25"
    assert salmon.discount_text == "Clubcard Price"
    assert salmon.unit_price == "£14.58 per kg"
    assert salmon.is_easy_fish_highlight() is True
    assert salmon.url == "https://www.trolley.co.uk/product/tesco-finest-salmon-fillets/SAL240"


def test_parse_trolley_api_json_handles_structured_items() -> None:
    deals = parse_trolley_api_json(MOCK_TROLLEY_JSON_PAYLOAD)
    assert len(deals) == 2

    avocados = next(d for d in deals if "Avocados" in d.title)
    assert avocados.store == "Tesco"
    assert avocados.price == "£2.20"
    assert avocados.original_price == "£3.00"
    assert avocados.discount_text == "Clubcard Price"
    assert avocados.unit_price == "55p each"

    dog_sticks = next(d for d in deals if "Dentastix" in d.title)
    assert dog_sticks.is_deprioritised() is True
    assert dog_sticks.has_exceptional_value() is False


# ---------------------------------------------------------------------------
# 2. HotUKDeals RSS XML & HTML/Vue Parser Tests
# ---------------------------------------------------------------------------


def test_parse_hukd_rss_skips_expired_and_extracts_temperatures_and_stores() -> None:
    deals = parse_hukd_rss(MOCK_HUKD_RSS_XML)
    # 5 items in XML minus 1 [EXPIRED] = 4 RawDeals
    assert len(deals) == 4

    salmon = next(d for d in deals if "Salmon" in d.title)
    assert salmon.store == "Tesco"
    assert salmon.price == "£3.50"
    assert salmon.original_price == "£5.25"
    assert salmon.temperature == "385°"
    assert "with Clubcard" in (salmon.discount_text or "")

    pistachios = next(d for d in deals if "Pistachios" in d.title)
    assert pistachios.store == "Morrisons"
    assert pistachios.category_hint == "High-Protein & Bulk Snacks"


def test_parse_hukd_html_supports_dom_cards_and_vue_json_and_skips_expired() -> None:
    deals = parse_hukd_html(MOCK_HUKD_HTML)
    assert len(deals) == 2

    brisket = next(d for d in deals if "Brisket" in d.title)
    assert brisket.store == "Tesco"
    assert brisket.price == "£6.50"
    assert brisket.original_price == "£9.50"
    assert brisket.temperature == "312°"

    prawns = next(d for d in deals if "King Prawns" in d.title)
    assert prawns.store == "Sainsbury's"
    assert prawns.price == "£3.25"
    assert prawns.original_price == "£5.00"
    assert prawns.temperature == "275°"
    assert prawns.is_easy_fish_highlight() is True


# ---------------------------------------------------------------------------
# 3. PoliteHttpClient Tests (robots.txt, rate-limit, anti-bot stop, 429 retry)
# ---------------------------------------------------------------------------


def test_polite_http_client_respects_robots_and_rate_limits_and_stops_on_challenge() -> None:
    slept: list[float] = []
    calls: list[str] = []

    def fake_transport(url: str, headers: dict[str, str], timeout: float) -> SimpleHttpResponse:
        calls.append(url)
        assert "DealHarvesterBot" in headers["User-Agent"]
        if url.endswith("/robots.txt"):
            return SimpleHttpResponse(
                status_code=200,
                text="User-agent: *\nDisallow: /private-offers/\n",
                url=url,
            )
        if "/private-offers/" in url:
            pytest.fail("Crawler must not fetch URLs disallowed by robots.txt")
        if "/challenge" in url:
            return SimpleHttpResponse(
                status_code=403,
                text="<html><title>Just a moment...</title><div>Verify you are human</div></html>",
                url=url,
            )
        if "/rate-limited" in url and calls.count(url) == 1:
            return SimpleHttpResponse(
                status_code=429,
                text="Too Many Requests",
                url=url,
                headers={"retry-after": "3"},
            )
        return SimpleHttpResponse(status_code=200, text="<html>OK</html>", url=url)

    client = PoliteHttpClient(
        min_delay_seconds=1.5,
        max_retries=1,
        sleep_fn=slept.append,
        transport_fn=fake_transport,
    )

    assert client.get_text("https://example.co.uk/private-offers/secret") is None
    assert client.get_text("https://example.co.uk/deals") == "<html>OK</html>"
    assert client.get_text("https://example.co.uk/challenge") is None
    assert client.get_text("https://example.co.uk/rate-limited") == "<html>OK</html>"
    # Rate limiting + 3s Retry-After must have triggered polite sleeps
    assert any(delay >= 3.0 for delay in slept)


# ---------------------------------------------------------------------------
# 4. Preprocessing, Deduplication & Household Rules Tests
# ---------------------------------------------------------------------------


def test_preprocess_deals_deduplicates_cross_source_and_enforces_household_rules() -> None:
    trolley_deals = parse_trolley_html(MOCK_TROLLEY_HTML) + parse_trolley_api_json(
        MOCK_TROLLEY_JSON_PAYLOAD
    )
    hukd_deals = parse_hukd_rss(MOCK_HUKD_RSS_XML)

    prepared = preprocess_deals([*trolley_deals, *hukd_deals])

    # Salmon appeared in BOTH Trolley and HUKD at £3.50 -> must deduplicate into 1 enriched item
    salmon_matches = [d for d in prepared if "Salmon" in d.title]
    assert len(salmon_matches) == 1
    merged_salmon = salmon_matches[0]
    assert merged_salmon.source == "trolley+hotukdeals"
    assert merged_salmon.unit_price == "£14.58 per kg"  # Preserved from Trolley
    assert merged_salmon.temperature == "385°"  # Enriched from HUKD

    # Easy fish highlight at Tesco must rank #1
    assert prepared[0] == merged_salmon

    # Routine baby/pet deals (Pampers ~10% off, Dentastix 10% off) must be filtered out
    assert not any("Pampers" in d.title for d in prepared)
    assert not any("Dentastix" in d.title for d in prepared)

    # Exceptional >50% off + 610° Baileys deal IS kept as an exceptional extra
    assert any("Baileys" in d.title for d in prepared)


def test_canonicalise_store_normalises_uk_supermarket_variants() -> None:
    assert canonicalise_store("tesco groceries") == "Tesco"
    assert canonicalise_store(None, "Half price with Clubcard") == "Tesco"
    assert canonicalise_store("Sainsburys") == "Sainsbury's"
    assert canonicalise_store("Morrisons.com") == "Morrisons"
    assert canonicalise_store("ocado") == "Ocado"


# ---------------------------------------------------------------------------
# 5. Gemini Normaliser (Mocked API, Model Fallback & Offline Formatter) Tests
# ---------------------------------------------------------------------------


def test_gemini_normaliser_calls_model_and_strips_code_fences() -> None:
    captured_calls: list[tuple[str, str, str]] = []

    def fake_generate(model: str, system_prompt: str, user_prompt: str) -> str:
        captured_calls.append((model, system_prompt, user_prompt))
        payload_start = user_prompt.index("[")
        parsed_json = json.loads(user_prompt[payload_start:])
        assert any(item.get("easy_fish_highlight") is True for item in parsed_json)
        return "```markdown\n# 🛒 Active Supermarket Deals\n\n## 🐟 Easy Fish Spotlight\n- **[Tesco]** Scottish Salmon Fillets: **£3.50**\n```"

    normaliser = GeminiNormaliser(
        api_key="fake-key",
        model="gemini-2.5-flash-preview",
        generate_fn=fake_generate,
    )
    deals = parse_trolley_html(MOCK_TROLLEY_HTML)
    md = normaliser.normalise_deals(deals, generated_at=FIXED_NOW)

    assert len(captured_calls) == 1
    assert captured_calls[0][0] == "gemini-2.5-flash-preview"
    assert "£150/week" in captured_calls[0][1]
    assert "Two-drawer air fryer" in captured_calls[0][1]
    assert md.startswith("# 🛒 Active Supermarket Deals")
    assert "```" not in md


def test_gemini_normaliser_falls_back_to_flash_lite_on_404_and_deterministic_on_total_failure() -> None:
    attempted_models: list[str] = []

    def flaky_generate(model: str, sys_p: str, usr_p: str) -> str:
        attempted_models.append(model)
        if model == "gemini-2.5-flash-preview":
            raise RuntimeError("404 Model gemini-2.5-flash-preview not found")
        return "# 🛒 Active Supermarket Deals\n\nNormalised by gemini-2.0-flash-lite"

    norm = GeminiNormaliser(
        api_key="fake-key",
        model="gemini-2.5-flash-preview",
        fallback_models=("gemini-2.5-flash-preview", "gemini-2.0-flash-lite"),
        generate_fn=flaky_generate,
        sleep_fn=lambda _: None,
    )
    deals = parse_trolley_html(MOCK_TROLLEY_HTML)
    result = norm.normalise_deals(deals, generated_at=FIXED_NOW)

    assert attempted_models == ["gemini-2.5-flash-preview", "gemini-2.0-flash-lite"]
    assert "gemini-2.0-flash-lite" in result

    # When no API key is provided and fallback is enabled, deterministic Markdown is produced
    offline_norm = GeminiNormaliser(api_key="", sleep_fn=lambda _: None)
    offline_md = offline_norm.normalise_deals(deals, generated_at=FIXED_NOW)
    assert "## 🐟 Easy Fish & Seafood Spotlight" in offline_md
    assert "⭐ **EASY FISH PICK**" in offline_md
    assert "## 🥜 High-Protein & Bulk Snacks" in offline_md
    assert "[Two-Drawer Air Fryer / Oven]" in offline_md

    # When allow_fallback_on_error=False and key is missing, ValueError is raised
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        offline_norm.normalise_deals(deals, allow_fallback_on_error=False)


def test_system_instruction_encodes_all_household_constraints() -> None:
    assert "10%" in SYSTEM_INSTRUCTION
    assert "snacks heavily" in SYSTEM_INSTRUCTION
    assert "salmon fillets" in SYSTEM_INSTRUCTION
    assert "£150/week" in SYSTEM_INSTRUCTION
    assert "Two-drawer air fryer" in SYSTEM_INSTRUCTION
    assert "Tesco" in SYSTEM_INSTRUCTION


# ---------------------------------------------------------------------------
# 6. Google Docs Sync & Gmail Clubcard Section Co-existence Tests
# ---------------------------------------------------------------------------


def test_merge_scraped_with_existing_doc_preserves_gmail_clubcard_section() -> None:
    existing_doc = (
        f"{SCRAPED_DEALS_START_MARKER}\nOld scraped deals\n{SCRAPED_DEALS_END_MARKER}\n\n"
        f"---\n\n"
        f"{GMAIL_PROMOS_START_MARKER}\n"
        "## 📧 Personal Tesco Clubcard & Supermarket Email Offers\n"
        "- £6 off when you spend £50 at Tesco (Expires 2026-12-14)\n"
        f"{GMAIL_PROMOS_END_MARKER}\n"
    )
    merged = merge_scraped_with_existing_doc(
        scraped_markdown="# 🛒 Active Supermarket Deals\n\n- Fresh Salmon £3.50",
        existing_doc_text=existing_doc,
        preserve_gmail_section=True,
    )

    assert "Old scraped deals" not in merged
    assert "Fresh Salmon £3.50" in merged
    assert "£6 off when you spend £50 at Tesco" in merged
    assert merged.count(SCRAPED_DEALS_START_MARKER) == 1
    assert merged.count(GMAIL_PROMOS_START_MARKER) == 1


def test_build_replace_body_requests_handles_empty_and_populated_google_docs() -> None:
    # Brand-new empty Google Doc has endIndex=2; deleting range [1, 1) would fail with HTTP 400
    empty_reqs = build_replace_body_requests("Hello Deals", current_end_index=2)
    assert len(empty_reqs) == 1
    assert empty_reqs[0] == {"insertText": {"location": {"index": 1}, "text": "Hello Deals"}}

    # Populated Google Doc with endIndex=120 deletes [1, 119) then inserts at 1
    pop_reqs = build_replace_body_requests("Updated Deals", current_end_index=120)
    assert len(pop_reqs) == 2
    assert pop_reqs[0] == {
        "deleteContentRange": {"range": {"startIndex": 1, "endIndex": 119}}
    }
    assert pop_reqs[1] == {
        "insertText": {"location": {"index": 1}, "text": "Updated Deals"}
    }


def test_parse_service_account_info_accepts_raw_and_base64_json() -> None:
    sample_sa = {"type": "service_account", "client_email": "bot@test.iam.gserviceaccount.com"}
    raw_str = json.dumps(sample_sa)
    b64_str = base64.b64encode(raw_str.encode("utf-8")).decode("ascii")

    assert parse_service_account_info(raw_secret=raw_str)["client_email"] == sample_sa["client_email"]
    assert parse_service_account_info(raw_secret=b64_str)["client_email"] == sample_sa["client_email"]


def test_google_docs_updater_executes_atomic_batch_update_preserving_gmail_promos() -> None:
    existing_body_text = (
        f"{GMAIL_PROMOS_START_MARKER}\n"
        "## 📧 Personal Tesco Clubcard & Supermarket Email Offers\n"
        "- Bonus 200 Clubcard points on Fresh Fish\n"
        f"{GMAIL_PROMOS_END_MARKER}\n"
    )
    fake_doc_resource = {
        "documentId": "doc-123",
        "body": {
            "content": [
                {"endIndex": 1},
                {
                    "startIndex": 1,
                    "endIndex": len(existing_body_text) + 1,
                    "paragraph": {
                        "elements": [{"textRun": {"content": existing_body_text}}]
                    },
                },
            ]
        },
    }

    extracted_txt, end_idx = extract_document_text_and_end_index(fake_doc_resource)
    assert "Bonus 200 Clubcard points" in extracted_txt
    assert end_idx == len(existing_body_text) + 1

    mock_docs_service = MagicMock()
    mock_docs_service.documents.return_value.get.return_value.execute.return_value = (
        fake_doc_resource
    )
    mock_docs_service.documents.return_value.batchUpdate.return_value.execute.return_value = {
        "documentId": "doc-123"
    }

    updater = GoogleDocsUpdater(doc_id="doc-123", docs_service=mock_docs_service)
    summary = updater.update_deals_document("# 🛒 Active Supermarket Deals\n- Tesco Salmon £3.50")

    assert summary["documentId"] == "doc-123"
    batch_call_kwargs = (
        mock_docs_service.documents.return_value.batchUpdate.call_args.kwargs
    )
    sent_requests = batch_call_kwargs["body"]["requests"]
    assert sent_requests[0]["deleteContentRange"]["range"] == {
        "startIndex": 1,
        "endIndex": len(existing_body_text),
    }
    inserted_text = sent_requests[1]["insertText"]["text"]
    assert "Tesco Salmon £3.50" in inserted_text
    assert "Bonus 200 Clubcard points on Fresh Fish" in inserted_text


# ---------------------------------------------------------------------------
# 7. End-to-End Orchestrator (`src/main.py`) Tests
# ---------------------------------------------------------------------------


def test_run_pipeline_continues_if_one_scraper_fails_and_writes_output_file(
    tmp_path: Path,
) -> None:
    failing_trolley = MagicMock(spec=TrolleyScraper)
    failing_trolley.fetch_deals.side_effect = RuntimeError("Trolley temporary timeout")

    working_hukd = MagicMock(spec=HUKDScraper)
    working_hukd.fetch_deals.return_value = parse_hukd_rss(MOCK_HUKD_RSS_XML)

    mock_updater = MagicMock(spec=GoogleDocsUpdater)
    mock_updater.update_deals_document.return_value = {"documentId": "doc-live-999"}

    out_md = tmp_path / "deals_latest.md"
    res = run_pipeline(
        dry_run=False,
        offline_fallback=True,
        output_file=out_md,
        trolley_scraper=failing_trolley,
        hukd_scraper=working_hukd,
        gdocs_updater=mock_updater,
    )

    assert res.trolley_count == 0
    assert res.hukd_count == 4
    assert res.synced_to_gdocs is True
    assert res.document_id == "doc-live-999"
    assert out_md.is_file()
    assert "Scottish Salmon Fillets" in out_md.read_text(encoding="utf-8")


def test_run_pipeline_skips_gdocs_overwrite_when_zero_deals_collected() -> None:
    empty_trolley = MagicMock(spec=TrolleyScraper)
    empty_trolley.fetch_deals.return_value = []
    empty_hukd = MagicMock(spec=HUKDScraper)
    empty_hukd.fetch_deals.return_value = []
    mock_updater = MagicMock(spec=GoogleDocsUpdater)

    res = run_pipeline(
        dry_run=False,
        offline_fallback=True,
        trolley_scraper=empty_trolley,
        hukd_scraper=empty_hukd,
        gdocs_updater=mock_updater,
    )

    assert res.synced_to_gdocs is False
    mock_updater.update_deals_document.assert_not_called()


def test_cli_main_dry_run_offline_smoke(tmp_path: Path) -> None:
    out_file = tmp_path / "smoke.md"
    exit_code = cli_main(
        [
            "--dry-run",
            "--offline-fallback",
            "--skip-trolley",
            "--skip-hukd",
            "--output-file",
            str(out_file),
        ]
    )
    assert exit_code == 0
    assert out_file.is_file()
    assert "# 🛒 Active Supermarket Deals" in out_file.read_text(encoding="utf-8")


def test_apps_script_webhook_updater_posts_markdown_and_handles_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[tuple[str, dict[str, Any]]] = []

    def fake_post(url: str, payload: dict[str, Any], timeout: float) -> tuple[int, str]:
        captured.append((url, payload))
        return 200, json.dumps({"ok": True, "documentId": "doc-webhook-1", "charactersWritten": 42})

    updater = AppsScriptWebhookUpdater(
        webhook_url="https://script.google.com/macros/s/abc/exec",
        webhook_secret="super-secret",
        post_fn=fake_post,
    )
    res = updater.update_deals_document("# 🛒 Active Supermarket Deals\n- Tesco Salmon £3.50")
    assert res["documentId"] == "doc-webhook-1"
    assert captured[0][0] == "https://script.google.com/macros/s/abc/exec"
    assert captured[0][1]["secret"] == "super-secret"
    assert captured[0][1]["preserve_gmail_section"] is True

    # Helpful error if Web App was deployed without "Who has access: Anyone"
    html_updater = AppsScriptWebhookUpdater(
        webhook_url="https://script.google.com/macros/s/abc/exec",
        webhook_secret="super-secret",
        post_fn=lambda u, p, t: (200, "<!DOCTYPE html><html>Sign in</html>"),
    )
    with pytest.raises(RuntimeError, match="Anyone"):
        html_updater.update_deals_document("Deals")

    # Factory selects AppsScriptWebhookUpdater when APPS_SCRIPT_WEBHOOK_URL is set
    monkeypatch.setenv("APPS_SCRIPT_WEBHOOK_URL", "https://script.google.com/macros/s/xyz/exec")
    assert isinstance(create_deals_updater(), AppsScriptWebhookUpdater)
    monkeypatch.delenv("APPS_SCRIPT_WEBHOOK_URL")
    assert isinstance(create_deals_updater(), GoogleDocsUpdater)


def test_preprocess_drops_non_food_and_non_supermarket_and_misaligned_items() -> None:
    from src.normaliser.gemini_normaliser import preprocess_deals

    deals = [
        RawDeal(title="Bic Miss Soleil Disposable Women's Razors 4", store="Tesco", price="£2.05", source="trolley"),
        RawDeal(title="Persil Colour Laundry Washing Liquid 53 Wash", store="Tesco", price="£6.50", source="hotukdeals"),
        RawDeal(title="Big Peat Whisky 70cl", store="Amazon", price="£34.99", source="hotukdeals"),
        RawDeal(
            title="M&S 8x Inlet Valve for Tractor", store="M&S", price="£49.99", source="trolley",
            url="https://www.trolley.co.uk/product/m-s-fairtrade-gold-decaf-instant-coffee/FCO855",
        ),
        RawDeal(
            title="Sainsbury's Pitted Black Olives", store="Sainsbury's", price="£22.95", source="trolley",
            url="https://www.trolley.co.uk/product/m-s-select-farms-2-british-outdoor-bred-gammon-steaks-unsmoked/VZS311",
        ),
        RawDeal(title="Tesco Salmon Fillets 240g", store="Tesco", price="£3.00", source="trolley"),
    ]
    kept = preprocess_deals(deals)
    assert [d.title for d in kept] == ["Tesco Salmon Fillets 240g"]


def test_category_ignores_description_and_equipment_hint_uses_word_boundaries() -> None:
    from src.models import infer_category
    from src.normaliser.gemini_normaliser import _equipment_hint_for_deal

    assert infer_category("Pringles 165g", "Sour cream, salmon flavour") == "High-Protein & Bulk Snacks"
    assert infer_category("Cadbury Dairy Milk Chocolate Bar 850g") == "Deprioritised (Confectionery)"
    assert infer_category("Tawny Port 75cl") == "Deprioritised (Alcohol)"
    washing = RawDeal(title="Washing up liquid", store="Tesco", price="£1", source="trolley")
    assert _equipment_hint_for_deal(washing) == ""


def test_gemini_normaliser_discovers_live_models_when_defaults_404() -> None:
    attempted: list[str] = []

    def gen(model: str, sys_p: str, usr_p: str) -> str:
        attempted.append(model)
        if model != "gemini-9-flash-lite":
            raise RuntimeError("404 NOT_FOUND")
        return "# 🛒 Active Supermarket Deals\n\nOK"

    norm = GeminiNormaliser(
        api_key="k",
        model="old-model",
        fallback_models=(),
        generate_fn=gen,
        list_models_fn=lambda: ["gemini-9-flash-lite", "gemini-9-flash-image", "gemini-1.5-pro", "old-model"],
        sleep_fn=lambda _: None,
    )
    out = norm.normalise_deals(parse_trolley_html(MOCK_TROLLEY_HTML), generated_at=FIXED_NOW)
    assert "OK" in out
    assert attempted == ["old-model", "gemini-9-flash-lite"]
