# AGENTS.md — Automated UK Supermarket Deal Ingestion & Recipe Library Pipeline

## 1. Project Overview & Goals
Build a 100% cloud-hosted, £0/month automated pipeline that:
1. Scrapes public UK supermarket deal feeds (Trolley.co.uk & HotUKDeals) on a schedule via **GitHub Actions** and normalises them using the free **Gemini API** (`gemini-2.5-flash-preview` or `gemini-2.0-flash-lite`).
2. Captures weekly **Tesco Clubcard** promotional emails from Gmail via **Google Apps Script** and merges them into the same living Google Doc (`Active Supermarket Deals`).
3. Provides a mobile-friendly **Google Apps Script** receiver (triggered via a Google Form or self-sent Gmail label) that formats accepted recipes in Markdown and appends them into categorised **Recipe Library** Google Docs in Google Drive.

All Google Docs live in a dedicated Google Drive folder so they can be linked and auto-synced as sources in Gemini Notebook.

---

## 2. Household Context & Filtering Rules
When normalising deals or formatting recipes, apply these household rules:
- **Household:** 2 adults (1 male who eats ~10% more and snacks heavily; 1 female). No allergies or dietary restrictions.
- **Diet:** Eats meat; likes fish (rarely cooked at home, so highlight easy fish deals like salmon fillets when discounted).
- **Primary Supermarket:** Tesco (primary), plus secondary UK delivery supermarkets for comparison (Sainsbury's, Asda, Morrisons, Ocado).
- **Weekly Budget:** £150/week total grocery spend.
- **Kitchen Equipment:** Two-drawer air fryer, oven, hob, microwave, slow cooker, food processor.
- **Priority Categories:** Fresh Meat, Poultry, Fish, Fresh Vegetables & Fruit, Dairy/Eggs, Store-Cupboard Staples, and high-protein/bulk snacks. Deprioritise alcohol, confectionery, and baby/pet items unless exceptional multi-buy value.

---

## 3. Repository Architecture
Scaffold the repository with the following structure:

```text
├── .github/
│   └── workflows/
│       └── scrape_deals.yml          # Cron schedule (Wed & Sun at 06:00 UTC) + workflow_dispatch
├── src/
│   ├── scrapers/
│   │   ├── trolley_scraper.py        # Respectful crawler for Trolley.co.uk explore/offer pages
│   │   └── hUKD_scraper.py           # RSS/HTML parser for HotUKDeals UK grocery & Tesco tags
│   ├── normaliser/
│   │   └── gemini_normaliser.py      # Calls Gemini API (free tier) to deduplicate & format Markdown
│   ├── drive_sync/
│   │   └── gdocs_updater.py          # Replaces body of `Active Supermarket Deals` Google Doc via Service Account
│   └── main.py                       # Orchestrator script
├── apps_script/
│   ├── gmail_deals_ingestor.gs       # Parses Tesco/supermarket promo emails into `Active Supermarket Deals`
│   ├── recipe_library_archiver.gs    # Appends Form/Email recipes into categorised Recipe Library Google Docs
│   └── README_APPS_SCRIPT.md         # Step-by-step trigger, Gmail filter, & Google Form setup guide
├── tests/
│   └── test_normaliser.py            # Pytest unit tests with mock HTML & JSON payloads
├── requirements.txt
└── README.md
