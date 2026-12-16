# Google Apps Script Setup Guide — Gmail Deals Ingestor & Mobile Recipe Library Archiver

This folder contains two V8 Google Apps Script modules that run **100% free (£0/month)** inside your personal Google account:

1. **`gmail_deals_ingestor.gs`** — Captures weekly **Tesco Clubcard** and UK supermarket promotional/voucher emails from Gmail, normalises them using the free Gemini API, and merges them into the `<!-- SECTION:GMAIL_PROMOS_START -->` block of `Active Supermarket Deals` **without overwriting** the scraped Trolley & HotUKDeals section managed by GitHub Actions.
2. **`recipe_library_archiver.gs`** — Mobile-friendly recipe receiver (triggered via a **Google Form** on your phone's home screen **or** a self-sent **Gmail** message) that scales recipes for your household (2 adults: ~1.1x + 1.0x portions, UK metric units, two-drawer air fryer / slow cooker notes) and appends clean Markdown into categorised **Recipe Library** Google Docs.

Both `.gs` files are safely namespaced to live together inside **one** Google Apps Script project.

---

## Step 1: Create Your Dedicated Google Drive Folder

1. Open [Google Drive](https://drive.google.com) and create a new folder named **`Grocery & Recipe Intelligence`**.
2. Open the folder and copy the **Folder ID** from the browser URL:
   ```text
   https://drive.google.com/drive/folders/<YOUR_DRIVE_FOLDER_ID>
   ```

---

## Step 2: Create the Google Apps Script Project & Configure Script Properties

1. Visit [script.google.com](https://script.google.com) and click **New project**.
2. Rename the project to **`Deal Harvester & Recipe Library`**.
3. Rename the default `Code.gs` file to **`gmail_deals_ingestor.gs`** and paste the contents of `apps_script/gmail_deals_ingestor.gs`.
4. Click the **`+`** icon next to **Files** -> **Script**, name it **`recipe_library_archiver`** (`.gs` is added automatically), and paste the contents of `apps_script/recipe_library_archiver.gs`.
5. Click the **Project Settings** gear icon (⚙️) on the left sidebar -> scroll down to **Script Properties** -> click **Add script property** and add:

| Property | Value | Notes |
| :--- | :--- | :--- |
| `DRIVE_FOLDER_ID` | `<YOUR_DRIVE_FOLDER_ID>` | Required — folder where all Google Docs live |
| `GEMINI_API_KEY` | `<YOUR_AI_STUDIO_KEY>` | Free-tier key from [Google AI Studio](https://aistudio.google.com/apikey) |
| `WEBHOOK_SECRET` | `<RANDOM_LONG_SECRET>` | Required for keyless GitHub Actions sync (e.g. a 32+ char random passphrase) |
| `ACTIVE_DEALS_DOC_ID` | *(Leave blank initially or paste Doc ID)* | Auto-populated in Step 3 if left blank |

6. Click **Save script properties**.

---

## Step 3: Initialise All Google Docs & Deploy the Keyless Webhook

### 3A. Create the Google Docs (One Click)
1. Return to the **Editor** (`< >` icon) and open `recipe_library_archiver.gs`.
2. In the top toolbar dropdown, select **`initializeDriveFolderAndDocs`** and click **Run**.
3. Approve the Google OAuth permission prompt (*Review permissions -> Choose your Google account -> Advanced -> Go to Deal Harvester & Recipe Library -> Allow*).
4. Check the **Execution log** at the bottom — the script automatically creates:
   - `Active Supermarket Deals` *(and saves its Document ID into `ACTIVE_DEALS_DOC_ID` in Script Properties!)*
   - `Recipe Library - Poultry & Meat`
   - `Recipe Library - Fish & Seafood`
   - `Recipe Library - Quick Weeknight & Air Fryer`
   - `Recipe Library - Slow Cooker & Batch Prep`
   - `Recipe Library - Vegetarian, Sides & Staples`
   - `Recipe Library - High-Protein Snacks & Prep`
   - Plus the Gmail labels `SupermarketDeals/ToIngest`, `SupermarketDeals/Processed`, `Recipes/Save`, and `Recipes/Archived` (run `setupGmailDealsLabels` once as well to create the deal labels immediately).

### 3B. Deploy the Keyless Web App Webhook (Zero GCP / No Service Account)
1. In the Apps Script editor, click **Deploy** (top-right blue button) -> **New deployment**.
2. Click the gear icon (⚙️) next to **Select type** -> choose **Web app**.
3. Configure:
   - **Description:** `Deal Harvester Webhook`
   - **Execute as:** `Me (<your-email>)`
   - **Who has access:** `Anyone` *(required so GitHub Actions can POST to it; every request is verified against `WEBHOOK_SECRET` inside `doPost`)*
4. Click **Deploy** (authorise again if prompted).
5. Copy the **Web app URL** (`https://script.google.com/macros/s/.../exec`) — this is your `APPS_SCRIPT_WEBHOOK_URL` secret in GitHub Actions, paired with your `WEBHOOK_SECRET` as `APPS_SCRIPT_WEBHOOK_SECRET`.

> **Tip:** If you ever update `gmail_deals_ingestor.gs` later, click **Deploy -> Manage deployments -> Edit (pencil) -> Version: New version -> Deploy** so the live `/exec` URL picks up your changes.

---

## Step 4: Configure Gmail Filter for Tesco Clubcard & Supermarket Promo Emails

Even though `gmail_deals_ingestor.gs` includes a smart default search query, adding a Gmail filter guarantees every personalised Clubcard voucher email is captured:

1. Open [Gmail](https://mail.google.com) -> click the **Show search options** sliders icon in the top search bar.
2. Set:
   - **From:** `tesco.com OR clubcard.co.uk OR sainsburys.co.uk OR nectar.com OR ocado.com OR morrisons.com OR asda.com`
   - **Has the words:** `clubcard OR voucher OR coupon OR offer OR save OR points OR nectar`
3. Click **Create filter**:
   - Tick **Apply the label:** `SupermarketDeals/ToIngest`
   - *(Optional)* Tick **Also apply filter to matching conversations**
4. Click **Create filter**.

---

## Step 5: Set Up Mobile-Friendly Recipe Capture (Form + Gmail Share)

You can capture recipes from your phone using **either or both** methods below:

### Option A: Mobile Home-Screen Google Form (Recommended)

1. Open your **`Grocery & Recipe Intelligence`** Drive folder -> click **+ New -> Google Forms -> Blank form**.
2. Name the form **`Save to Recipe Library`** and add 4 quick questions:
   1. **Recipe Title or URL** *(Short answer — Not required)*
   2. **Recipe Content / URL / Ingredients & Method** *(Paragraph — Required)*
   3. **Category Override** *(Dropdown — Not required)* with options:
      - `Auto-Detect (Gemini)`
      - `Poultry & Meat`
      - `Fish & Seafood`
      - `Quick Weeknight & Air Fryer`
      - `Slow Cooker & Batch Prep`
      - `Vegetarian, Sides & Staples`
      - `High-Protein Snacks & Prep`
   4. **Household Notes** *(Short answer — Not required, e.g. "Crispy in two-drawer air fryer, 190°C 12 mins")*
3. Link the Form to your Apps Script trigger:
   - Copy the **Form ID** from the Google Form edit URL (`https://docs.google.com/forms/d/<FORM_ID>/edit`).
   - Or if you created a standalone Apps Script project, you can attach an installable Form trigger via a tiny one-time helper in the Apps Script editor:
     ```javascript
     function attachFormTriggerOnce() {
       ScriptApp.newTrigger('onRecipeFormSubmit')
         .forForm('<PASTE_YOUR_GOOGLE_FORM_ID>')
         .onFormSubmit()
         .create();
     }
     ```
     *(Alternatively, open the Form -> `⋮` menu -> **Script editor** and paste `recipe_library_archiver.gs` directly, then add trigger `onRecipeFormSubmit` -> **From form** -> **On form submit**).*
4. Open the Form's responder link (`Send -> Link`) on your phone in Safari (iOS) or Chrome (Android) and tap **Add to Home Screen** for 1-tap recipe saving!

### Option B: Zero-App Gmail Mobile Share (`[Recipe]` or `Recipes/Save` Label)

From any browser, Instagram/TikTok caption, BBC Good Food page, or Gemini mobile chat on your phone:
- Tap **Share -> Gmail**, address it to **yourself**, and either:
  - Start the subject with **`[Recipe]`** *(e.g. `[Recipe] Honey Soy Air Fryer Salmon`)*, **OR**
  - Apply the Gmail label **`Recipes/Save`**.
- You can paste just a recipe URL, raw text, or Gemini-generated meal ideas — `processRecipeEmails()` fetches any linked webpage JSON-LD automatically, formats it for your household, and appends it to the matching `Recipe Library` Google Doc!

---

## Step 6: Enable Automated Time-Driven Triggers

1. In your Apps Script project, click the **Triggers** alarm-clock icon (⏰) in the left sidebar.
2. Click **+ Add Trigger** for **Gmail Clubcard Deals Ingestion**:
   - **Choose which function to run:** `runGmailDealsIngestor`
   - **Select event source:** `Time-driven`
   - **Select type of time based trigger:** `Day timer`
   - **Select time of day:** `6am to 7am` *(runs daily to catch weekly Tesco Clubcard statement/coupon drops as soon as they arrive)*
   - Click **Save**.
3. Click **+ Add Trigger** for **Mobile Gmail Recipe Archiver**:
   - **Choose which function to run:** `processRecipeEmails`
   - **Select event source:** `Time-driven`
   - **Select type of time based trigger:** `Minutes timer`
   - **Select minute interval:** `Every 15 minutes` *(or `Every 30 minutes` — well within Apps Script free daily quotas)*
   - Click **Save**.

---

## Step 7: Connect & Sync Sources in Gemini Notebook (NotebookLM)

1. Open [NotebookLM](https://notebooklm.google.com) and create a notebook called **`Household Meal Planner & Tesco Optimiser`**.
2. Click **+ Add source -> Google Drive -> Google Docs** and select all **7 Google Docs** from your `Grocery & Recipe Intelligence` folder:
   - `Active Supermarket Deals`
   - All 6 `Recipe Library - ...` documents
3. Whenever you plan your weekly £150 Tesco shop, open your notebook (click **Click to sync with Google Drive** inside a source view if it was updated moments ago) and ask prompts like:
   - *"Plan 5 dinners + high-protein snacks for 2 adults (male 1.1x portions + heavy snacker) under £150 using this week's Tesco Clubcard & easy fish deals, prioritising our two-drawer air fryer and slow cooker."*
