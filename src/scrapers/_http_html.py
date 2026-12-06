"""Shared respectful HTTP client and HTML DOM parser with optional requests/bs4 acceleration."""

from __future__ import annotations

import html as html_lib
import logging
import os
import random
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any, Protocol

logger = logging.getLogger(__name__)

DEFAULT_USER_AGENT = os.environ.get(
    "SCRAPER_USER_AGENT",
    "DealHarvesterBot/1.0 (+https://github.com/Thumper55/deal-harvester; personal household grocery pipeline)",
)

_VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)

_CHALLENGE_MARKERS = (
    "cf-chl-bypass",
    "challenge-platform",
    "just a moment...",
    "verify you are human",
    "attention required! | cloudflare",
)

try:
    import requests as _requests_mod  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover - exercised in stdlib-only environments
    _requests_mod = None

try:
    from bs4 import BeautifulSoup as _BeautifulSoup  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover - exercised in stdlib-only environments
    _BeautifulSoup = None


class HttpResponse(Protocol):
    """Minimal response interface returned by PoliteHttpClient."""

    status_code: int
    text: str
    url: str
    headers: dict[str, str]


@dataclass
class SimpleHttpResponse:
    """Concrete HTTP response container."""

    status_code: int
    text: str
    url: str
    headers: dict[str, str] = field(default_factory=dict)


def looks_like_challenge_page(status_code: int, body: str) -> bool:
    """Detect anti-bot challenge responses so the crawler stops respectfully instead of bypassing."""
    if status_code in (401, 403) and len(body) < 30_000:
        lower = body.lower()
        if any(marker in lower for marker in _CHALLENGE_MARKERS):
            return True
    return False


class PoliteHttpClient:
    """Respectful HTTP client enforcing robots.txt, per-host delays, and polite error handling."""

    def __init__(
        self,
        user_agent: str = DEFAULT_USER_AGENT,
        min_delay_seconds: float = 2.0,
        timeout_seconds: float = 15.0,
        max_retries: int = 2,
        respect_robots: bool = True,
        sleep_fn: Callable[[float], None] = time.sleep,
        transport_fn: Callable[[str, dict[str, str], float], SimpleHttpResponse] | None = None,
    ) -> None:
        self.user_agent = user_agent
        self.min_delay_seconds = max(0.0, min_delay_seconds)
        self.timeout_seconds = timeout_seconds
        self.max_retries = max(0, max_retries)
        self.respect_robots = respect_robots
        self._sleep = sleep_fn
        self._transport_fn = transport_fn
        self._last_request_by_host: dict[str, float] = {}
        self._robots_by_origin: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self._session = _requests_mod.Session() if _requests_mod is not None else None

    def _default_headers(self) -> dict[str, str]:
        return {
            "User-Agent": self.user_agent,
            "Accept": (
                "text/html,application/xhtml+xml,application/rss+xml,"
                "application/xml;q=0.9,*/*;q=0.8"
            ),
            "Accept-Language": "en-GB,en;q=0.9",
        }

    def _enforce_rate_limit(self, host: str) -> None:
        if self.min_delay_seconds <= 0:
            return
        now = time.monotonic()
        last = self._last_request_by_host.get(host)
        if last is not None:
            elapsed = now - last
            jitter = random.uniform(0.0, 0.25) if self.min_delay_seconds >= 1.0 else 0.0
            target_delay = self.min_delay_seconds + jitter
            if elapsed < target_delay:
                self._sleep(target_delay - elapsed)
        self._last_request_by_host[host] = time.monotonic()

    def _raw_get(self, url: str, timeout: float) -> SimpleHttpResponse:
        headers = self._default_headers()
        if self._transport_fn is not None:
            return self._transport_fn(url, headers, timeout)

        if self._session is not None:
            resp = self._session.get(url, headers=headers, timeout=timeout)
            return SimpleHttpResponse(
                status_code=int(resp.status_code),
                text=resp.text,
                url=str(resp.url),
                headers={k.lower(): v for k, v in resp.headers.items()},
            )

        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw_bytes = resp.read()
                charset = resp.headers.get_content_charset() or "utf-8"
                text = raw_bytes.decode(charset, errors="replace")
                return SimpleHttpResponse(
                    status_code=int(resp.status),
                    text=text,
                    url=resp.geturl(),
                    headers={k.lower(): v for k, v in resp.headers.items()},
                )
        except urllib.error.HTTPError as exc:
            body_bytes = exc.read() if exc.fp else b""
            text = body_bytes.decode("utf-8", errors="replace")
            hdrs = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
            return SimpleHttpResponse(
                status_code=int(exc.code),
                text=text,
                url=url,
                headers=hdrs,
            )

    def is_allowed_by_robots(self, url: str) -> bool:
        """Check robots.txt permission for the given URL."""
        if not self.respect_robots:
            return True
        parsed = urllib.parse.urlsplit(url)
        if not parsed.scheme or not parsed.netloc:
            return True
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin not in self._robots_by_origin:
            robots_url = f"{origin}/robots.txt"
            rp = urllib.robotparser.RobotFileParser()
            try:
                resp = self._raw_get(robots_url, timeout=min(self.timeout_seconds, 8.0))
                if 200 <= resp.status_code < 300 and resp.text:
                    rp.parse(resp.text.splitlines())
                    self._robots_by_origin[origin] = rp
                else:
                    self._robots_by_origin[origin] = None
            except Exception as exc:  # noqa: BLE001
                logger.debug("Could not fetch %s (%s); proceeding cautiously.", robots_url, exc)
                self._robots_by_origin[origin] = None

        cached_rp = self._robots_by_origin.get(origin)
        if cached_rp is None:
            return True
        return cached_rp.can_fetch(self.user_agent, url)

    def get_text(self, url: str) -> str | None:
        """Politely fetch a URL's text content, returning None if disallowed, challenged, or unavailable."""
        parsed = urllib.parse.urlsplit(url)
        host = parsed.netloc.lower()

        if not self.is_allowed_by_robots(url):
            logger.warning("Skipping %s: disallowed by robots.txt", url)
            return None

        for attempt in range(self.max_retries + 1):
            self._enforce_rate_limit(host)
            try:
                resp = self._raw_get(url, timeout=self.timeout_seconds)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Network error fetching %s (attempt %d): %s", url, attempt + 1, exc)
                if attempt < self.max_retries:
                    self._sleep(2.0 ** (attempt + 1))
                    continue
                return None

            if looks_like_challenge_page(resp.status_code, resp.text):
                logger.warning(
                    "Stopping request to %s (HTTP %d anti-bot challenge detected; will not bypass).",
                    url,
                    resp.status_code,
                )
                return None

            if 200 <= resp.status_code < 300:
                return resp.text

            if resp.status_code == 429 or 500 <= resp.status_code < 600:
                if attempt < self.max_retries:
                    retry_after = resp.headers.get("retry-after")
                    wait_s = (
                        min(float(retry_after), 30.0)
                        if retry_after and retry_after.isdigit()
                        else 2.0 ** (attempt + 1)
                    )
                    logger.info("HTTP %d from %s; backing off %.1fs", resp.status_code, url, wait_s)
                    self._sleep(wait_s)
                    continue
                logger.warning("Giving up on %s after HTTP %d", url, resp.status_code)
                return None

            logger.warning("Skipping %s: unexpected HTTP status %d", url, resp.status_code)
            return None

        return None


@dataclass
class HtmlElement:
    """Lightweight HTML DOM node supporting tag/class/attribute traversal."""

    tag: str
    attrs: dict[str, str] = field(default_factory=dict)
    children: list[HtmlElement | str] = field(default_factory=list)

    @property
    def classes(self) -> set[str]:
        raw = self.attrs.get("class", "")
        return {tok for tok in raw.split() if tok}

    def get(self, attr: str, default: str | None = None) -> str | None:
        return self.attrs.get(attr.lower(), default)

    def get_text(self, separator: str = " ", strip: bool = True) -> str:
        parts: list[str] = []
        self._collect_text(parts)
        joined = separator.join(parts)
        if strip:
            joined = re.sub(r"\s+", " ", joined).strip()
        return joined

    def _collect_text(self, acc: list[str]) -> None:
        for child in self.children:
            if isinstance(child, str):
                if child.strip():
                    acc.append(child.strip())
            else:
                if child.tag not in ("script", "style"):
                    child._collect_text(acc)

    def raw_inner_text(self) -> str:
        """Return unstripped text including <script> text (e.g. for application/ld+json)."""
        out: list[str] = []
        for child in self.children:
            if isinstance(child, str):
                out.append(child)
            else:
                out.append(child.raw_inner_text())
        return "".join(out)

    def _matches(
        self,
        tags: set[str] | None,
        class_any: set[str] | None,
        attr_filters: dict[str, str | None] | None,
    ) -> bool:
        if tags and self.tag not in tags:
            return False
        if class_any:
            node_classes = self.classes
            if not any(
                cls in node_classes or any(cls in nc for nc in node_classes)
                for cls in class_any
            ):
                return False
        if attr_filters:
            for key, expected in attr_filters.items():
                key_l = key.lower()
                if key_l not in self.attrs:
                    return False
                if expected is not None and self.attrs.get(key_l) != expected:
                    return False
        return True

    def find_all(
        self,
        tag: str | Iterable[str] | None = None,
        class_any: Iterable[str] | None = None,
        attrs: dict[str, str | None] | None = None,
    ) -> list[HtmlElement]:
        tag_set = (
            {tag.lower()}
            if isinstance(tag, str)
            else ({t.lower() for t in tag} if tag is not None else None)
        )
        cls_set = {c for c in class_any if c} if class_any is not None else None
        results: list[HtmlElement] = []
        self._walk_matches(tag_set, cls_set, attrs, results, stop_first=False)
        return results

    def find(
        self,
        tag: str | Iterable[str] | None = None,
        class_any: Iterable[str] | None = None,
        attrs: dict[str, str | None] | None = None,
    ) -> HtmlElement | None:
        tag_set = (
            {tag.lower()}
            if isinstance(tag, str)
            else ({t.lower() for t in tag} if tag is not None else None)
        )
        cls_set = {c for c in class_any if c} if class_any is not None else None
        results: list[HtmlElement] = []
        self._walk_matches(tag_set, cls_set, attrs, results, stop_first=True)
        return results[0] if results else None

    def _walk_matches(
        self,
        tags: set[str] | None,
        class_any: set[str] | None,
        attrs: dict[str, str | None] | None,
        out: list[HtmlElement],
        stop_first: bool,
    ) -> None:
        for child in self.children:
            if isinstance(child, HtmlElement):
                if child._matches(tags, class_any, attrs):
                    out.append(child)
                    if stop_first:
                        return
                child._walk_matches(tags, class_any, attrs, out, stop_first)
                if stop_first and out:
                    return


class _TreeBuilder(HTMLParser):
    """Resilient stdlib HTML5-style tree builder."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = HtmlElement(tag="document")
        self._stack: list[HtmlElement] = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        attr_map = {k.lower(): (v if v is not None else "") for k, v in attrs}
        elem = HtmlElement(tag=tag_l, attrs=attr_map)
        self._stack[-1].children.append(elem)
        if tag_l not in _VOID_TAGS:
            self._stack.append(elem)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        attr_map = {k.lower(): (v if v is not None else "") for k, v in attrs}
        elem = HtmlElement(tag=tag_l, attrs=attr_map)
        self._stack[-1].children.append(elem)

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        for idx in range(len(self._stack) - 1, 0, -1):
            if self._stack[idx].tag == tag_l:
                del self._stack[idx:]
                break

    def handle_data(self, data: str) -> None:
        if data:
            self._stack[-1].children.append(data)


def _bs4_to_element(soup_node: Any) -> HtmlElement:
    """Convert a BeautifulSoup document/tag into our uniform HtmlElement tree."""
    root = HtmlElement(tag="document")

    def convert(bs_elem: Any) -> HtmlElement | str | None:
        name = getattr(bs_elem, "name", None)
        if name is None:
            text_val = str(bs_elem)
            return text_val if text_val else None
        raw_attrs = getattr(bs_elem, "attrs", {}) or {}
        norm_attrs: dict[str, str] = {}
        for k, v in raw_attrs.items():
            if isinstance(v, (list, tuple)):
                norm_attrs[k.lower()] = " ".join(str(x) for x in v)
            elif v is not None:
                norm_attrs[k.lower()] = str(v)
            else:
                norm_attrs[k.lower()] = ""
        node = HtmlElement(tag=str(name).lower(), attrs=norm_attrs)
        for child in getattr(bs_elem, "children", []):
            converted = convert(child)
            if converted is not None:
                node.children.append(converted)
        return node

    for top in getattr(soup_node, "contents", []):
        conv = convert(top)
        if conv is not None:
            root.children.append(conv)
    return root


def parse_html_document(html_text: str) -> HtmlElement:
    """Parse HTML using BeautifulSoup (lxml/html.parser) if installed, else stdlib HTMLParser."""
    if not html_text:
        return HtmlElement(tag="document")
    if _BeautifulSoup is not None:
        try:
            soup = _BeautifulSoup(html_text, "lxml")
        except Exception:  # noqa: BLE001
            soup = _BeautifulSoup(html_text, "html.parser")
        return _bs4_to_element(soup)

    builder = _TreeBuilder()
    builder.feed(html_text)
    builder.close()
    return builder.root


def strip_html_tags(raw_html: str) -> str:
    """Strip HTML tags and decode entities into clean single-spaced text."""
    if not raw_html:
        return ""
    doc = parse_html_document(raw_html)
    cleaned = doc.get_text(" ", strip=True)
    return html_lib.unescape(cleaned)
