"""Scrapers for UK supermarket deal feeds (Trolley.co.uk & HotUKDeals)."""

from src.scrapers.hUKD_scraper import HUKDScraper, parse_hukd_html, parse_hukd_rss
from src.scrapers.trolley_scraper import TrolleyScraper, parse_trolley_html

__all__ = [
    "HUKDScraper",
    "TrolleyScraper",
    "parse_hukd_html",
    "parse_hukd_rss",
    "parse_trolley_html",
]
