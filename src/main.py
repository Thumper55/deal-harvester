"""Main orchestrator for the UK Supermarket Deal Harvester pipeline."""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

# Allow running both `python -m src.main` and `python src/main.py`
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

try:
    from dotenv import load_dotenv  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover
    load_dotenv = None

from src.drive_sync.gdocs_updater import (
    AppsScriptWebhookUpdater,
    GoogleDocsUpdater,
    create_deals_updater,
)
from src.models import RawDeal
from src.normaliser.gemini_normaliser import GeminiNormaliser, fallback_format_markdown
from src.scrapers.hUKD_scraper import HUKDScraper
from src.scrapers.trolley_scraper import TrolleyScraper

logger = logging.getLogger("deal_harvester")


@dataclass
class PipelineResult:
    """Summary returned by a Deal Harvester pipeline run."""

    trolley_count: int
    hukd_count: int
    total_raw_count: int
    markdown: str
    synced_to_gdocs: bool
    document_id: str | None = None


def run_pipeline(
    *,
    dry_run: bool = False,
    offline_fallback: bool = False,
    skip_trolley: bool = False,
    skip_hukd: bool = False,
    max_deals: int = 150,
    preserve_gmail_section: bool = True,
    allow_empty_sync: bool = False,
    output_file: Path | None = None,
    trolley_scraper: TrolleyScraper | None = None,
    hukd_scraper: HUKDScraper | None = None,
    normaliser: GeminiNormaliser | None = None,
    gdocs_updater: AppsScriptWebhookUpdater | GoogleDocsUpdater | None = None,
) -> PipelineResult:
    """Execute scraping, Gemini normalisation, optional file export, and Google Docs sync."""
    raw_deals: list[RawDeal] = []
    trolley_count = 0
    hukd_count = 0

    if not skip_trolley:
        scraper_t = trolley_scraper or TrolleyScraper()
        try:
            t_deals = scraper_t.fetch_deals()
            trolley_count = len(t_deals)
            raw_deals.extend(t_deals)
        except Exception as exc:  # noqa: BLE001
            logger.error("Trolley scraper failed unexpectedly (continuing pipeline): %s", exc)

    if not skip_hukd:
        scraper_h = hukd_scraper or HUKDScraper()
        try:
            h_deals = scraper_h.fetch_deals()
            hukd_count = len(h_deals)
            raw_deals.extend(h_deals)
        except Exception as exc:  # noqa: BLE001
            logger.error("HotUKDeals scraper failed unexpectedly (continuing pipeline): %s", exc)

    logger.info(
        "Scraping complete: %d Trolley deals + %d HotUKDeals deals = %d raw deals",
        trolley_count,
        hukd_count,
        len(raw_deals),
    )

    if offline_fallback:
        markdown = fallback_format_markdown(raw_deals)
    else:
        norm = normaliser or GeminiNormaliser()
        markdown = norm.normalise_deals(raw_deals, max_deals=max_deals)

    if output_file is not None:
        output_file.parent.mkdir(parents=True, exist_ok=True)
        output_file.write_text(markdown + "\n", encoding="utf-8")
        logger.info("Wrote normalised Markdown output to %s", output_file)

    if dry_run:
        logger.info("Dry-run mode enabled; skipping Google Docs sync.")
        return PipelineResult(
            trolley_count=trolley_count,
            hukd_count=hukd_count,
            total_raw_count=len(raw_deals),
            markdown=markdown,
            synced_to_gdocs=False,
        )

    if not raw_deals and not allow_empty_sync:
        logger.warning(
            "Zero deals collected from all sources; skipping Google Docs overwrite "
            "to preserve existing `Active Supermarket Deals` content."
        )
        return PipelineResult(
            trolley_count=0,
            hukd_count=0,
            total_raw_count=0,
            markdown=markdown,
            synced_to_gdocs=False,
        )

    updater = gdocs_updater or create_deals_updater()
    sync_info = updater.update_deals_document(
        scraped_markdown=markdown,
        preserve_gmail_section=preserve_gmail_section,
    )
    return PipelineResult(
        trolley_count=trolley_count,
        hukd_count=hukd_count,
        total_raw_count=len(raw_deals),
        markdown=markdown,
        synced_to_gdocs=True,
        document_id=str(sync_info.get("documentId", "")),
    )


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Automated UK Supermarket Deal Ingestion & Normalisation Pipeline",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Scrape and normalise deals without updating Google Docs.",
    )
    parser.add_argument(
        "--offline-fallback",
        action="store_true",
        help="Format deals deterministically without calling the Gemini API.",
    )
    parser.add_argument(
        "--skip-trolley",
        action="store_true",
        help="Skip crawling Trolley.co.uk.",
    )
    parser.add_argument(
        "--skip-hukd",
        action="store_true",
        help="Skip fetching HotUKDeals feeds.",
    )
    parser.add_argument(
        "--max-deals",
        type=int,
        default=150,
        help="Maximum pre-filtered deals sent to Gemini (default: 150).",
    )
    parser.add_argument(
        "--no-preserve-gmail",
        action="store_true",
        help="Overwrite the entire Google Doc body instead of preserving the Gmail Clubcard section.",
    )
    parser.add_argument(
        "--allow-empty-sync",
        action="store_true",
        help="Update Google Doc even if zero deals were found.",
    )
    parser.add_argument(
        "--output-file",
        type=Path,
        default=None,
        help="Optional local path to save generated Markdown (e.g., deals_latest.md).",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=("DEBUG", "INFO", "WARNING", "ERROR"),
        help="Logging verbosity (default: INFO).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    if load_dotenv is not None:
        load_dotenv()

    args = build_arg_parser().parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    result = run_pipeline(
        dry_run=args.dry_run,
        offline_fallback=args.offline_fallback,
        skip_trolley=args.skip_trolley,
        skip_hukd=args.skip_hukd,
        max_deals=args.max_deals,
        preserve_gmail_section=not args.no_preserve_gmail,
        allow_empty_sync=args.allow_empty_sync,
        output_file=args.output_file,
    )

    if args.dry_run and args.output_file is None:
        print(result.markdown)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
