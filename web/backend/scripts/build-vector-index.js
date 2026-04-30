// Rebuild the local retrieval index from curated ETL output and scam metadata.
// Run from web/backend with: npm run build:index

const fs = require("fs");
const os = require("os");
const path = require("path");
const { execFileSync } = require("child_process");

const dotenv = require("dotenv");
const { parse } = require("csv-parse/sync");
const { GoogleGenerativeAI } = require("@google/generative-ai");

const { normalizeVector, resolveIndexDir } = require("../lib/vectorIndex");

dotenv.config({ path: path.resolve(__dirname, "..", ".env") });

const BUCKET_UNIFIED_URI =
  process.env.VECTOR_SOURCE_URI ||
  "gs://big-data-lab-2-project-data-store/etl/published/unified_rental/unified_rental.csv";
const TOMBSTONE_URI =
  process.env.VECTOR_TOMBSTONE_URI ||
  "gs://big-data-lab-2-project-data-store/etl/published/unified_rental/tombstones.csv";
const PRICE_SCAM_URI =
  process.env.VECTOR_PRICE_SCAM_URI ||
  "gs://big-data-lab-2-project-data-store/fraud/price_model/latest/outputs/scam_review_queue.csv";
const PRICE_REVIEW_URI =
  process.env.VECTOR_PRICE_REVIEW_URI ||
  "gs://big-data-lab-2-project-data-store/fraud/price_model/latest/review/price_scam_review_manual_reviewed_clean.csv";
const IMAGE_AUDIT_URI =
  process.env.VECTOR_IMAGE_AUDIT_URI ||
  "gs://big-data-lab-2-project-data-store/fraud/image_audit/latest/outputs/audit_results.csv";

const DEFAULT_INDEX_DIR = resolveIndexDir(process.env.VECTOR_INDEX_DIR || "./data/vector_index/latest");
const DEFAULT_EMBEDDING_MODEL = process.env.GEMINI_EMBEDDING_MODEL || "gemini-embedding-001";
const DEFAULT_LIMIT = Number(process.env.VECTOR_BUILD_LIMIT || 0);
const DEFAULT_BATCH_SIZE = Number(process.env.VECTOR_BUILD_BATCH_SIZE || 100);
const DEFAULT_SCAM_POLICY = process.env.VECTOR_SCAM_POLICY || "annotate";
const DEFAULT_EXCLUDE_CONFIRMED_SCAMS = String(process.env.VECTOR_EXCLUDE_CONFIRMED_SCAMS || "false").toLowerCase() === "true";
const PRICE_SIGMA_SCALE = 5.0;
const IMAGE_RISK_SCALE = 0.08;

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

function buildEmbedRequest(text) {
  return {
    content: {
      role: "user",
      parts: [{ text }]
    }
  };
}

function parseArgs(argv) {
  const result = {
    unifiedUri: BUCKET_UNIFIED_URI,
    tombstoneUri: TOMBSTONE_URI,
    priceScamUri: PRICE_SCAM_URI,
    priceReviewUri: PRICE_REVIEW_URI,
    imageAuditUri: IMAGE_AUDIT_URI,
    indexDir: DEFAULT_INDEX_DIR,
    embeddingModel: DEFAULT_EMBEDDING_MODEL,
    limit: DEFAULT_LIMIT,
    batchSize: DEFAULT_BATCH_SIZE,
    scamPolicy: DEFAULT_SCAM_POLICY,
    excludeConfirmedScams: DEFAULT_EXCLUDE_CONFIRMED_SCAMS
  };

  for (let index = 0; index < argv.length; index += 1) {
    const arg = argv[index];
    const next = argv[index + 1];

    if (arg === "--unified-uri" && next) {
      result.unifiedUri = next;
      index += 1;
    } else if (arg === "--tombstone-uri" && next) {
      result.tombstoneUri = next;
      index += 1;
    } else if (arg === "--price-scam-uri" && next) {
      result.priceScamUri = next;
      index += 1;
    } else if (arg === "--price-review-uri" && next) {
      result.priceReviewUri = next;
      index += 1;
    } else if (arg === "--image-audit-uri" && next) {
      result.imageAuditUri = next;
      index += 1;
    } else if (arg === "--index-dir" && next) {
      result.indexDir = resolveIndexDir(next);
      index += 1;
    } else if (arg === "--embedding-model" && next) {
      result.embeddingModel = next;
      index += 1;
    } else if (arg === "--limit" && next) {
      result.limit = Number(next);
      index += 1;
    } else if (arg === "--batch-size" && next) {
      result.batchSize = Number(next);
      index += 1;
    } else if (arg === "--scam-policy" && next) {
      result.scamPolicy = next;
      index += 1;
    } else if (arg === "--exclude-confirmed-scams") {
      result.excludeConfirmedScams = true;
    }
  }

  return result;
}

function isTruthy(value) {
  return String(value).trim().toLowerCase() === "true";
}

function asNumber(value) {
  if (value === null || value === undefined || value === "") {
    return null;
  }
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function summarizeText(value, limit = 140) {
  const text = String(value || "").replace(/\s+/g, " ").trim();
  if (text.length <= limit) {
    return text;
  }
  return `${text.slice(0, limit - 3)}...`;
}

function readTextFromUri(uri) {
  if (!uri) {
    return "";
  }

  if (uri.startsWith("gs://")) {
    return execFileSync("gcloud", ["storage", "cat", uri], {
      encoding: "utf8",
      maxBuffer: 1024 * 1024 * 200
    });
  }

  return fs.readFileSync(uri, "utf8");
}

function loadCsvRecords(uri) {
  if (!uri) {
    return [];
  }
  const text = readTextFromUri(uri);
  if (!text.trim()) {
    return [];
  }
  return parse(text, {
    columns: true,
    skip_empty_lines: true,
    relax_quotes: true,
    relax_column_count: true
  });
}

function loadJsonl(filePath) {
  const text = fs.readFileSync(filePath, "utf8");
  return text
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line) => JSON.parse(line));
}

function chooseSignal(row, bySourceUid, byLineageId) {
  return bySourceUid.get(row.source_uid) || byLineageId.get(row.lineage_id) || null;
}

function normalizeReviewLabel(value) {
  const normalized = String(value || "").trim().toLowerCase();
  if (normalized === "scam") {
    return "scam";
  }
  if (normalized === "not scam" || normalized === "not_scam") {
    return "not_scam";
  }
  if (normalized === "unsure") {
    return "unsure";
  }
  return null;
}

function buildScamBlock(row, priceSignal, priceReview, imageSignal) {
  const priceFlagged = Boolean(priceSignal);
  const imageRoute = imageSignal ? isTruthy(imageSignal.route_to_api) : false;
  const priceScore = priceSignal
    ? Math.min(1, Math.abs(asNumber(priceSignal.residual_sigma) || 0) / PRICE_SIGMA_SCALE)
    : 0;
  const imageScore = imageSignal
    ? Math.min(1, (asNumber(imageSignal.error_risk) || 0) / IMAGE_RISK_SCALE)
    : 0;
  const combinedScore = Math.max(priceScore, imageScore);
  const reviewLabel = normalizeReviewLabel(priceReview?.review_label);
  let status = "clear";

  if (reviewLabel === "scam") {
    status = "confirmed_scam";
  } else if (reviewLabel === "not_scam") {
    status = "cleared";
  } else if (priceFlagged || imageRoute || reviewLabel === "unsure") {
    status = "review_recommended";
  }

  return {
    status,
    combined_score: combinedScore,
    price_model: priceSignal
      ? {
          flagged: true,
          residual_sigma: asNumber(priceSignal.residual_sigma),
          underpricing_pct: asNumber(priceSignal.underpricing_pct),
          expected_price_monthly: asNumber(priceSignal.expected_price_monthly),
          scam_reason: priceSignal.scam_reason || priceSignal.scam_method || "price_model",
          review_label: reviewLabel,
          review_notes: priceReview?.review_notes || null
        }
      : {
          flagged: false,
          review_label: reviewLabel,
          review_notes: priceReview?.review_notes || null
        },
    image_model: imageSignal
      ? {
          flagged: imageRoute,
          route_to_api: imageRoute,
          error_risk: asNumber(imageSignal.error_risk),
          local_positive_prob: asNumber(imageSignal.local_positive_prob)
        }
      : {
          flagged: false
        }
  };
}

function buildDocument(row, priceSignal, priceReview, imageSignal) {
  const metadata = {
    source_uid: row.source_uid,
    lineage_id: row.lineage_id,
    source: row.source,
    platform: row.platform,
    url: row.url,
    price_monthly: asNumber(row.price_monthly),
    property_type: row.property_type || null,
    beds: asNumber(row.beds),
    bathrooms: asNumber(row.bathrooms),
    sqft: asNumber(row.sqft),
    city: row.city || null,
    full_address: row.full_address || row.address || null,
    primary_image: row.primary_image || null,
    pets_policy: row.pets_policy || null,
    is_furnished: isTruthy(row.is_furnished),
    has_parking: isTruthy(row.has_parking),
    utilities_inc: isTruthy(row.utilities_inc)
  };

  const scam = buildScamBlock(row, priceSignal, priceReview, imageSignal);
  const summary = summarizeText(row.description || row.raw_metadata || "No description available.");

  const content = [
    metadata.city || "Greater Vancouver",
    metadata.full_address || null,
    metadata.price_monthly ? `${metadata.price_monthly} monthly` : null,
    metadata.property_type || null,
    metadata.beds ? `${metadata.beds} bed` : null,
    metadata.bathrooms ? `${metadata.bathrooms} bath` : null,
    metadata.sqft ? `${metadata.sqft} sqft` : null,
    metadata.is_furnished ? "furnished" : null,
    metadata.has_parking ? "parking" : null,
    metadata.utilities_inc ? "utilities included" : null,
    metadata.pets_policy ? `pets ${metadata.pets_policy}` : null,
    summary
  ].filter(Boolean).join(" | ");

  return {
    id: row.lineage_id || row.source_uid,
    summary,
    content,
    metadata,
    scam
  };
}

async function embedDocuments(genAI, modelName, documents, batchSize, options = {}) {
  const model = genAI.getGenerativeModel({ model: modelName });
  const outputsById = new Map();
  const outputPath = options.embeddingsPath;
  const existingEmbeddings = options.existingEmbeddings || [];

  for (const embedding of existingEmbeddings) {
    outputsById.set(embedding.id, embedding);
  }

  async function embedBatch(batch, depth = 0) {
    try {
      const response = await withGeminiRetry(
        () =>
          model.batchEmbedContents({
            requests: batch.map((document) => buildEmbedRequest(document.content))
          }),
        `Embedding batch of ${batch.length} documents with ${modelName}`
      );

      return batch.map((document, index) => ({
        id: document.id,
        values: normalizeVector(response.embeddings?.[index]?.values || [])
      }));
    } catch (error) {
      const isPayloadIssue = error?.status === 400 || error?.status === 413;
      if (isPayloadIssue && batch.length > 1) {
        const midpoint = Math.ceil(batch.length / 2);
        const left = await embedBatch(batch.slice(0, midpoint), depth + 1);
        const right = await embedBatch(batch.slice(midpoint), depth + 1);
        return [...left, ...right];
      }
      throw error;
    }
  }

  const pendingDocuments = documents.filter((document) => !outputsById.has(document.id));

  for (let start = 0; start < pendingDocuments.length; start += batchSize) {
    const batch = pendingDocuments.slice(start, start + batchSize);
    console.log(`Embedding batch ${Math.floor(start / batchSize) + 1}/${Math.ceil(pendingDocuments.length / batchSize)} (${batch.length} docs)`);
    const embeddedBatch = await embedBatch(batch);

    if (outputPath) {
      appendJsonl(outputPath, embeddedBatch);
    }

    for (const row of embeddedBatch) {
      outputsById.set(row.id, row);
    }
  }

  return documents.map((document) => outputsById.get(document.id)).filter(Boolean);
}

function writeJsonl(filePath, rows) {
  fs.writeFileSync(filePath, rows.map((row) => JSON.stringify(row)).join("\n") + "\n", "utf8");
}

function appendJsonl(filePath, rows) {
  if (!rows.length) {
    return;
  }
  fs.appendFileSync(filePath, rows.map((row) => JSON.stringify(row)).join("\n") + "\n", "utf8");
}

function loadExistingEmbeddings(filePath) {
  if (!fs.existsSync(filePath)) {
    return [];
  }
  return loadJsonl(filePath);
}

async function main() {
  const options = parseArgs(process.argv.slice(2));
  const geminiApiKey = process.env.GEMINI_API_KEY;

  if (!geminiApiKey) {
    throw new Error("Missing GEMINI_API_KEY for vector index build.");
  }

  const unifiedRows = loadCsvRecords(options.unifiedUri);
  const tombstoneRows = loadCsvRecords(options.tombstoneUri);
  const priceRows = loadCsvRecords(options.priceScamUri);
  const priceReviewRows = loadCsvRecords(options.priceReviewUri);
  const imageRows = loadCsvRecords(options.imageAuditUri);

  const tombstonedLineages = new Set(
    tombstoneRows.map((row) => String(row.lineage_id || "").trim()).filter(Boolean)
  );
  const priceBySourceUid = new Map(priceRows.map((row) => [row.source_uid, row]));
  const priceByLineageId = new Map(priceRows.map((row) => [row.lineage_id, row]));
  const priceReviewBySourceUid = new Map(priceReviewRows.map((row) => [row.source_uid, row]));
  const priceReviewByLineageId = new Map(priceReviewRows.map((row) => [row.lineage_id, row]));
  const imageBySourceUid = new Map(imageRows.map((row) => [row.source_uid, row]));
  const imageByLineageId = new Map(imageRows.map((row) => [row.lineage_id, row]));

  const activeRows = unifiedRows.filter((row) => !tombstonedLineages.has(String(row.lineage_id || "").trim()));
  const candidateRows = options.limit > 0 ? activeRows.slice(0, options.limit) : activeRows;
  const documents = [];
  let skippedConfirmedScams = 0;

  for (const row of candidateRows) {
    const priceSignal = chooseSignal(row, priceBySourceUid, priceByLineageId);
    const priceReview = chooseSignal(row, priceReviewBySourceUid, priceReviewByLineageId);
    const imageSignal = chooseSignal(row, imageBySourceUid, imageByLineageId);
    const document = buildDocument(row, priceSignal, priceReview, imageSignal);

    if (options.excludeConfirmedScams && document.scam.status === "confirmed_scam") {
      skippedConfirmedScams += 1;
      continue;
    }

    documents.push(document);
  }

  const genAI = new GoogleGenerativeAI(geminiApiKey);
  fs.mkdirSync(options.indexDir, { recursive: true });
  const documentsPath = path.join(options.indexDir, "documents.jsonl");
  const embeddingsPath = path.join(options.indexDir, "embeddings.jsonl");
  writeJsonl(documentsPath, documents);
  const existingEmbeddings = loadExistingEmbeddings(embeddingsPath);
  const embeddings = await embedDocuments(genAI, options.embeddingModel, documents, options.batchSize, {
    embeddingsPath,
    existingEmbeddings
  });
  writeJsonl(embeddingsPath, embeddings);

  const metadata = {
    created_at: new Date().toISOString(),
    document_count: documents.length,
    embedding_model: options.embeddingModel,
    source_uri: options.unifiedUri,
    tombstone_uri: options.tombstoneUri,
    tombstones_applied: tombstonedLineages.size,
    price_scam_uri: options.priceScamUri,
    price_review_uri: options.priceReviewUri,
    image_audit_uri: options.imageAuditUri,
    scam_strategy: options.scamPolicy,
    exclude_confirmed_scams: options.excludeConfirmedScams,
    skipped_confirmed_scams: skippedConfirmedScams,
    notes:
      options.excludeConfirmedScams
        ? "Confirmed price-reviewed scam rows were excluded; remaining scam signals are attached as metadata."
        : "Rows remain searchable until manual scam review is complete; scam signals are attached as metadata."
  };
  fs.writeFileSync(path.join(options.indexDir, "index_metadata.json"), JSON.stringify(metadata, null, 2) + "\n", "utf8");

  console.log(`Wrote vector index with ${documents.length} documents to ${options.indexDir}`);
}

main().catch((error) => {
  console.error("Failed to build vector index:", error);
  process.exitCode = 1;
});
