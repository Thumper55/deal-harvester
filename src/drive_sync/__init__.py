"""Google Drive / Google Docs synchronisation via Service Account."""

from src.drive_sync.gdocs_updater import (
    GMAIL_PROMOS_END_MARKER,
    GMAIL_PROMOS_START_MARKER,
    SCRAPED_DEALS_END_MARKER,
    SCRAPED_DEALS_START_MARKER,
    GoogleDocsUpdater,
    merge_scraped_with_existing_doc,
)

__all__ = [
    "GMAIL_PROMOS_END_MARKER",
    "GMAIL_PROMOS_START_MARKER",
    "SCRAPED_DEALS_END_MARKER",
    "SCRAPED_DEALS_START_MARKER",
    "GoogleDocsUpdater",
    "merge_scraped_with_existing_doc",
]
