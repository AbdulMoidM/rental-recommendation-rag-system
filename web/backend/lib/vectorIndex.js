const fs = require("fs");
const path = require("path");

const DEFAULT_VECTOR_INDEX_DIR = process.env.VECTOR_INDEX_DIR || "./data/vector_index/latest";
const DEFAULT_TOP_K = Number(process.env.VECTOR_TOP_K || 5);
const DEFAULT_EMBEDDING_MODEL = process.env.GEMINI_EMBEDDING_MODEL || "gemini-embedding-001";
const DEFAULT_SCAM_SCORE_PENALTY = Number(process.env.VECTOR_SCAM_SCORE_PENALTY || 0.15);
const DEFAULT_EXCLUDE_REVIEW_RECOMMENDED =
  String(process.env.VECTOR_EXCLUDE_REVIEW_RECOMMENDED || "false").toLowerCase() === "true";
const DEFAULT_EXCLUDE_CONFIRMED_SCAMS =
  String(process.env.VECTOR_EXCLUDE_CONFIRMED_SCAMS || "false").toLowerCase() === "true";

let cachedIndex = null;
let cachedIndexDir = null;

function getListingField(match, fieldName) {
  const listingValue = match.listing?.[fieldName];
  if (listingValue !== undefined && listingValue !== null && String(listingValue).trim() !== "") {
    return listingValue;
  }
  return match.metadata?.[fieldName];
}
function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function getRetryDelayMs(error, fallbackMs = 60000) {
  const retryInfo = error?.errorDetails?.find(
    (detail) => detail?.["@type"] === "type.googleapis.com/google.rpc.RetryInfo"
  );
  const retryDelay = retryInfo?.retryDelay;

  if (typeof retryDelay === "string") {
    const seconds = Number.parseFloat(retryDelay.replace(/s$/, ""));
    if (Number.isFinite(seconds) && seconds > 0) {
      return Math.ceil(seconds * 1000);
    }
  }

  return fallbackMs;
}

async function withGeminiRetry(task, label, maxAttempts = 5) {
  for (let attempt = 1; attempt <= maxAttempts; attempt += 1) {
    try {
      return await task();
    } catch (error) {
      const isRetryable = error?.status === 429 || error?.status >= 500;
      if (!isRetryable || attempt === maxAttempts) {
        throw error;
      }

      const delayMs = getRetryDelayMs(error, Math.min(120000, attempt * 30000));
      console.warn(`${label} hit rate limits, retrying in ${Math.ceil(delayMs / 1000)}s (attempt ${attempt}/${maxAttempts})`);
      await sleep(delayMs);
    }
  }

  throw new Error(`${label} failed after ${maxAttempts} attempts.`);
}

function resolveIndexDir(indexDir = DEFAULT_VECTOR_INDEX_DIR) {
  if (path.isAbsolute(indexDir)) {
    return indexDir;
  }

  return path.resolve(__dirname, "..", indexDir);
}

function loadJsonl(filePath) {
  const text = fs.readFileSync(filePath, "utf8");
  return text
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line) => JSON.parse(line));
}

function normalizeVector(values) {
  const norm = Math.sqrt(values.reduce((sum, value) => sum + value * value, 0));
  if (!norm) {
    return values.map(() => 0);
  }
  return values.map((value) => value / norm);
}

function dotProduct(left, right) {
  let total = 0;
  const length = Math.min(left.length, right.length);

  for (let index = 0; index < length; index += 1) {
    total += left[index] * right[index];
  }

  return total;
}

function normalizeSearchText(value) {
  return String(value || "")
    .toLowerCase()
    .replace(/[^a-z0-9\s]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

function tokenizeSearchQuery(query) {
  return Array.from(
    new Set(
      normalizeSearchText(query)
        .split(" ")
        .map((token) => token.trim())
        .filter((token) => token.length >= 2)
    )
  );
}

function parseBudgetCap(query) {
  const normalized = String(query || "").toLowerCase();
  const match = normalized.match(/\b(?:under|below|less than|max(?:imum)?|up to)\s*\$?\s*([0-9][0-9,]*)/i);
  if (!match) {
    return null;
  }

  const parsed = Number.parseInt(match[1].replace(/,/g, ""), 10);
  return Number.isFinite(parsed) ? parsed : null;
}

function parseRequestedBeds(query) {
  const normalized = String(query || "").toLowerCase();
  const match = normalized.match(/\b([0-9]+)\s*(?:bed|bedroom|bedrooms)\b/);
  if (!match) {
    return null;
  }

  const parsed = Number.parseInt(match[1], 10);
  return Number.isFinite(parsed) ? parsed : null;
}

function buildLexicalHaystack(row) {
  return normalizeSearchText(
    [
      row.summary,
      row.metadata?.title,
      row.metadata?.property_type,
      row.metadata?.city,
      row.metadata?.full_address,
      row.metadata?.address,
      row.metadata?.source,
      row.metadata?.platform,
      row.metadata?.description,
      row.metadata?.amenities
    ]
      .filter(Boolean)
      .join(" ")
  );
}

function lexicalMatchScore(row, query) {
  const tokens = tokenizeSearchQuery(query);
  if (!tokens.length) {
    return 0;
  }

  const haystack = buildLexicalHaystack(row);
  let score = 0;

  for (const token of tokens) {
    if (!haystack.includes(token)) {
      continue;
    }

    score += token.length >= 5 ? 1.6 : 1;
  }

  const normalizedQuery = normalizeSearchText(query);
  if (normalizedQuery && haystack.includes(normalizedQuery)) {
    score += 3;
  }

  const priceMonthly = Number(getListingField(row, "price_monthly"));
  const budgetCap = parseBudgetCap(query);
  if (budgetCap && Number.isFinite(priceMonthly)) {
    if (priceMonthly <= budgetCap) {
      score += 2;
    } else {
      score -= 1.5;
    }
  }

  const requestedBeds = parseRequestedBeds(query);
  const beds = Number(getListingField(row, "beds"));
  if (requestedBeds && Number.isFinite(beds)) {
    if (beds >= requestedBeds) {
      score += 1.25;
    } else {
      score -= 1.25;
    }
  }

  return score;
}

function getIndexStatus(indexDir = DEFAULT_VECTOR_INDEX_DIR) {
  const resolved = resolveIndexDir(indexDir);
  const metadataPath = path.join(resolved, "index_metadata.json");
  if (!fs.existsSync(metadataPath)) {
    return {
      ok: false,
      reason: "missing_index",
      indexDir: resolved
    };
  }

  const metadata = JSON.parse(fs.readFileSync(metadataPath, "utf8"));
  return {
    ok: true,
    indexDir: resolved,
    metadata
  };
}

function loadVectorIndex(indexDir = DEFAULT_VECTOR_INDEX_DIR) {
  const resolved = resolveIndexDir(indexDir);

  if (cachedIndex && cachedIndexDir === resolved) {
    return cachedIndex;
  }

  const documentsPath = path.join(resolved, "documents.jsonl");
  const embeddingsPath = path.join(resolved, "embeddings.jsonl");
  const metadataPath = path.join(resolved, "index_metadata.json");

  if (!fs.existsSync(documentsPath) || !fs.existsSync(embeddingsPath) || !fs.existsSync(metadataPath)) {
    return null;
  }

  const documents = loadJsonl(documentsPath);
  const embeddings = loadJsonl(embeddingsPath);
  const metadata = JSON.parse(fs.readFileSync(metadataPath, "utf8"));

  const vectorsById = new Map(embeddings.map((item) => [item.id, item.values]));
  const rows = documents
    .map((document) => {
      const values = vectorsById.get(document.id);
      if (!values) {
        return null;
      }

      return {
        ...document,
        vector: values
      };
    })
    .filter(Boolean);

  cachedIndex = {
    metadata,
    rows
  };
  cachedIndexDir = resolved;
  return cachedIndex;
}

function formatRentalContext(matches) {
  return [
    "Retrieved context from the rental vector index:",
    ...matches.map((match, index) => {
      const location = getListingField(match, "full_address") || getListingField(match, "city") || "unknown location";
      const featureBits = [
        getListingField(match, "property_type"),
        getListingField(match, "beds") ? `${getListingField(match, "beds")} bed` : null,
        getListingField(match, "bathrooms") ? `${getListingField(match, "bathrooms")} bath` : null,
        getListingField(match, "sqft") ? `${getListingField(match, "sqft")} sqft` : null
      ].filter(Boolean);
      const scamBits = [];

      if (match.scam?.price_model?.flagged) {
        scamBits.push(
          `price-model flag: ${match.scam.price_model.scam_reason || `sigma ${match.scam.price_model.residual_sigma}`}`
        );
      }
      if (match.scam?.price_model?.review_label) {
        scamBits.push(`price review: ${match.scam.price_model.review_label}`);
      }

      if (match.scam?.image_model?.route_to_api) {
        scamBits.push(`image-review route: error risk ${match.scam.image_model.error_risk}`);
      } else if (match.scam?.image_model?.error_risk) {
        scamBits.push(`image error risk ${match.scam.image_model.error_risk}`);
      }

      const scamLine = scamBits.length ? ` | Scam signals: ${scamBits.join("; ")}` : "";

      return [
        `- Match ${index + 1} (score ${match.score.toFixed(3)}): ${getListingField(match, "price_monthly") || "unknown price"} / month`,
        `  Location: ${location}`,
        `  Features: ${featureBits.join(", ") || "limited structured detail"}`,
        `  URL: ${getListingField(match, "url")}`,
        `  Summary: ${match.summary}${scamLine}`
      ].join("\n");
    })
  ].join("\n");
}

async function embedText(genAI, text, embeddingModel = DEFAULT_EMBEDDING_MODEL) {
  const model = genAI.getGenerativeModel({ model: embeddingModel });
  const response = await withGeminiRetry(
    () => model.embedContent(text),
    `Embedding query with ${embeddingModel}`
  );
  return normalizeVector(response.embedding.values || []);
}

async function searchVectorIndex({
  genAI,
  query,
  indexDir = DEFAULT_VECTOR_INDEX_DIR,
  topK = DEFAULT_TOP_K,
  embeddingModel = DEFAULT_EMBEDDING_MODEL,
  scamScorePenalty = DEFAULT_SCAM_SCORE_PENALTY,
  excludeReviewRecommended = DEFAULT_EXCLUDE_REVIEW_RECOMMENDED,
  excludeConfirmedScams = DEFAULT_EXCLUDE_CONFIRMED_SCAMS
}) {
  const index = loadVectorIndex(indexDir);
  if (!index) {
    return null;
  }

  const eligibleRows = index.rows
    .filter((row) => {
      if (excludeConfirmedScams && row.scam?.status === "confirmed_scam") {
        return false;
      }
      if (excludeReviewRecommended && row.scam?.status === "review_recommended") {
        return false;
      }
      return true;
    });

  try {
    const queryVector = await embedText(genAI, query, embeddingModel);
    const matches = eligibleRows
      .map((row) => ({
        ...row,
        score:
          dotProduct(queryVector, row.vector) -
          (row.scam?.status === "review_recommended" ? scamScorePenalty : 0) -
          (row.scam?.status === "confirmed_scam" ? scamScorePenalty * 2 : 0)
      }))
      .sort((left, right) => right.score - left.score)
      .slice(0, topK);

    return {
      metadata: index.metadata,
      matches
    };
  } catch (error) {
    console.warn(`Vector embedding search failed, falling back to lexical retrieval: ${error.message || error}`);
  }

  const matches = eligibleRows
    .map((row) => ({
      ...row,
      score:
        lexicalMatchScore(row, query) -
        (row.scam?.status === "review_recommended" ? scamScorePenalty : 0) -
        (row.scam?.status === "confirmed_scam" ? scamScorePenalty * 2 : 0)
    }))
    .filter((row) => row.score > 0)
    .sort((left, right) => right.score - left.score)
    .slice(0, topK);

  return {
    metadata: {
      ...index.metadata,
      retrieval_mode: "lexical_fallback"
    },
    matches
  };
}

module.exports = {
  DEFAULT_EMBEDDING_MODEL,
  DEFAULT_TOP_K,
  DEFAULT_VECTOR_INDEX_DIR,
  formatRentalContext,
  getListingField,
  getIndexStatus,
  loadVectorIndex,
  normalizeVector,
  resolveIndexDir,
  searchVectorIndex
};
