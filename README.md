# 🛒 Deal Harvester — Automated UK Supermarket Deal Ingestion & Recipe Library Pipeline

A **100% cloud-hosted, £0/month** automated grocery intelligence and recipe library pipeline tailored for a 2-adult UK household, designed to feed live Google Docs directly into **Gemini Notebook (NotebookLM)**.

---

## ✨ What It Does

1. **Scheduled UK Supermarket Deal Scraping (GitHub Actions — Wed & Sun 06:00 UTC)**
   - Respectfully crawls public UK grocery offer feeds from **Trolley.co.uk** (`src/scrapers/trolley_scraper.py`) and **HotUKDeals** RSS/HTML grocery & Tesco tags (`src/scrapers/hUKD_scraper.py`).
   - Normalises, deduplicates, and filters deals via the **free Gemini API** (`gemini-3.5-flash-lite` with fallback to `gemini-3.5-flash` and automatic discovery of any live Flash model and an offline deterministic formatter).
   - Replaces the scraped deals section of the living **`Active Supermarket Deals`** Google Doc via a Google Cloud Service Account (`src/drive_sync/gdocs_updater.py`).
2. **Weekly Tesco Clubcard & Supermarket Promo Email Sync (Google Apps Script)**
   - `apps_script/gmail_deals_ingestor.gs` captures personalised **Tesco Clubcard** vouchers, £-off-basket coupons, and secondary UK supermarket emails from Gmail and merges them into a dedicated `<!-- SECTION:GMAIL_PROMOS_START -->` block inside **`Active Supermarket Deals`** — never clobbering the scraped public deals section.
3. **Mobile-Friendly Recipe Library Archiver (Google Apps Script)**
   - `apps_script/recipe_library_archiver.gs` accepts recipes submitted from your phone via a **Google Form** or a self-sent **`[Recipe]` / `Recipes/Save` Gmail** message, scales portions for your household, adds equipment notes, and appends clean Markdown into 6 categorised **Recipe Library** Google Docs in Google Drive.

---

## 🏗️ Architecture

```mermaid
flowchart LR
    subgraph GH["GitHub Actions (Wed & Sun 06:00 UTC)"]
        T["Trolley.co.uk Scraper"] --> N["Gemini Free-Tier Normaliser"]
        H["HotUKDeals RSS/HTML Scraper"] --> N
        N --> U["Service Account Docs Updater"]
    end

    subgraph GAS["Google Apps Script (£0/mo Personal Workspace)"]
        GM["Gmail: Tesco Clubcard & Promo Emails"] --> GI["gmail_deals_ingestor.gs"]
        MF["Mobile Google Form / Self-Sent [Recipe] Email"] --> RA["recipe_library_archiver.gs"]
    end

    subgraph GD["Dedicated Google Drive Folder"]
        ASD["📄 Active Supermarket Deals"]
        RL["📚 Categorised Recipe Library Docs (x6)"]
    end

    U -->|"Updates Scraped Section"| ASD
    GI -->|"Merges Personal Clubcard Section"| ASD
    RA -->|"Appends Scaled Markdown"| RL
    ASD --> NB["🧠 Gemini Notebook (NotebookLM)"]
    RL --> NB
```

---

## 🏠 Household Context & Filtering Rules

All prompts and deterministic pre-filters apply these household rules automatically:

- **Household:** 2 adults (1 male eating ~10% larger portions and snacking heavily; 1 female). No allergies or dietary restrictions.
- **Diet & Spotlight:** Eats meat; likes fish (rarely cooked at home — discounted **easy fish deals** such as salmon fillets, sea bass, cod/haddock loins, and king prawns receive a top `🐟 Easy Fish & Seafood Spotlight` and `⭐ EASY FISH PICK` badge).
- **Primary Supermarket:** **Tesco** (listed first in every category, highlighting Clubcard Prices), with **Sainsbury's, Asda, Morrisons, and Ocado** tracked for price comparison and switching wins.
- **Weekly Grocery Budget:** **£150/week** total spend.
- **Kitchen Equipment:** Two-drawer air fryer, oven, hob, microwave, slow cooker, food processor.
- **Priority Categories:** Fresh Fish & Seafood, Fresh Meat & Poultry, Fresh Vegetables & Fruit, Dairy & Eggs, Store-Cupboard Staples, and High-Protein / Bulk Snacks.
- **Deprioritised Categories:** Alcohol, confectionery, and baby/pet items are excluded unless they offer exceptional multi-buy or ≥40% discount value.

---

## 📁 Repository Structure

```text
├── .github/
│   └── workflows/
│       └── scrape_deals.yml          # Cron schedule (Wed & Sun at 06:00 UTC) + workflow_dispatch
├── src/
│   ├── models.py                     # RawDeal dataclass, UK store canonicaliser & household rules
│   ├── scrapers/
│   │   ├── _http_html.py             # Respectful HTTP client (robots.txt + rate limits) & HTML parser
│   │   ├── trolley_scraper.py        # Respectful crawler for Trolley.co.uk explore/offer pages
│   │   └── hUKD_scraper.py           # RSS/HTML parser for HotUKDeals UK grocery & Tesco tags
│   ├── normaliser/
│   │   └── gemini_normaliser.py      # Calls Gemini API (free tier) to deduplicate & format Markdown
│   ├── drive_sync/
│   │   └── gdocs_updater.py          # Replaces body of `Active Supermarket Deals` Google Doc via Service Account
│   └── main.py                       # Orchestrator script & CLI
├── apps_script/
│   ├── gmail_deals_ingestor.gs       # Parses Tesco/supermarket promo emails into `Active Supermarket Deals`
│   ├── recipe_library_archiver.gs    # Appends Form/Email recipes into categorised Recipe Library Google Docs
│   └── README_APPS_SCRIPT.md         # Step-by-step trigger, Gmail filter, & Google Form setup guide
├── tests/
│   └── test_normaliser.py            # Pytest unit tests with mock HTML, RSS XML & JSON payloads
├── .env.example
├── requirements.txt
└── README.md
```

---

## 🚀 Complete £0/Month Cloud Setup Guide (Zero GCP Keys Needed)

### 1. Obtain a Free Gemini API Key
1. Go to [Google AI Studio — API Keys](https://aistudio.google.com/apikey).
2. Click **Create API key** on a free-tier project (no billing account required for free-tier `gemini-3.5-flash-lite`).
3. Save the key for GitHub Secrets and Google Apps Script Properties.

### 2. Set Up Google Drive, Google Apps Script & Keyless Webhook
Follow [`apps_script/README_APPS_SCRIPT.md`](apps_script/README_APPS_SCRIPT.md) (Steps 1–3) to:
1. Create your dedicated **`Grocery & Recipe Intelligence`** Google Drive folder (`DRIVE_FOLDER_ID`).
2. Paste `gmail_deals_ingestor.gs` and `recipe_library_archiver.gs` into a Google Apps Script project and add `DRIVE_FOLDER_ID`, `GEMINI_API_KEY`, and a random `WEBHOOK_SECRET` under **Project Settings -> Script Properties**.
3. Run `initializeDriveFolderAndDocs()` once to auto-create **`Active Supermarket Deals`** and all 6 **`Recipe Library`** Google Docs.
4. Click **Deploy -> New deployment -> Web app** (`Execute as: Me`, `Who has access: Anyone`) and copy the **Web app URL** (`https://script.google.com/macros/s/.../exec`).
5. Configure the Gmail Clubcard filter, mobile Google Form, and Apps Script triggers (Steps 4–6 of `README_APPS_SCRIPT.md`).

### 3. Configure GitHub Actions Secrets
In your GitHub repository, navigate to **Settings -> Secrets and variables -> Actions -> New repository secret** and add:

| Secret Name | Value | Required? |
| :--- | :--- | :--- |
| `GEMINI_API_KEY` | Your Google AI Studio API key | **Yes** |
| `APPS_SCRIPT_WEBHOOK_URL` | Your deployed Apps Script Web app `/exec` URL | **Yes** |
| `APPS_SCRIPT_WEBHOOK_SECRET` | The exact `WEBHOOK_SECRET` you saved in Apps Script Script Properties | **Yes** |

*(Optional legacy alternative: if you ever prefer direct Google Docs API sync via a Google Cloud Service Account instead of the Apps Script webhook, set `GOOGLE_SERVICE_ACCOUNT_JSON` and `ACTIVE_DEALS_DOC_ID` instead of the two `APPS_SCRIPT_WEBHOOK_*` secrets.)*

### 4. Trigger Your First Live Sync
1. Go to the **Actions** tab in GitHub -> **Scrape & Sync UK Supermarket Deals**.
2. Click **Run workflow** -> click **Run workflow** (leave *Dry run* unticked to write directly to `Active Supermarket Deals`!).
3. From then on, the workflow runs automatically every **Wednesday and Sunday at 06:00 UTC**.

---

## 💻 Local Development & Testing

### Install Dependencies
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Populate .env with GEMINI_API_KEY, ACTIVE_DEALS_DOC_ID, and GOOGLE_APPLICATION_CREDENTIALS
```

### Run Locally
```bash
# Dry-run preview printed to stdout (no Google Docs changes)
python -m src.main --dry-run

# Save normalised deals to a local Markdown file without calling Gemini API
python -m src.main --dry-run --offline-fallback --output-file deals_latest.md

# Full sync to Google Docs
python -m src.main --output-file deals_latest.md
```

### Run Unit Tests
```bash
pytest -v
```


## NotebookLM prompts
Ready-made meal-plan and £150 shopping-list prompts live in [docs/notebooklm_prompts.md](docs/notebooklm_prompts.md).
