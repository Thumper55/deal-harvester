/**
 * gmail_deals_ingestor.gs
 *
 * Google Apps Script (V8) that captures weekly Tesco Clubcard and secondary UK
 * supermarket promotional emails from Gmail, normalises them using the free
 * Gemini API (with regex fallback), and merges them into the living
 * `Active Supermarket Deals` Google Doc without overwriting scraped public deals.
 *
 * Required Script Properties (Project Settings -> Script Properties):
 *   - ACTIVE_DEALS_DOC_ID : Google Doc ID for `Active Supermarket Deals`
 *   - GEMINI_API_KEY      : (Recommended) Free-tier Gemini API key from Google AI Studio
 *   - DRIVE_FOLDER_ID     : (Optional) Dedicated Gemini Notebook Google Drive folder ID
 */

const DEALS_INGESTOR_CONFIG = {
  DOC_TITLE: 'Active Supermarket Deals',
  INGEST_LABEL: 'SupermarketDeals/ToIngest',
  PROCESSED_LABEL: 'SupermarketDeals/Processed',
  SCRAPED_START_MARKER: '<!-- SECTION:SCRAPED_DEALS_START -->',
  SCRAPED_END_MARKER: '<!-- SECTION:SCRAPED_DEALS_END -->',
  GMAIL_START_MARKER: '<!-- SECTION:GMAIL_PROMOS_START -->',
  GMAIL_END_MARKER: '<!-- SECTION:GMAIL_PROMOS_END -->',
  GEMINI_MODELS: ['gemini-3.5-flash-lite', 'gemini-flash-lite-latest'],
  MAX_THREADS_PER_RUN: 15,
  MAX_EMAIL_CHARS: 10000,
  DEFAULT_SEARCH_QUERY:
    '(' +
    'label:SupermarketDeals/ToIngest OR ' +
    'from:(tesco.com OR clubcard.co.uk OR sainsburys.co.uk OR nectar.com OR asda.com OR morrisons.com OR ocado.com) ' +
    'subject:(clubcard OR voucher OR coupon OR offer OR save OR points OR nectar OR discount)' +
    ') newer_than:14d -label:SupermarketDeals/Processed',
};

const DEALS_HOUSEHOLD_PROMPT = [
  'You are curating the Personal Email & Clubcard Vouchers section of `Active Supermarket Deals` for a UK household.',
  'Household rules:',
  '- 2 adults (1 male who eats ~10% more and snacks heavily; 1 female). No allergies/restrictions.',
  '- Eats meat; likes fish (rarely cooked at home — highlight easy fish deals like salmon fillets with ⭐ EASY FISH PICK).',
  '- Primary supermarket: Tesco (prioritise Tesco Clubcard coupons, £-off-basket vouchers, personalised Clubcard Prices, and bonus point offers first).',
  '- Secondary UK delivery supermarkets for comparison: Sainsbury\'s, Asda, Morrisons, Ocado.',
  '- Weekly grocery budget: £150/week. Kitchen: Two-drawer air fryer, oven, hob, microwave, slow cooker, food processor.',
  '- Priority categories: Fresh Meat, Poultry, Fish, Fresh Vegetables & Fruit, Dairy/Eggs, Store-Cupboard Staples, High-Protein/Bulk Snacks.',
  '- Deprioritise alcohol, confectionery, and baby/pet items unless exceptional multi-buy or >=40% discount.',
  '- Merge newly extracted offers with any STILL-VALID existing offers provided below, dropping expired offers (today\'s date is provided).',
  '- Output clean Markdown ONLY starting with `## 📧 Personal Tesco Clubcard & Supermarket Email Offers` (no outer ```markdown fences).',
].join('\n');

/**
 * One-time helper: creates Gmail labels used by the ingestor.
 */
function setupGmailDealsLabels() {
  ensureGmailLabel_(DEALS_INGESTOR_CONFIG.INGEST_LABEL);
  ensureGmailLabel_(DEALS_INGESTOR_CONFIG.PROCESSED_LABEL);
  Logger.log('Gmail labels verified: %s, %s', DEALS_INGESTOR_CONFIG.INGEST_LABEL, DEALS_INGESTOR_CONFIG.PROCESSED_LABEL);
}

/**
 * Main entry point for a daily or twice-weekly time-driven trigger.
 */
function runGmailDealsIngestor() {
  const props = PropertiesService.getScriptProperties();
  const processedLabel = ensureGmailLabel_(DEALS_INGESTOR_CONFIG.PROCESSED_LABEL);
  const ingestLabel = ensureGmailLabel_(DEALS_INGESTOR_CONFIG.INGEST_LABEL);

  const customQuery = props.getProperty('GMAIL_DEALS_QUERY');
  const query = customQuery || DEALS_INGESTOR_CONFIG.DEFAULT_SEARCH_QUERY;

  const threads = GmailApp.search(query, 0, DEALS_INGESTOR_CONFIG.MAX_THREADS_PER_RUN);
  if (!threads || threads.length === 0) {
    Logger.log('No new supermarket promotional emails found matching query.');
    return;
  }

  const extractedEmails = [];
  for (let i = 0; i < threads.length; i++) {
    const messages = threads[i].getMessages();
    for (let j = 0; j < messages.length; j++) {
      const msg = messages[j];
      const cleanedBody = cleanPromoEmailBody_(msg);
      if (!cleanedBody) {
        continue;
      }
      extractedEmails.push({
        subject: msg.getSubject() || '(No Subject)',
        from: msg.getFrom() || '',
        dateIso: Utilities.formatDate(msg.getDate(), 'Europe/London', 'yyyy-MM-dd'),
        body: cleanedBody,
      });
    }
  }

  if (extractedEmails.length === 0) {
    Logger.log('Threads matched, but no readable promotional text was extracted.');
    return;
  }

  const doc = openOrCreateActiveDealsDoc_(props);
  const body = doc.getBody();
  const fullText = body.getText() || '';
  const existingGmailSection = extractSectionBetweenMarkers_(
    fullText,
    DEALS_INGESTOR_CONFIG.GMAIL_START_MARKER,
    DEALS_INGESTOR_CONFIG.GMAIL_END_MARKER
  );

  const apiKey = (props.getProperty('GEMINI_API_KEY') || '').trim();
  const todayUk = Utilities.formatDate(new Date(), 'Europe/London', 'yyyy-MM-dd HH:mm z');

  let updatedPromoMarkdown = '';
  if (apiKey) {
    updatedPromoMarkdown = normaliseEmailPromosWithGemini_(
      apiKey,
      extractedEmails,
      existingGmailSection,
      todayUk
    );
  }
  if (!updatedPromoMarkdown) {
    updatedPromoMarkdown = fallbackFormatEmailPromos_(extractedEmails, existingGmailSection, todayUk);
  }

  const mergedDocText = mergeGmailSectionIntoDocText_(fullText, updatedPromoMarkdown);
  body.setText(mergedDocText);
  doc.saveAndClose();

  // Mark threads as processed so they are not re-ingested on future runs
  for (let i = 0; i < threads.length; i++) {
    threads[i].addLabel(processedLabel);
    threads[i].removeLabel(ingestLabel);
  }

  Logger.log(
    'Successfully merged %s promotional email(s) into `%s` (%s).',
    extractedEmails.length,
    DEALS_INGESTOR_CONFIG.DOC_TITLE,
    doc.getId()
  );
}

/**
 * Calls free-tier Gemini API with model fallback to deduplicate & format email promos.
 */
function normaliseEmailPromosWithGemini_(apiKey, emails, existingSection, todayUk) {
  const userPrompt = [
    'Current UK Date/Time: ' + todayUk,
    '',
    'Existing Personal Email Offers Section (keep unexpired items, prune expired ones):',
    existingSection || '(None yet)',
    '',
    'Newly Received Supermarket Promotional Emails (JSON):',
    JSON.stringify(emails, null, 2),
  ].join('\n');

  for (let m = 0; m < DEALS_INGESTOR_CONFIG.GEMINI_MODELS.length; m++) {
    const model = DEALS_INGESTOR_CONFIG.GEMINI_MODELS[m];
    const url =
      'https://generativelanguage.googleapis.com/v1beta/models/' +
      encodeURIComponent(model) +
      ':generateContent?key=' +
      encodeURIComponent(apiKey);

    const payload = {
      systemInstruction: { parts: [{ text: DEALS_HOUSEHOLD_PROMPT }] },
      contents: [{ role: 'user', parts: [{ text: userPrompt }] }],
      generationConfig: { temperature: 0.2 },
    };

    try {
      const response = UrlFetchApp.fetch(url, {
        method: 'post',
        contentType: 'application/json',
        payload: JSON.stringify(payload),
        muteHttpExceptions: true,
      });
      const status = response.getResponseCode();
      if (status >= 200 && status < 300) {
        const json = JSON.parse(response.getContentText());
        const candidates = json.candidates || [];
        if (candidates.length > 0 && candidates[0].content && candidates[0].content.parts) {
          const text = candidates[0].content.parts
            .map(function (p) {
              return p.text || '';
            })
            .join('')
            .trim();
          const unfenced = stripMarkdownFenceDeals_(text);
          if (unfenced) {
            return unfenced;
          }
        }
      } else {
        Logger.log('Gemini model %s returned HTTP %s; trying fallback if available.', model, status);
      }
    } catch (err) {
      Logger.log('Error calling Gemini model %s: %s', model, err);
    }
  }
  return '';
}

/**
 * Deterministic regex fallback when GEMINI_API_KEY is omitted or temporarily rate-limited.
 */
function fallbackFormatEmailPromos_(emails, existingSection, todayUk) {
  const lines = [
    '## 📧 Personal Tesco Clubcard & Supermarket Email Offers',
    '',
    '- **Last Synced from Gmail:** ' + todayUk,
    '',
  ];

  const offerLineRe = /(£\s*\d+(?:\.\d{1,2})?\s*(?:off|when you spend|clubcard|voucher)|(?:\d+\s*(?:bonus\s*)?points?)|(?:\d+%\s*off)|(?:valid\s+until[^\n.]+)|(?:expires?[^\n.]+))/gi;

  for (let i = 0; i < emails.length; i++) {
    const mail = emails[i];
    lines.push('### ' + mail.subject + ' *(' + mail.dateIso + ')*');
    const matches = mail.body.match(offerLineRe) || [];
    const seen = {};
    let count = 0;
    for (let k = 0; k < matches.length && count < 12; k++) {
      const snippet = matches[k].replace(/\s+/g, ' ').trim();
      const key = snippet.toLowerCase();
      if (!seen[key]) {
        seen[key] = true;
        lines.push('- ' + snippet);
        count++;
      }
    }
    if (count === 0) {
      lines.push('- ' + mail.body.substring(0, 280).replace(/\s+/g, ' ').trim() + '...');
    }
    lines.push('');
  }

  if (existingSection && existingSection.indexOf('### ') !== -1) {
    lines.push('#### Previous Recent Email Offers');
    const prevBody = existingSection
      .replace(/^## 📧[^\n]*\n?/m, '')
      .replace(/^- \*\*Last Synced[^\n]*\n?/m, '')
      .trim();
    if (prevBody) {
      lines.push(prevBody.substring(0, 2500));
    }
  }

  return lines.join('\n').trim();
}

/**
 * Replaces ONLY the Gmail promos section inside `Active Supermarket Deals`, keeping scraped public deals intact.
 */
function mergeGmailSectionIntoDocText_(fullDocText, newGmailMarkdown) {
  const wrappedGmail = [
    DEALS_INGESTOR_CONFIG.GMAIL_START_MARKER,
    newGmailMarkdown.trim(),
    DEALS_INGESTOR_CONFIG.GMAIL_END_MARKER,
  ].join('\n');

  const startIdx = fullDocText.indexOf(DEALS_INGESTOR_CONFIG.GMAIL_START_MARKER);
  const endIdx = fullDocText.indexOf(DEALS_INGESTOR_CONFIG.GMAIL_END_MARKER);

  if (startIdx !== -1 && endIdx !== -1 && endIdx > startIdx) {
    const before = fullDocText.substring(0, startIdx).replace(/\s+$/, '');
    const after = fullDocText
      .substring(endIdx + DEALS_INGESTOR_CONFIG.GMAIL_END_MARKER.length)
      .replace(/^\s+/, '');
    return before + '\n\n' + wrappedGmail + (after ? '\n\n' + after : '\n');
  }

  const trimmedExisting = (fullDocText || '').trim();
  if (!trimmedExisting) {
    return [
      DEALS_INGESTOR_CONFIG.SCRAPED_START_MARKER,
      '# 🛒 Active Supermarket Deals',
      '',
      '_Awaiting scheduled GitHub Actions scrape (`scrape_deals.yml`)._',
      DEALS_INGESTOR_CONFIG.SCRAPED_END_MARKER,
      '',
      '---',
      '',
      wrappedGmail,
      '',
    ].join('\n');
  }

  return trimmedExisting + '\n\n---\n\n' + wrappedGmail + '\n';
}

function cleanPromoEmailBody_(message) {
  let raw = message.getPlainBody() || '';
  if (!raw || raw.trim().length < 40) {
    const html = message.getBody() || '';
    raw = html
      .replace(/<style[\s\S]*?<\/style>/gi, ' ')
      .replace(/<script[\s\S]*?<\/script>/gi, ' ')
      .replace(/<br\s*\/?>/gi, '\n')
      .replace(/<\/p>/gi, '\n')
      .replace(/<[^>]+>/g, ' ');
  }
  const cleaned = raw
    .replace(/https?:\/\/\S+/g, '') // Strip long tracking links
    .replace(/[ \t]+/g, ' ')
    .replace(/\n{3,}/g, '\n\n')
    .trim();
  return cleaned.substring(0, DEALS_INGESTOR_CONFIG.MAX_EMAIL_CHARS);
}

function extractSectionBetweenMarkers_(text, startMarker, endMarker) {
  const s = text.indexOf(startMarker);
  const e = text.indexOf(endMarker);
  if (s === -1 || e === -1 || e <= s) {
    return '';
  }
  return text.substring(s + startMarker.length, e).trim();
}

function openOrCreateActiveDealsDoc_(props) {
  const docId = (props.getProperty('ACTIVE_DEALS_DOC_ID') || '').trim();
  if (docId) {
    return DocumentApp.openById(docId);
  }
  const folderId = (props.getProperty('DRIVE_FOLDER_ID') || '').trim();
  if (folderId) {
    const folder = DriveApp.getFolderById(folderId);
    const files = folder.getFilesByName(DEALS_INGESTOR_CONFIG.DOC_TITLE);
    if (files.hasNext()) {
      const existing = files.next();
      props.setProperty('ACTIVE_DEALS_DOC_ID', existing.getId());
      return DocumentApp.openById(existing.getId());
    }
    const created = DocumentApp.create(DEALS_INGESTOR_CONFIG.DOC_TITLE);
    const file = DriveApp.getFileById(created.getId());
    file.moveTo(folder);
    props.setProperty('ACTIVE_DEALS_DOC_ID', created.getId());
    return created;
  }
  throw new Error(
    'Missing ACTIVE_DEALS_DOC_ID (or DRIVE_FOLDER_ID) in Script Properties.'
  );
}

function ensureGmailLabel_(labelName) {
  const parts = labelName.split('/');
  let acc = '';
  let lastLabel = null;
  for (let i = 0; i < parts.length; i++) {
    acc = i === 0 ? parts[0] : acc + '/' + parts[i];
    lastLabel = GmailApp.getUserLabelByName(acc) || GmailApp.createLabel(acc);
  }
  return lastLabel;
}

function stripMarkdownFenceDeals_(text) {
  return (text || '')
    .replace(/^```(?:markdown|md)?\s*\n/i, '')
    .replace(/\n```\s*$/i, '')
    .trim();
}

/**
 * Optional browser health-check for the deployed Apps Script Web App URL.
 */
function doGet() {
  return jsonResponse_({
    ok: true,
    service: 'Deal Harvester Webhook',
    message: 'Send a POST request with { secret, markdown } to update Active Supermarket Deals.',
  });
}

/**
 * Keyless Web App webhook receiver called by GitHub Actions (`src/drive_sync/gdocs_updater.py`).
 * Replaces ONLY the `<!-- SECTION:SCRAPED_DEALS_START -->` block while preserving personal
 * Gmail Tesco Clubcard offers.
 *
 * Required Script Property:
 *   - WEBHOOK_SECRET : Shared secret matching GitHub Secret `APPS_SCRIPT_WEBHOOK_SECRET`
 */
function doPost(e) {
  let lock = null;
  try {
    if (!e || !e.postData || !e.postData.contents) {
      return jsonResponse_({ ok: false, error: 'Missing POST JSON body.' });
    }

    const payload = JSON.parse(e.postData.contents);
    const props = PropertiesService.getScriptProperties();
    const expectedSecret = (props.getProperty('WEBHOOK_SECRET') || '').trim();
    const providedSecret = String(payload.secret || '').trim();

    if (!expectedSecret) {
      return jsonResponse_({
        ok: false,
        error: 'WEBHOOK_SECRET is not configured in Apps Script Project Settings -> Script Properties.',
      });
    }
    if (!constantTimeEquals_(providedSecret, expectedSecret)) {
      return jsonResponse_({ ok: false, error: 'Unauthorized: invalid webhook secret.' });
    }

    const scrapedMarkdown = String(payload.markdown || '').trim();
    if (!scrapedMarkdown) {
      return jsonResponse_({ ok: false, error: 'Missing non-empty "markdown" field in payload.' });
    }

    const preserveGmail = payload.preserve_gmail_section !== false;

    lock = LockService.getScriptLock();
    lock.waitLock(15000);

    const doc = openOrCreateActiveDealsDoc_(props);
    const body = doc.getBody();
    const existingText = body.getText() || '';
    const mergedText = mergeScrapedSectionIntoDocText_(existingText, scrapedMarkdown, preserveGmail);

    body.setText(mergedText);
    doc.saveAndClose();

    return jsonResponse_({
      ok: true,
      documentId: doc.getId(),
      charactersWritten: mergedText.length,
    });
  } catch (err) {
    return jsonResponse_({
      ok: false,
      error: err && err.message ? err.message : String(err),
    });
  } finally {
    if (lock) {
      try {
        lock.releaseLock();
      } catch (_ignored) {}
    }
  }
}

/**
 * Replaces ONLY the scraped deals section in `Active Supermarket Deals`, preserving Gmail promos.
 */
function mergeScrapedSectionIntoDocText_(fullDocText, scrapedMarkdown, preserveGmail) {
  const cleanScraped = scrapedMarkdown.trim();
  const wrappedScraped =
    cleanScraped.indexOf(DEALS_INGESTOR_CONFIG.SCRAPED_START_MARKER) !== -1
      ? cleanScraped
      : [
          DEALS_INGESTOR_CONFIG.SCRAPED_START_MARKER,
          cleanScraped,
          DEALS_INGESTOR_CONFIG.SCRAPED_END_MARKER,
        ].join('\n');

  if (!preserveGmail) {
    return wrappedScraped + '\n';
  }

  const existingGmailBody = extractSectionBetweenMarkers_(
    fullDocText || '',
    DEALS_INGESTOR_CONFIG.GMAIL_START_MARKER,
    DEALS_INGESTOR_CONFIG.GMAIL_END_MARKER
  );

  const wrappedGmail = existingGmailBody
    ? [
        DEALS_INGESTOR_CONFIG.GMAIL_START_MARKER,
        existingGmailBody,
        DEALS_INGESTOR_CONFIG.GMAIL_END_MARKER,
      ].join('\n')
    : [
        DEALS_INGESTOR_CONFIG.GMAIL_START_MARKER,
        '## 📧 Personal Tesco Clubcard & Supermarket Email Offers',
        '',
        '_Awaiting weekly Gmail promo sync (`apps_script/gmail_deals_ingestor.gs`). Personalised Tesco Clubcard coupons and supermarket email vouchers will be merged here automatically._',
        DEALS_INGESTOR_CONFIG.GMAIL_END_MARKER,
      ].join('\n');

  return wrappedScraped + '\n\n---\n\n' + wrappedGmail + '\n';
}

function constantTimeEquals_(a, b) {
  if (typeof a !== 'string' || typeof b !== 'string' || a.length !== b.length) {
    return false;
  }
  let diff = 0;
  for (let i = 0; i < a.length; i++) {
    diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  }
  return diff === 0;
}

function jsonResponse_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(
    ContentService.MimeType.JSON
  );
}
