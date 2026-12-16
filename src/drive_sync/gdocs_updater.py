"""Updates `Active Supermarket Deals` Google Doc via keyless Apps Script Webhook or Service Account."""

from __future__ import annotations

import base64
import json
import logging
import os
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

try:
    import requests as _requests_mod  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover
    _requests_mod = None

logger = logging.getLogger(__name__)

SCRAPED_DEALS_START_MARKER = "<!-- SECTION:SCRAPED_DEALS_START -->"
SCRAPED_DEALS_END_MARKER = "<!-- SECTION:SCRAPED_DEALS_END -->"
GMAIL_PROMOS_START_MARKER = "<!-- SECTION:GMAIL_PROMOS_START -->"
GMAIL_PROMOS_END_MARKER = "<!-- SECTION:GMAIL_PROMOS_END -->"

DEFAULT_DOC_TITLE = "Active Supermarket Deals"

GOOGLE_DOCS_SCOPES: tuple[str, ...] = (
    "https://www.googleapis.com/auth/documents",
    "https://www.googleapis.com/auth/drive",
)

DEFAULT_GMAIL_PLACEHOLDER_SECTION = f"""{GMAIL_PROMOS_START_MARKER}
## 📧 Personal Tesco Clubcard & Supermarket Email Offers

_Awaiting weekly Gmail promo sync (`apps_script/gmail_deals_ingestor.gs`). Personalised Tesco Clubcard coupons and supermarket email vouchers will be merged here automatically._
{GMAIL_PROMOS_END_MARKER}"""

try:
    from google.oauth2 import service_account as _sa_module  # type: ignore[import-untyped]
    from googleapiclient.discovery import build as _gapi_build  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover - exercised when google-api-python-client is absent
    _sa_module = None
    _gapi_build = None


def parse_service_account_info(
    raw_secret: str | None = None,
    credentials_path: str | None = None,
) -> dict[str, Any]:
    """Load Service Account JSON dict from raw JSON, base64 JSON, or file path."""
    secret = (
        raw_secret
        if raw_secret is not None
        else os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    )
    if secret:
        if secret.lstrip().startswith("{"):
            return json.loads(secret)
        # Support base64-encoded service account JSON in GitHub Secrets
        try:
            decoded = base64.b64decode(secret).decode("utf-8")
            return json.loads(decoded)
        except Exception as exc:
            raise ValueError(
                "GOOGLE_SERVICE_ACCOUNT_JSON is neither valid JSON nor base64-encoded JSON."
            ) from exc

    key_path = (
        credentials_path
        if credentials_path is not None
        else os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
    )
    if key_path:
        path_obj = Path(key_path)
        if not path_obj.is_file():
            raise FileNotFoundError(f"Service account key file not found: {key_path}")
        return json.loads(path_obj.read_text(encoding="utf-8"))

    raise ValueError(
        "Missing Google Service Account credentials. Set GOOGLE_SERVICE_ACCOUNT_JSON "
        "or GOOGLE_APPLICATION_CREDENTIALS."
    )


def extract_document_text_and_end_index(doc_resource: dict[str, Any]) -> tuple[str, int]:
    """Extract full plain text and final body endIndex from a Google Docs API Document dict."""
    body = doc_resource.get("body") or {}
    content_elements = body.get("content") or []
    chunks: list[str] = []
    final_end_index = 1

    def read_structural_elements(elements: list[dict[str, Any]]) -> None:
        nonlocal final_end_index
        for elem in elements:
            end_idx = elem.get("endIndex")
            if isinstance(end_idx, int) and end_idx > final_end_index:
                final_end_index = end_idx

            if "paragraph" in elem:
                for p_elem in elem["paragraph"].get("elements", []):
                    text_run = p_elem.get("textRun")
                    if text_run and "content" in text_run:
                        chunks.append(str(text_run["content"]))
            elif "table" in elem:
                for row in elem["table"].get("tableRows", []):
                    for cell in row.get("tableCells", []):
                        read_structural_elements(cell.get("content", []))

    read_structural_elements(content_elements)
    return "".join(chunks), final_end_index


def extract_gmail_promos_block(existing_text: str) -> str | None:
    """Return the existing Gmail Clubcard/promo section (including markers) if present."""
    if not existing_text:
        return None
    start_pos = existing_text.find(GMAIL_PROMOS_START_MARKER)
    end_pos = existing_text.find(GMAIL_PROMOS_END_MARKER)
    if start_pos == -1 or end_pos == -1 or end_pos < start_pos:
        return None
    end_full = end_pos + len(GMAIL_PROMOS_END_MARKER)
    return existing_text[start_pos:end_full].strip()


def merge_scraped_with_existing_doc(
    scraped_markdown: str,
    existing_doc_text: str = "",
    preserve_gmail_section: bool = True,
) -> str:
    """Combine freshly normalised scraped deals with any existing Gmail Clubcard promo section."""
    clean_scraped = scraped_markdown.strip()
    # Avoid double-wrapping if markers are already present
    if SCRAPED_DEALS_START_MARKER in clean_scraped:
        scraped_section = clean_scraped
    else:
        scraped_section = (
            f"{SCRAPED_DEALS_START_MARKER}\n"
            f"{clean_scraped}\n"
            f"{SCRAPED_DEALS_END_MARKER}"
        )

    if not preserve_gmail_section:
        return scraped_section + "\n"

    existing_gmail = extract_gmail_promos_block(existing_doc_text)
    gmail_section = existing_gmail if existing_gmail else DEFAULT_GMAIL_PLACEHOLDER_SECTION

    return f"{scraped_section}\n\n---\n\n{gmail_section}\n"


def build_replace_body_requests(
    new_text: str,
    current_end_index: int,
) -> list[dict[str, Any]]:
    """Construct atomic Google Docs batchUpdate requests to replace document body safely."""
    requests_payload: list[dict[str, Any]] = []
    # Google Docs body always ends with a mandatory trailing newline; deleting index `current_end_index - 1`
    # or deleting when `current_end_index <= 2` triggers HTTP 400 Invalid requests.
    if current_end_index > 2:
        requests_payload.append(
            {
                "deleteContentRange": {
                    "range": {
                        "startIndex": 1,
                        "endIndex": current_end_index - 1,
                    }
                }
            }
        )
    if new_text:
        requests_payload.append(
            {
                "insertText": {
                    "location": {"index": 1},
                    "text": new_text,
                }
            }
        )
    return requests_payload


class GoogleDocsUpdater:
    """Updates the `Active Supermarket Deals` Google Doc via Service Account credentials."""

    def __init__(
        self,
        doc_id: str | None = None,
        folder_id: str | None = None,
        service_account_json: str | None = None,
        credentials_path: str | None = None,
        docs_service: Any | None = None,
        drive_service: Any | None = None,
    ) -> None:
        self.doc_id = (doc_id or os.environ.get("ACTIVE_DEALS_DOC_ID") or "").strip()
        self.folder_id = (folder_id or os.environ.get("GOOGLE_DRIVE_FOLDER_ID") or "").strip()
        self._raw_sa_json = service_account_json
        self._credentials_path = credentials_path
        self._docs_service = docs_service
        self._drive_service = drive_service
        self._credentials: Any | None = None

    def _ensure_services(self) -> tuple[Any, Any | None]:
        if self._docs_service is not None:
            return self._docs_service, self._drive_service

        if _sa_module is None or _gapi_build is None:
            raise RuntimeError(
                "google-api-python-client and google-auth must be installed to sync with Google Docs."
            )

        sa_info = parse_service_account_info(
            raw_secret=self._raw_sa_json,
            credentials_path=self._credentials_path,
        )
        self._credentials = _sa_module.Credentials.from_service_account_info(
            sa_info,
            scopes=list(GOOGLE_DOCS_SCOPES),
        )
        self._docs_service = _gapi_build(
            "docs", "v1", credentials=self._credentials, cache_discovery=False
        )
        self._drive_service = _gapi_build(
            "drive", "v3", credentials=self._credentials, cache_discovery=False
        )
        return self._docs_service, self._drive_service

    def resolve_or_create_doc_id(self, doc_title: str = DEFAULT_DOC_TITLE) -> str:
        """Return configured ACTIVE_DEALS_DOC_ID, or find/create the doc inside GOOGLE_DRIVE_FOLDER_ID."""
        if self.doc_id:
            return self.doc_id

        _, drive_service = self._ensure_services()
        if drive_service is None:
            raise ValueError(
                "ACTIVE_DEALS_DOC_ID is not set and no Google Drive service is available."
            )
        if not self.folder_id:
            raise ValueError(
                "Either ACTIVE_DEALS_DOC_ID or GOOGLE_DRIVE_FOLDER_ID must be configured."
            )

        escaped_title = doc_title.replace("'", "\\'")
        query = (
            f"name = '{escaped_title}' and "
            f"'{self.folder_id}' in parents and "
            "mimeType = 'application/vnd.google-apps.document' and "
            "trashed = false"
        )
        resp = (
            drive_service.files()
            .list(q=query, fields="files(id, name)", pageSize=5)
            .execute()
        )
        files = resp.get("files") or []
        if files:
            self.doc_id = str(files[0]["id"])
            logger.info("Found existing '%s' Google Doc: %s", doc_title, self.doc_id)
            return self.doc_id

        created = (
            drive_service.files()
            .create(
                body={
                    "name": doc_title,
                    "mimeType": "application/vnd.google-apps.document",
                    "parents": [self.folder_id],
                },
                fields="id",
            )
            .execute()
        )
        self.doc_id = str(created["id"])
        logger.info("Created new '%s' Google Doc in folder %s: %s", doc_title, self.folder_id, self.doc_id)
        return self.doc_id

    def update_deals_document(
        self,
        scraped_markdown: str,
        preserve_gmail_section: bool = True,
    ) -> dict[str, Any]:
        """Replace the scraped deals body of `Active Supermarket Deals` while optionally keeping Gmail promos."""
        docs_service, _ = self._ensure_services()
        target_doc_id = self.resolve_or_create_doc_id()

        logger.info("Fetching current Google Doc state (%s)...", target_doc_id)
        current_doc = docs_service.documents().get(documentId=target_doc_id).execute()
        existing_text, end_index = extract_document_text_and_end_index(current_doc)

        merged_body = merge_scraped_with_existing_doc(
            scraped_markdown=scraped_markdown,
            existing_doc_text=existing_text,
            preserve_gmail_section=preserve_gmail_section,
        )
        requests_list = build_replace_body_requests(
            new_text=merged_body,
            current_end_index=end_index,
        )

        logger.info(
            "Updating Google Doc %s (%d chars, %d batch operations)...",
            target_doc_id,
            len(merged_body),
            len(requests_list),
        )
        result = (
            docs_service.documents()
            .batchUpdate(
                documentId=target_doc_id,
                body={"requests": requests_list},
            )
            .execute()
        )
        logger.info("Successfully updated `Active Supermarket Deals` (%s).", target_doc_id)
        return {
            "documentId": target_doc_id,
            "charactersWritten": len(merged_body),
            "batchUpdateResponse": result,
        }


class AppsScriptWebhookUpdater:
    """Keyless updater that POSTs normalised Markdown to a deployed Google Apps Script Web App."""

    def __init__(
        self,
        webhook_url: str | None = None,
        webhook_secret: str | None = None,
        timeout_seconds: float = 30.0,
        post_fn: Callable[[str, dict[str, Any], float], tuple[int, str]] | None = None,
    ) -> None:
        self.webhook_url = (
            webhook_url
            if webhook_url is not None
            else os.environ.get("APPS_SCRIPT_WEBHOOK_URL", "")
        ).strip()
        self.webhook_secret = (
            webhook_secret
            if webhook_secret is not None
            else os.environ.get("APPS_SCRIPT_WEBHOOK_SECRET", "")
        ).strip()
        self.timeout_seconds = timeout_seconds
        self._post_fn = post_fn

    def _post_json(self, url: str, payload: dict[str, Any]) -> tuple[int, str]:
        if self._post_fn is not None:
            return self._post_fn(url, payload, self.timeout_seconds)

        if _requests_mod is not None:
            resp = _requests_mod.post(
                url,
                json=payload,
                timeout=self.timeout_seconds,
                allow_redirects=True,
            )
            return int(resp.status_code), resp.text

        body_bytes = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body_bytes,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
            return int(resp.status), resp.read().decode("utf-8", errors="replace")

    def update_deals_document(
        self,
        scraped_markdown: str,
        preserve_gmail_section: bool = True,
    ) -> dict[str, Any]:
        """POST scraped deals Markdown to the Apps Script Web App webhook."""
        if not self.webhook_url:
            raise ValueError("APPS_SCRIPT_WEBHOOK_URL is not configured.")
        if not self.webhook_secret:
            raise ValueError("APPS_SCRIPT_WEBHOOK_SECRET is not configured.")

        payload: dict[str, Any] = {
            "secret": self.webhook_secret,
            "markdown": scraped_markdown,
            "preserve_gmail_section": preserve_gmail_section,
        }
        logger.info("Sending %d chars to Apps Script webhook...", len(scraped_markdown))
        status_code, response_text = self._post_json(self.webhook_url, payload)

        if status_code < 200 or status_code >= 300:
            raise RuntimeError(
                f"Apps Script webhook returned HTTP {status_code}: {response_text[:300]}"
            )

        stripped = response_text.lstrip()
        if stripped.startswith("<"):
            raise RuntimeError(
                "Apps Script webhook returned HTML instead of JSON. "
                "Verify the Web App deployment sets 'Who has access' to 'Anyone'."
            )

        try:
            data = json.loads(response_text)
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                f"Apps Script webhook returned non-JSON response: {response_text[:300]}"
            ) from exc

        if not isinstance(data, dict) or not data.get("ok"):
            err_msg = data.get("error") if isinstance(data, dict) else response_text[:300]
            raise RuntimeError(f"Apps Script webhook error: {err_msg}")

        logger.info(
            "Successfully updated `Active Supermarket Deals` via Apps Script webhook (%s).",
            data.get("documentId", "unknown"),
        )
        return data


def create_deals_updater() -> AppsScriptWebhookUpdater | GoogleDocsUpdater:
    """Select keyless Apps Script webhook when configured, else Service Account GoogleDocsUpdater."""
    webhook_url = os.environ.get("APPS_SCRIPT_WEBHOOK_URL", "").strip()
    if webhook_url:
        return AppsScriptWebhookUpdater(webhook_url=webhook_url)
    return GoogleDocsUpdater()
