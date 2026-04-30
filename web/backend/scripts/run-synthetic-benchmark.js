const fs = require("fs");
const path = require("path");

const dotenv = require("dotenv");

const { createGeminiClient } = require("../lib/geminiClient");
const { buildAnswerPrompt: buildAnswerPromptShared, createRentalAssistantSystemInstruction } = require("../lib/ragPromptContract");
const { appendVerifiedUrlSection, extractUrls, parsePipeSeparatedUrls } = require("../lib/urlUtils");
const { formatRentalContext, searchVectorIndex } = require("../lib/vectorIndex");

dotenv.config({ path: path.resolve(__dirname, "..", ".env") });

const DEFAULT_GENERATION_MODEL = process.env.GEMINI_SYNTH_BENCHMARK_MODEL || "gemini-2.5-flash-lite";
const DEFAULT_ANSWER_MODEL = process.env.GEMINI_SYNTH_ANSWER_MODEL || DEFAULT_GENERATION_MODEL;
const DEFAULT_EMBEDDING_MODEL = process.env.GEMINI_EMBEDDING_MODEL || "gemini-embedding-001";
const DEFAULT_CONCURRENCY = Number(process.env.GEMINI_SYNTH_CONCURRENCY || 5);
const DEFAULT_COUNT = 100;
const DEFAULT_OUTPUT_DIR = path.resolve(__dirname, "..", "data", "synthetic_benchmark");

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
    count: DEFAULT_COUNT,
    generationModel: DEFAULT_GENERATION_MODEL,
    answerModel: DEFAULT_ANSWER_MODEL,
    embeddingModel: DEFAULT_EMBEDDING_MODEL,
    concurrency: DEFAULT_CONCURRENCY,
    outputDir: DEFAULT_OUTPUT_DIR
  };

  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    const next = argv[i + 1];

    if (arg === "--count" && next) {
      result.count = Number(next);
      i += 1;
    } else if (arg === "--generation-model" && next) {
      result.generationModel = next;
      i += 1;
    } else if (arg === "--answer-model" && next) {
      result.answerModel = next;
      i += 1;
    } else if (arg === "--embedding-model" && next) {
      result.embeddingModel = next;
      i += 1;
    } else if (arg === "--concurrency" && next) {
      result.concurrency = Number(next);
      i += 1;
    } else if (arg === "--output-dir" && next) {
      result.outputDir = path.resolve(next);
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

function createModel(genAI, modelName, systemInstruction) {
  return genAI.getGenerativeModel({
    model: modelName,
    systemInstruction: systemInstruction || createRentalAssistantSystemInstruction()
  });
}

async function generateText(model, prompt, label) {
  const response = await withGeminiRetry(
    () => model.generateContent(prompt),
    label
  );
  return response.response.text();
}

function parseJsonResponse(text) {
  const trimmed = String(text || "").trim();
  const fenced = trimmed.match(/^```(?:json)?\s*([\s\S]*?)\s*```$/i);
  const candidate = fenced ? fenced[1].trim() : trimmed;
  return JSON.parse(candidate);
}

async function generateSyntheticBenchmarks(genAI, modelName, count) {
  const model = createModel(
    genAI,
    modelName,
    [
      "You generate realistic rental-search benchmark scenarios for Vancouver-area renters.",
      "Return valid JSON only.",
      "Make the scenarios diverse in city, rent, bedrooms, and desired features.",
      "Keep them realistic for students, workers, families, roommates, and pet owners."
    ].join(" ")
  );

  const chunkSize = 25;
  const rows = [];

  while (rows.length < count) {
    const remaining = count - rows.length;
    const batchCount = Math.min(chunkSize, remaining);
    const prompt = JSON.stringify(
      {
        task: "Generate synthetic rental-search benchmark cases.",
        count: batchCount,
        starting_index: rows.length + 1,
        response_shape: {
          items: [
            {
              benchmark_id: "string like van_rent_0001",
              search_query: "natural language rental search request",
              preferred_area: "city or area",
              max_rent: "number string or empty",
              min_bedrooms: "number string or empty",
              required_features: "comma-separated features",
              example_listing_url: "",
              example_listing_why: "brief rationale for what a good match would look like"
            }
          ]
        }
      },
      null,
      2
    );

    const text = await generateText(
      model,
      prompt,
      `Generating synthetic benchmark cases ${rows.length + 1}-${rows.length + batchCount} with ${modelName}`
    );
    const parsed = parseJsonResponse(text);
    const items = Array.isArray(parsed) ? parsed : parsed.items;
    if (!Array.isArray(items)) {
      throw new Error("Synthetic benchmark generator returned invalid JSON.");
    }

    for (const item of items) {
      if (rows.length >= count) {
        break;
      }
      const index = rows.length + 1;
      rows.push({
        benchmark_id: item.benchmark_id || `synthetic_${String(index).padStart(3, "0")}`,
        timestamp: "",
        search_query: item.search_query || "",
        preferred_area: item.preferred_area || "",
        max_rent: item.max_rent || "",
        min_bedrooms: item.min_bedrooms || "",
        required_features: item.required_features || "",
        example_listing_url: item.example_listing_url || "",
        example_listing_why: item.example_listing_why || ""
      });
    }
  }

  return rows;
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

function buildAnswerPrompt(question, retrievedContext) {
  return buildAnswerPromptShared(question, retrievedContext);
}

function blindResponses(row, index) {
  const swap = index % 2 === 1;
  return {
    ...row,
    response_a_model: swap ? "rag" : "base",
    response_b_model: swap ? "base" : "rag",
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

async function mapWithConcurrency(items, concurrency, worker) {
  const results = new Array(items.length);
  let nextIndex = 0;

  async function runWorker() {
    while (nextIndex < items.length) {
      const currentIndex = nextIndex;
      nextIndex += 1;
      results[currentIndex] = await worker(items[currentIndex], currentIndex);
    }
  }

  const workerCount = Math.max(1, Math.min(concurrency, items.length));
  await Promise.all(Array.from({ length: workerCount }, () => runWorker()));
  return results;
}

async function main() {
  const options = parseArgs(process.argv.slice(2));
  const genAI = createGeminiClient();
  const benchmarkRows = await generateSyntheticBenchmarks(genAI, options.generationModel, options.count);
  const answerModel = createModel(
    genAI,
    options.answerModel,
    [
      "You are a rental recommendation assistant.",
      "When retrieval context is provided, use it directly and stay grounded in that inventory.",
      "When retrieval context is not provided, still answer helpfully, but do not pretend you saw inventory you did not receive.",
      "Recommend concrete listings when possible and explain the fit to the user's constraints."
    ].join(" ")
  );

  const results = await mapWithConcurrency(benchmarkRows, options.concurrency, async (row) => {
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

    const baseResponse = await generateText(
      answerModel,
      buildAnswerPrompt(question, null),
      `Generating base response for ${row.benchmark_id}`
    );
    const ragResponse = await generateText(
      answerModel,
      buildAnswerPrompt(question, retrievedContext),
      `Generating RAG response for ${row.benchmark_id}`
    );

    const responseMetadata = enrichResponseMetadata(
      {
        retrieved_match_urls: (ragResults?.matches || []).map((match) => match.metadata?.url).filter(Boolean).join(" | ")
      },
      baseResponse,
      ragResponse
    );

    return {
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
    };
  });

  fs.mkdirSync(options.outputDir, { recursive: true });
  const rawJsonPath = path.join(options.outputDir, "synthetic_benchmark_raw.json");
  fs.writeFileSync(
    rawJsonPath,
    JSON.stringify(
      {
        created_at: new Date().toISOString(),
        generation_model: options.generationModel,
        answer_model: options.answerModel,
        embedding_model: options.embeddingModel,
        benchmark_count: results.length,
        results
      },
      null,
      2
    ) + "\n",
    "utf8"
  );

  const rawCsvPath = path.join(options.outputDir, "synthetic_benchmark_raw.csv");
  writeCsv(rawCsvPath, results, [
    "benchmark_id",
    "search_query",
    "preferred_area",
    "max_rent",
    "min_bedrooms",
    "required_features",
    "example_listing_why",
    "retrieval_used",
    "retrieved_match_count",
    "retrieved_match_urls",
    "base_urls",
    "rag_urls",
    "base_response",
    "rag_response"
  ]);

  console.log(`Wrote synthetic raw benchmark JSON to ${rawJsonPath}`);
  console.log(`Wrote synthetic raw benchmark CSV to ${rawCsvPath}`);
}

main().catch((error) => {
  console.error("Failed to run synthetic benchmark:", error);
  process.exitCode = 1;
});
