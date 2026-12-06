/**
 * recipe_library_archiver.gs
 *
 * Mobile-friendly Google Apps Script receiver (triggered via Google Form submit
 * OR self-sent Gmail label `Recipes/Save` / `[Recipe]` subject) that formats
 * accepted recipes into household-calibrated Markdown via the free Gemini API
 * and appends them into categorised `Recipe Library` Google Docs in Google Drive
 * (ready to sync as sources in Gemini Notebook).
 *
 * Required Script Properties (Project Settings -> Script Properties):
 *   - DRIVE_FOLDER_ID : Google Drive Folder ID holding all Gemini Notebook docs
 *   - GEMINI_API_KEY  : (Recommended) Free-tier Gemini API key from Google AI Studio
 */

const RECIPE_ARCHIVER_CONFIG = {
  RECIPE_INBOX_LABEL: 'Recipes/Save',
  RECIPE_ARCHIVED_LABEL: 'Recipes/Archived',
  GEMINI_MODELS: ['gemini-2.5-flash-preview', 'gemini-2.0-flash-lite'],
  MAX_SOURCE_CHARS: 14000,
  CATEGORIES: {
    POULTRY_MEAT: 'Recipe Library - Poultry & Meat',
    FISH_SEAFOOD: 'Recipe Library - Fish & Seafood',
    QUICK_AIR_FRYER: 'Recipe Library - Quick Weeknight & Air Fryer',
    SLOW_COOKER_BATCH: 'Recipe Library - Slow Cooker & Batch Prep',
    VEG_SIDES_STAPLES: 'Recipe Library - Vegetarian, Sides & Staples',
    HIGH_PROTEIN_SNACKS: 'Recipe Library - High-Protein Snacks & Prep',
  },
};

const RECIPE_SYSTEM_PROMPT = [
  'You are a culinary archivist formatting accepted recipes for a UK household Recipe Library synced with Gemini Notebook.',
  '',
  'HOUSEHOLD CONTEXT:',
  '- Servings: Scale ingredients for 2 adults (1 male who eats ~10% larger portions and snacks heavily; 1 female — note ~55%/45% plating split or extra lunch-prep portion where helpful). No allergies or dietary restrictions.',
  '- Units & Store: Use UK metric measurements (g, kg, ml, tsp, tbsp, °C fan) and UK supermarket ingredient names (Tesco primary).',
  '- Kitchen Equipment: Two-drawer air fryer, oven, hob, microwave, slow cooker, food processor. Highlight two-drawer air fryer or slow cooker timings whenever suitable.',
  '',
  'ALLOWED CATEGORY KEYS (pick the single best match):',
  '- POULTRY_MEAT (chicken, beef, pork, lamb, steak, mince mains)',
  '- FISH_SEAFOOD (salmon fillets, cod, prawns, easy fish dishes)',
  '- QUICK_AIR_FRYER (under-30-min weeknight meals or two-drawer air fryer hero recipes)',
  '- SLOW_COOKER_BATCH (stews, curries, chillies, pulled meats, batch meal prep)',
  '- VEG_SIDES_STAPLES (veg mains, sides, sauces, bread/wraps, store-cupboard dishes)',
  '- HIGH_PROTEIN_SNACKS (protein snacks, savoury prep, dips, snack bars/bites for heavy snacker)',
  '',
  'RESPONSE FORMAT:',
  'Return strictly valid JSON (no markdown code fences around the JSON) with keys:',
  '{',
  '  "title": "Clean Recipe Title",',
  '  "category_key": "ONE_OF_THE_6_KEYS_ABOVE",',
  '  "markdown": "## Clean Recipe Title\\n\\n- **Servings:** 2 Adults (1.1x + 1.0x split)\\n- **Prep / Cook Time:** ...\\n- **Equipment:** ...\\n\\n### Ingredients (Tesco Shopping List Ready)\\n- ...\\n\\n### Method\\n1. ...\\n\\n### Household & Air Fryer / Batch Notes\\n- ..."',
  '}',
].join('\n');

/**
 * One-time bootstrap: pre-creates `Active Supermarket Deals` and all 6 categorised
 * `Recipe Library` Google Docs inside `DRIVE_FOLDER_ID` so they can all be linked
 * immediately in Gemini Notebook.
 */
function initializeDriveFolderAndDocs() {
  const props = PropertiesService.getScriptProperties();
  const folder = getTargetDriveFolder_(props);

  // Ensure Gmail labels for mobile email recipe ingestion exist
  ensureRecipeLabel_(RECIPE_ARCHIVER_CONFIG.RECIPE_INBOX_LABEL);
  ensureRecipeLabel_(RECIPE_ARCHIVER_CONFIG.RECIPE_ARCHIVED_LABEL);

  // Ensure Active Supermarket Deals doc exists
  const dealsTitle = 'Active Supermarket Deals';
  const dealsDoc = getOrCreateDocInFolder_(
    folder,
    dealsTitle,
    '# 🛒 Active Supermarket Deals\n\n_Initialised for Deal Harvester & Gemini Notebook._\n'
  );
  if (!props.getProperty('ACTIVE_DEALS_DOC_ID')) {
    props.setProperty('ACTIVE_DEALS_DOC_ID', dealsDoc.getId());
  }
  Logger.log('Verified `%s` -> ID: %s', dealsTitle, dealsDoc.getId());

  // Ensure all categorised Recipe Library docs exist
  const catKeys = Object.keys(RECIPE_ARCHIVER_CONFIG.CATEGORIES);
  for (let i = 0; i < catKeys.length; i++) {
    const docTitle = RECIPE_ARCHIVER_CONFIG.CATEGORIES[catKeys[i]];
    const header = [
      '# 📖 ' + docTitle,
      '',
      '- **Household Standard:** Scaled for 2 UK adults (1 male ~10% larger portion + heavy snacker; 1 female)',
      '- **Kitchen Equipment:** Two-drawer air fryer, oven, hob, microwave, slow cooker, food processor',
      '- **Primary Supermarket:** Tesco',
      '',
      '---',
      '',
    ].join('\n');
    const doc = getOrCreateDocInFolder_(folder, docTitle, header);
    Logger.log('Verified `%s` -> ID: %s', docTitle, doc.getId());
  }
}

/**
 * Trigger handler for Google Form submissions (`From form -> On form submit`).
 *
 * Expected Form questions (flexible matching by title):
 *   1. Recipe Title or URL (optional if pasted in content)
 *   2. Recipe Text / URL / Ingredients & Method
 *   3. Category Override (optional dropdown matching category names or "Auto-Detect")
 *   4. Household Notes (optional)
 */
function onRecipeFormSubmit(e) {
  if (!e || !e.namedValues && !e.response) {
    Logger.log('onRecipeFormSubmit called without event payload.');
    return;
  }

  let titleHint = '';
  let rawContent = '';
  let categoryOverride = '';
  let notes = '';

  if (e.namedValues) {
    const keys = Object.keys(e.namedValues);
    for (let i = 0; i < keys.length; i++) {
      const k = keys[i].toLowerCase();
      const val = (e.namedValues[keys[i]] || []).join('\n').trim();
      if (!val) continue;
      if (k.indexOf('category') !== -1) {
        categoryOverride = val;
      } else if (k.indexOf('note') !== -1 || k.indexOf('rating') !== -1) {
        notes = val;
      } else if (k.indexOf('title') !== -1 || k.indexOf('name') !== -1) {
        titleHint = val;
      } else {
        rawContent += (rawContent ? '\n\n' : '') + val;
      }
    }
  } else if (e.response) {
    const itemResponses = e.response.getItemResponses();
    for (let i = 0; i < itemResponses.length; i++) {
      const qTitle = itemResponses[i].getItem().getTitle().toLowerCase();
      const val = String(itemResponses[i].getResponse() || '').trim();
      if (!val) continue;
      if (qTitle.indexOf('category') !== -1) {
        categoryOverride = val;
      } else if (qTitle.indexOf('note') !== -1) {
        notes = val;
      } else if (qTitle.indexOf('title') !== -1 || qTitle.indexOf('name') !== -1) {
        titleHint = val;
      } else {
        rawContent += (rawContent ? '\n\n' : '') + val;
      }
    }
  }

  if (!rawContent && titleHint) {
    rawContent = titleHint;
  }

  archiveSingleRecipe_({
    titleHint: titleHint,
    rawContent: rawContent,
    categoryOverride: categoryOverride,
    notes: notes,
    sourceChannel: 'Google Form',
  });
}

/**
 * Time-driven trigger handler: polls Gmail for self-sent mobile recipes
 * (labelled `Recipes/Save` OR subject starting with `[Recipe]`).
 */
function processRecipeEmails() {
  const inboxLabel = ensureRecipeLabel_(RECIPE_ARCHIVER_CONFIG.RECIPE_INBOX_LABEL);
  const archivedLabel = ensureRecipeLabel_(RECIPE_ARCHIVER_CONFIG.RECIPE_ARCHIVED_LABEL);

  const query =
    '(label:' +
    RECIPE_ARCHIVER_CONFIG.RECIPE_INBOX_LABEL +
    ' OR subject:"[Recipe]") -label:' +
    RECIPE_ARCHIVER_CONFIG.RECIPE_ARCHIVED_LABEL;

  const threads = GmailApp.search(query, 0, 10);
  if (!threads || threads.length === 0) {
    Logger.log('No pending recipe emails found.');
    return;
  }

  for (let i = 0; i < threads.length; i++) {
    const messages = threads[i].getMessages();
    for (let j = 0; j < messages.length; j++) {
      const msg = messages[j];
      const rawSubject = (msg.getSubject() || '').replace(/^\s*\[recipe\]\s*[-:]?\s*/i, '').trim();
      const plainBody = (msg.getPlainBody() || '').trim() || stripHtmlSimple_(msg.getBody() || '');
      if (!plainBody && !rawSubject) {
        continue;
      }

      archiveSingleRecipe_({
        titleHint: rawSubject,
        rawContent: plainBody,
        categoryOverride: '',
        notes: '',
        sourceChannel: 'Gmail Mobile Share',
      });
    }
    threads[i].addLabel(archivedLabel);
    threads[i].removeLabel(inboxLabel);
  }
}

/**
 * Core recipe ingestion: resolves URLs if needed, formats via Gemini, and appends to target Google Doc.
 */
function archiveSingleRecipe_(submission) {
  const props = PropertiesService.getScriptProperties();
  const folder = getTargetDriveFolder_(props);
  const apiKey = (props.getProperty('GEMINI_API_KEY') || '').trim();

  let combinedSource = [
    submission.titleHint ? 'Title / Link Hint: ' + submission.titleHint : '',
    submission.rawContent || '',
    submission.notes ? 'Household Notes: ' + submission.notes : '',
  ]
    .filter(Boolean)
    .join('\n\n');

  // If a recipe URL is present in titleHint or rawContent, fetch readable page content
  const urlMatch = combinedSource.match(/https?:\/\/[^\s<>")]+/i);
  const sourceUrl = urlMatch ? urlMatch[0] : '';
  if (sourceUrl) {
    const fetchedPage = fetchRecipeUrlContent_(sourceUrl);
    if (fetchedPage) {
      combinedSource += '\n\nFetched Webpage Recipe Data:\n' + fetchedPage;
    }
  }
  combinedSource = combinedSource.substring(0, RECIPE_ARCHIVER_CONFIG.MAX_SOURCE_CHARS);

  let structured = null;
  if (apiKey) {
    structured = formatRecipeWithGemini_(apiKey, combinedSource, sourceUrl);
  }
  if (!structured) {
    structured = fallbackFormatRecipe_(submission, combinedSource, sourceUrl);
  }

  const targetCategoryKey = resolveCategoryKey_(submission.categoryOverride, structured.category_key, combinedSource);
  const targetDocTitle =
    RECIPE_ARCHIVER_CONFIG.CATEGORIES[targetCategoryKey] ||
    RECIPE_ARCHIVER_CONFIG.CATEGORIES.QUICK_AIR_FRYER;

  const doc = getOrCreateDocInFolder_(
    folder,
    targetDocTitle,
    '# 📖 ' + targetDocTitle + '\n\n---\n\n'
  );
  const body = doc.getBody();
  const existingText = body.getText() || '';

  // Guard against accidental duplicate recipe title in the same category doc
  const headingProbe = '## ' + structured.title.trim();
  if (existingText.toLowerCase().indexOf(headingProbe.toLowerCase()) !== -1) {
    Logger.log('Recipe "%s" already exists in `%s`; skipping duplicate append.', structured.title, targetDocTitle);
    return;
  }

  const archivedDate = Utilities.formatDate(new Date(), 'Europe/London', 'yyyy-MM-dd');
  const metadataFooter = [
    '',
    '- **Archived:** ' + archivedDate + ' via ' + submission.sourceChannel + (sourceUrl ? ' | [Original Source](' + sourceUrl + ')' : ''),
    '',
    '---',
    '',
  ].join('\n');

  body.appendParagraph('\n' + structured.markdown.trim() + '\n' + metadataFooter);
  doc.saveAndClose();

  Logger.log('Archived recipe "%s" into `%s` (%s).', structured.title, targetDocTitle, doc.getId());
}

function formatRecipeWithGemini_(apiKey, combinedSource, sourceUrl) {
  const userPrompt = [
    sourceUrl ? 'Source URL: ' + sourceUrl : '',
    'Raw Recipe Submission:',
    combinedSource,
  ]
    .filter(Boolean)
    .join('\n\n');

  for (let m = 0; m < RECIPE_ARCHIVER_CONFIG.GEMINI_MODELS.length; m++) {
    const model = RECIPE_ARCHIVER_CONFIG.GEMINI_MODELS[m];
    const endpoint =
      'https://generativelanguage.googleapis.com/v1beta/models/' +
      encodeURIComponent(model) +
      ':generateContent?key=' +
      encodeURIComponent(apiKey);

    const payload = {
      systemInstruction: { parts: [{ text: RECIPE_SYSTEM_PROMPT }] },
      contents: [{ role: 'user', parts: [{ text: userPrompt }] }],
      generationConfig: {
        temperature: 0.2,
        responseMimeType: 'application/json',
      },
    };

    try {
      const resp = UrlFetchApp.fetch(endpoint, {
        method: 'post',
        contentType: 'application/json',
        payload: JSON.stringify(payload),
        muteHttpExceptions: true,
      });
      if (resp.getResponseCode() >= 200 && resp.getResponseCode() < 300) {
        const parsedResp = JSON.parse(resp.getContentText());
        const candidates = parsedResp.candidates || [];
        if (candidates.length > 0 && candidates[0].content && candidates[0].content.parts) {
          const rawJsonText = candidates[0].content.parts
            .map(function (p) {
              return p.text || '';
            })
            .join('')
            .replace(/^```(?:json)?\s*\n/i, '')
            .replace(/\n```\s*$/i, '')
            .trim();
          const obj = JSON.parse(rawJsonText);
          if (obj && obj.title && obj.markdown) {
            return obj;
          }
        }
      }
    } catch (err) {
      Logger.log('Gemini recipe formatting error on %s: %s', model, err);
    }
  }
  return null;
}

function fallbackFormatRecipe_(submission, combinedSource, sourceUrl) {
  const title =
    (submission.titleHint && !/^https?:\/\//i.test(submission.titleHint)
      ? submission.titleHint
      : '') ||
    'Saved Household Recipe (' + Utilities.formatDate(new Date(), 'Europe/London', 'yyyy-MM-dd HH:mm') + ')';

  const catKey = inferRecipeCategoryOffline_(combinedSource);
  const md = [
    '## ' + title,
    '',
    '- **Servings:** 2 Adults *(scale ~55% / 45% for 1.1x + 1.0x household portions)*',
    '- **Kitchen Equipment Available:** Two-drawer air fryer, oven, hob, microwave, slow cooker, food processor',
    sourceUrl ? '- **Source Link:** ' + sourceUrl : '',
    submission.notes ? '- **Household Notes:** ' + submission.notes : '',
    '',
    '### Recipe Details',
    (submission.rawContent || combinedSource).trim(),
  ]
    .filter(Boolean)
    .join('\n');

  return {
    title: title,
    category_key: catKey,
    markdown: md,
  };
}

function resolveCategoryKey_(overrideText, modelKey, fallbackBlob) {
  const ov = (overrideText || '').toLowerCase().trim();
  if (ov && ov.indexOf('auto') === -1) {
    if (ov.indexOf('fish') !== -1 || ov.indexOf('seafood') !== -1) return 'FISH_SEAFOOD';
    if (ov.indexOf('slow') !== -1 || ov.indexOf('batch') !== -1) return 'SLOW_COOKER_BATCH';
    if (ov.indexOf('air fryer') !== -1 || ov.indexOf('quick') !== -1 || ov.indexOf('weeknight') !== -1) return 'QUICK_AIR_FRYER';
    if (ov.indexOf('snack') !== -1 || ov.indexOf('protein') !== -1) return 'HIGH_PROTEIN_SNACKS';
    if (ov.indexOf('veg') !== -1 || ov.indexOf('side') !== -1 || ov.indexOf('staple') !== -1) return 'VEG_SIDES_STAPLES';
    if (ov.indexOf('poultry') !== -1 || ov.indexOf('meat') !== -1) return 'POULTRY_MEAT';
  }
  if (modelKey && RECIPE_ARCHIVER_CONFIG.CATEGORIES[modelKey]) {
    return modelKey;
  }
  return inferRecipeCategoryOffline_(fallbackBlob);
}

function inferRecipeCategoryOffline_(text) {
  const lower = (text || '').toLowerCase();
  if (/\b(salmon|cod|haddock|prawn|sea\s*bass|trout|fish)\b/.test(lower)) return 'FISH_SEAFOOD';
  if (/\b(slow\s+cooker|crockpot|batch|stew|casserole|pulled\s+pork|brisket|chilli)\b/.test(lower)) return 'SLOW_COOKER_BATCH';
  if (/\b(air\s*fryer|15\s*min|20\s*min|quick)\b/.test(lower)) return 'QUICK_AIR_FRYER';
  if (/\b(protein\s+ball|protein\s+bar|snack|dip|hummus|flapjack|prep\s+snack)\b/.test(lower)) return 'HIGH_PROTEIN_SNACKS';
  if (/\b(chicken|beef|pork|lamb|steak|mince|turkey|sausage)\b/.test(lower)) return 'POULTRY_MEAT';
  return 'VEG_SIDES_STAPLES';
}

function fetchRecipeUrlContent_(url) {
  try {
    const resp = UrlFetchApp.fetch(url, {
      method: 'get',
      muteHttpExceptions: true,
      followRedirects: true,
      headers: {
        'User-Agent': 'Mozilla/5.0 (compatible; DealHarvesterRecipeArchiver/1.0)',
      },
    });
    if (resp.getResponseCode() < 200 || resp.getResponseCode() >= 300) {
      return '';
    }
    const html = resp.getContentText() || '';

    // Prefer structured Recipe JSON-LD if present on food blogs/BBC Good Food/Tesco Real Food
    const ldMatches = html.match(/<script[^>]*type=["']application\/ld\+json["'][^>]*>([\s\S]*?)<\/script>/gi) || [];
    for (let i = 0; i < ldMatches.length; i++) {
      const inner = ldMatches[i]
        .replace(/^<script[^>]*>/i, '')
        .replace(/<\/script>$/i, '')
        .trim();
      if (inner.indexOf('recipeIngredient') !== -1 || inner.indexOf('"Recipe"') !== -1) {
        return inner.substring(0, 9000);
      }
    }

    return stripHtmlSimple_(html).substring(0, 9000);
  } catch (err) {
    Logger.log('Could not fetch recipe URL %s: %s', url, err);
    return '';
  }
}

function getTargetDriveFolder_(props) {
  const folderId = (props.getProperty('DRIVE_FOLDER_ID') || '').trim();
  if (!folderId) {
    throw new Error('Missing DRIVE_FOLDER_ID in Script Properties.');
  }
  return DriveApp.getFolderById(folderId);
}

function getOrCreateDocInFolder_(folder, docTitle, initialText) {
  const existing = folder.getFilesByName(docTitle);
  if (existing.hasNext()) {
    return DocumentApp.openById(existing.next().getId());
  }
  const created = DocumentApp.create(docTitle);
  if (initialText) {
    created.getBody().setText(initialText);
    created.saveAndClose();
  }
  const file = DriveApp.getFileById(created.getId());
  file.moveTo(folder);
  return DocumentApp.openById(created.getId());
}

function ensureRecipeLabel_(labelName) {
  const parts = labelName.split('/');
  let acc = '';
  let lastLabel = null;
  for (let i = 0; i < parts.length; i++) {
    acc = i === 0 ? parts[0] : acc + '/' + parts[i];
    lastLabel = GmailApp.getUserLabelByName(acc) || GmailApp.createLabel(acc);
  }
  return lastLabel;
}

function stripHtmlSimple_(html) {
  return (html || '')
    .replace(/<style[\s\S]*?<\/style>/gi, ' ')
    .replace(/<script[\s\S]*?<\/script>/gi, ' ')
    .replace(/<br\s*\/?>/gi, '\n')
    .replace(/<\/p>/gi, '\n')
    .replace(/<[^>]+>/g, ' ')
    .replace(/[ \t]+/g, ' ')
    .replace(/\n{3,}/g, '\n\n')
    .trim();
}
