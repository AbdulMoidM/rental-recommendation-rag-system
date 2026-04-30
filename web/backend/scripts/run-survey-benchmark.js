// Run the survey-based RAG benchmark and write blinded/base-vs-RAG artifacts.
// Run from web/backend with: npm run eval:survey

const fs = require("fs");
const path = require("path");

const dotenv = require("dotenv");
const { parse } = require("csv-parse/sync");

const { createGeminiClient } = require("../lib/geminiClient");
const { appendVerifiedUrlSection, extractUrls, parsePipeSeparatedUrls } = require("../lib/urlUtils");
const { buildAnswerPrompt, createRentalAssistantSystemInstruction } = require("../lib/ragPromptContract");
const { formatRentalContext, searchVectorIndex } = require("../lib/vectorIndex");

dotenv.config({ path: path.resolve(__dirname, "..", ".env") });

const DEFAULT_MODEL = process.env.GEMINI_MODEL || "gemini-2.5-flash";
const DEFAULT_EMBEDDING_MODEL = process.env.GEMINI_EMBEDDING_MODEL || "gemini-embedding-001";
const DEFAULT_SURVEY_FILE = path.resolve(
  __dirname,
  "..",
  "..",
  "..",
  "_Rental Search Benchmark Survey   (Responses) - Form Responses 1.csv"
);
const DEFAULT_OUTPUT_DIR = path.resolve(__dirname, "..", "data", "survey_benchmark");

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

function parseArgs(argv) {
  const result = {
    surveyFile: DEFAULT_SURVEY_FILE,
    outputDir: DEFAULT_OUTPUT_DIR,
    model: DEFAULT_MODEL,
    embeddingModel: DEFAULT_EMBEDDING_MODEL
  };

  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    const next = argv[i + 1];

    if (arg === "--survey-file" && next) {
      result.surveyFile = path.resolve(next);
      i += 1;
    } else if (arg === "--output-dir" && next) {
      result.outputDir = path.resolve(next);
      i += 1;
    } else if (arg === "--model" && next) {
      result.model = next;
      i += 1;
    } else if (arg === "--embedding-model" && next) {
      result.embeddingModel = next;
      i += 1;
    }
  }

  return result;
}

function csvEscape(value) {
  const text = String(value ?? "");
  if (/[",\n]/.test(text)) {
    return `"${text.replace(/"/g, "\"\"")}"`;
  }
  return text;
}

function writeCsv(filePath, rows, headers) {
  const lines = [headers.map(csvEscape).join(",")];
  for (const row of rows) {
    lines.push(headers.map((header) => csvEscape(row[header])).join(","));
  }
  fs.writeFileSync(filePath, `${lines.join("\n")}\n`, "utf8");
}

function normalizeFeatures(value) {
  return String(value || "")
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
}

function normalizeMoney(value) {
  const digits = String(value || "").replace(/[^0-9.]/g, "");
  if (!digits) {
    return "";
  }
  const parsed = Number(digits);
  if (!Number.isFinite(parsed)) {
    return "";
  }
  return String(parsed);
}

function loadSurveyRows(filePath) {
  const text = fs.readFileSync(filePath, "utf8");
  const rows = parse(text, {
    columns: true,
    skip_empty_lines: true,
    relax_quotes: true,
    relax_column_count: true
  });

  return rows.map((row, index) => {
    const features = normalizeFeatures(row["Which features are important to you? (Select all that apply)"]);
    return {
      benchmark_id: `survey_${String(index + 1).padStart(3, "0")}`,
      timestamp: row.Timestamp || "",
      search_query:
        row["What would you search for when looking for a rental?\nFor e.g.,  2 bedroom apartment near SFU under $2500 "] || "",
      preferred_area: row["Preferred city or area"] || "",
      max_rent: normalizeMoney(row["Maximum monthly rent ($)"]),
      min_bedrooms: row["Minimum bedrooms required"] || "",
      required_features: features.join(", "),
      example_listing_url:
        row["Paste an example rental listing that you would consider a good match.\n For e.g., https://www.rew.ca/rentals/7085753/902-918-cooperage-way-vancouver-bc"] || "",
      example_listing_why:
        row["Why would this listing satisfy your search?"] || ""
    };
  });
}

function buildBenchmarkPrompt(row) {
  const lines = [
    "Help me find a rental that matches these preferences.",
    `Free-text search: ${row.search_query || "Not provided"}.`,
    row.preferred_area ? `Preferred city or area: ${row.preferred_area}.` : null,
    row.max_rent ? `Maximum monthly rent: $${row.max_rent}.` : null,
    row.min_bedrooms ? `Minimum bedrooms required: ${row.min_bedrooms}.` : null,
    row.required_features ? `Important features: ${row.required_features}.` : null,
    "",
    "Please recommend strong matches from the available rental inventory, explain why they fit, and mention tradeoffs if needed."
  ];

  return lines.filter(Boolean).join("\n");
}

function createModel(genAI, modelName) {
  return genAI.getGenerativeModel({
    model: modelName,
    systemInstruction: createRentalAssistantSystemInstruction()
  });
}

function buildPrompt(question, retrievedContext) {
  return buildAnswerPrompt(question, retrievedContext);
}

async function generateText(model, prompt) {
  const response = await withGeminiRetry(
    () => model.generateContent(prompt),
    "Generating survey benchmark response"
  );
  return response.response.text();
}

function blindResponses(row, index) {
  const swap = index % 2 === 1;
  return {
    ...row,
    response_a_model: swap ? "rag" : "base",
    response_b_model: swap ? "base" : "rag",
    response_a_urls: swap ? row.rag_urls : row.base_urls,
    response_b_urls: swap ? row.base_urls : row.rag_urls,
    response_a_text: swap ? row.rag_response : row.base_response,
    response_b_text: swap ? row.base_response : row.rag_response
  };
}

function enrichResponseMetadata(row, baseResponse, ragResponse) {
  const retrievedUrls = parsePipeSeparatedUrls(row.retrieved_match_urls).slice(0, 3);
  const finalizedBase = appendVerifiedUrlSection(
    baseResponse,
    [],
    "None available without retrieved inventory."
  );
  const finalizedRag = appendVerifiedUrlSection(
    ragResponse,
    retrievedUrls,
    "No grounded retrieved listing URLs available."
  );

  return {
    base_response: finalizedBase,
    rag_response: finalizedRag,
    base_urls: extractUrls(finalizedBase).join(" | "),
    rag_urls: extractUrls(finalizedRag).join(" | "),
    retrieved_url_list: retrievedUrls
  };
}

async function main() {
  const options = parseArgs(process.argv.slice(2));
  const surveyRows = loadSurveyRows(options.surveyFile);
  const genAI = createGeminiClient();
  const model = createModel(genAI, options.model);
  const results = [];

  for (const row of surveyRows) {
    const question = buildBenchmarkPrompt(row);
    console.log(`Benchmarking ${row.benchmark_id}`);

    const ragResults = await searchVectorIndex({
      genAI,
      query: question,
      embeddingModel: options.embeddingModel,
      indexDir: "./data/vector_index/latest"
    });
    const retrievedContext =
      ragResults && ragResults.matches.length ? formatRentalContext(ragResults.matches) : null;

    const baseResponse = await generateText(model, buildPrompt(question, null));
    const ragResponse = await generateText(model, buildPrompt(question, retrievedContext));

    const responseMetadata = enrichResponseMetadata(
      {
        retrieved_match_urls: (ragResults?.matches || []).map((match) => match.metadata?.url).filter(Boolean).join(" | ")
      },
      baseResponse,
      ragResponse
    );

    results.push({
      ...row,
      prompt_text: question,
      retrieval_used: Boolean(retrievedContext),
      retrieved_match_count: ragResults?.matches?.length || 0,
      retrieved_context: retrievedContext || "",
      base_response: responseMetadata.base_response,
      rag_response: responseMetadata.rag_response,
      base_urls: responseMetadata.base_urls,
      rag_urls: responseMetadata.rag_urls,
      retrieved_match_urls: responseMetadata.retrieved_url_list.join(" | ")
    });
  }

  fs.mkdirSync(options.outputDir, { recursive: true });

  const rawJsonPath = path.join(options.outputDir, "survey_benchmark_raw.json");
  fs.writeFileSync(
    rawJsonPath,
    JSON.stringify(
      {
        created_at: new Date().toISOString(),
        model: options.model,
        embedding_model: options.embeddingModel,
        benchmark_count: results.length,
        results
      },
      null,
      2
    ) + "\n",
    "utf8"
  );

  const rawCsvPath = path.join(options.outputDir, "survey_benchmark_raw.csv");
  writeCsv(rawCsvPath, results, [
    "benchmark_id",
    "timestamp",
    "search_query",
    "preferred_area",
    "max_rent",
    "min_bedrooms",
    "required_features",
    "example_listing_url",
    "example_listing_why",
    "retrieval_used",
    "retrieved_match_count",
    "retrieved_match_urls",
    "base_urls",
    "rag_urls",
    "base_response",
    "rag_response"
  ]);

  const blindedRows = results.map((row, index) => blindResponses(row, index));
  const blindedCsvPath = path.join(options.outputDir, "survey_benchmark_human_rating.csv");
  writeCsv(blindedCsvPath, blindedRows, [
    "benchmark_id",
    "search_query",
    "preferred_area",
    "max_rent",
    "min_bedrooms",
    "required_features",
    "example_listing_url",
    "example_listing_why",
    "response_a_urls",
    "response_b_urls",
    "response_a_text",
    "response_b_text",
    "response_a_rating",
    "response_b_rating",
    "winner",
    "notes"
  ]);

  const keyCsvPath = path.join(options.outputDir, "survey_benchmark_blind_key.csv");
  writeCsv(keyCsvPath, blindedRows, [
    "benchmark_id",
    "response_a_model",
    "response_b_model"
  ]);

  console.log(`Wrote raw benchmark JSON to ${rawJsonPath}`);
  console.log(`Wrote raw benchmark CSV to ${rawCsvPath}`);
  console.log(`Wrote human rating CSV to ${blindedCsvPath}`);
  console.log(`Wrote blind key CSV to ${keyCsvPath}`);
}

main().catch((error) => {
  console.error("Failed to run survey benchmark:", error);
  process.exitCode = 1;
});
