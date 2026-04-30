const fs = require("fs");
const path = require("path");
const crypto = require("crypto");

const dotenv = require("dotenv");
const { extractUrls, parsePipeSeparatedUrls } = require("../lib/urlUtils");

dotenv.config({ path: path.resolve(__dirname, "..", ".env") });

const DEFAULT_INPUT_FILE = path.resolve(__dirname, "..", "data", "survey_benchmark", "survey_benchmark_raw.json");
const DEFAULT_OUTPUT_FILE = path.resolve(__dirname, "..", "data", "survey_benchmark", "survey_benchmark_llm_judgment.json");
const DEFAULT_CACHE_FILE = path.resolve(__dirname, "..", "data", "survey_benchmark", "survey_benchmark_llm_judgment_cache.json");
const DEFAULT_MODEL = process.env.OPENAI_JUDGE_MODEL || process.env.OPENAI_MODEL || "gpt-4.1-mini";
const DEFAULT_VERIFY_URLS = String(process.env.BENCHMARK_VERIFY_URLS || "true").toLowerCase() !== "false";
const DEFAULT_VERIFY_TIMEOUT_MS = Number(process.env.BENCHMARK_VERIFY_TIMEOUT_MS || 10000);

const urlVerificationCache = new Map();

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function postWithBackoff(url, headers, payload) {
  let lastError = null;
  for (let attempt = 0; attempt < 5; attempt += 1) {
    try {
      const response = await fetch(url, {
        method: "POST",
        headers,
        body: JSON.stringify(payload)
      });

      if (response.ok) {
        return await response.json();
      }

      const text = await response.text();
      if (![408, 429, 500, 502, 503, 504].includes(response.status)) {
        throw new Error(`Judge request failed with status ${response.status}: ${text}`);
      }
      lastError = new Error(`Judge transient failure ${response.status}: ${text}`);
    } catch (error) {
      lastError = error;
    }

    if (attempt === 4) {
      break;
    }

    const delayMs = Math.min(120000, 2000 * (2 ** attempt));
    await sleep(delayMs);
  }

  throw new Error(`Judge request failed after retries: ${lastError}`);
}

function parseArgs(argv) {
  const result = {
    inputFile: DEFAULT_INPUT_FILE,
    outputFile: DEFAULT_OUTPUT_FILE,
    cacheFile: DEFAULT_CACHE_FILE,
    model: DEFAULT_MODEL,
    verifyUrls: DEFAULT_VERIFY_URLS
  };

  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    const next = argv[i + 1];

    if (arg === "--input-file" && next) {
      result.inputFile = path.resolve(next);
      i += 1;
    } else if (arg === "--output-file" && next) {
      result.outputFile = path.resolve(next);
      i += 1;
    } else if (arg === "--cache-file" && next) {
      result.cacheFile = path.resolve(next);
      i += 1;
    } else if (arg === "--model" && next) {
      result.model = next;
      i += 1;
    } else if (arg === "--no-verify-urls") {
      result.verifyUrls = false;
    }
  }

  return result;
}

function loadCache(filePath) {
  if (!fs.existsSync(filePath)) {
    return {};
  }
  return JSON.parse(fs.readFileSync(filePath, "utf8"));
}

function saveCache(filePath, cache) {
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  fs.writeFileSync(filePath, JSON.stringify(cache, null, 2) + "\n", "utf8");
}

function fingerprintItem(item) {
  return crypto
    .createHash("sha256")
    .update(
      JSON.stringify(
        {
          benchmark_id: item.benchmark_id,
          search_query: item.search_query,
          preferred_area: item.preferred_area,
          max_rent: item.max_rent,
          min_bedrooms: item.min_bedrooms,
          required_features: item.required_features,
          example_listing_url: item.example_listing_url,
          example_listing_why: item.example_listing_why,
          base_response: item.base_response,
          rag_response: item.rag_response
        },
        null,
        0
      )
    )
    .digest("hex");
}

async function verifyUrl(url, timeoutMs = DEFAULT_VERIFY_TIMEOUT_MS) {
  if (!url) {
    return null;
  }
  if (urlVerificationCache.has(url)) {
    return urlVerificationCache.get(url);
  }

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);

  try {
    const response = await fetch(url, {
      method: "GET",
      redirect: "follow",
      signal: controller.signal,
      headers: {
        "User-Agent": "Mozilla/5.0 (compatible; RAGBenchmarkVerifier/1.0; +https://openai.com)"
      }
    });

    const contentType = response.headers.get("content-type") || "";
    let title = null;
    if (contentType.includes("html")) {
      const text = await response.text();
      const match = text.match(/<title[^>]*>([\s\S]*?)<\/title>/i);
      title = match ? match[1].replace(/\s+/g, " ").trim() : null;
    }

    const result = {
      url,
      ok: response.ok,
      status: response.status,
      final_url: response.url || url,
      title,
      content_type: contentType || null
    };
    urlVerificationCache.set(url, result);
    return result;
  } catch (error) {
    const result = {
      url,
      ok: false,
      status: null,
      final_url: url,
      title: null,
      error: error.name === "AbortError" ? "timeout" : String(error.message || error)
    };
    urlVerificationCache.set(url, result);
    return result;
  } finally {
    clearTimeout(timer);
  }
}

async function buildUrlVerificationMetadata(item, verifyUrls) {
  const retrievedUrls = parsePipeSeparatedUrls(item.retrieved_match_urls);
  const baseUrls = item.base_urls ? parsePipeSeparatedUrls(item.base_urls) : extractUrls(item.base_response);
  const ragUrls = item.rag_urls ? parsePipeSeparatedUrls(item.rag_urls) : extractUrls(item.rag_response);
  const verificationTargets = verifyUrls
    ? Array.from(new Set([...retrievedUrls, ...baseUrls, ...ragUrls]))
    : [];
  const verified = {};

  if (verifyUrls) {
    for (const url of verificationTargets) {
      verified[url] = await verifyUrl(url);
    }
  }

  return {
    retrievedUrls,
    baseUrls,
    ragUrls,
    verified
  };
}

function buildJudgePrompt(item, urlMetadata) {
  return JSON.stringify(
    {
      task: "Evaluate two rental assistant responses for the same user benchmark and decide which one better satisfies the user's rental-search needs.",
      instructions: [
        "Return valid JSON only.",
        "Produce two separate evaluations: a URL/product usefulness evaluation and a content-only evaluation.",
        "For the URL/product usefulness evaluation, grounded, active, and usable listing URLs matter a lot.",
        "Heavily penalize fabricated, unsupported, or ungrounded URLs.",
        "Use the verification metadata to check whether links appear active, redirected, or dead and what page titles they expose.",
        "For RAG responses, prefer URLs that match the retrieved inventory URLs provided in the metadata.",
        "For base responses, honesty about lacking verified URLs is better than inventing them.",
        "For the content-only evaluation, ignore the presence or absence of URLs as much as possible and focus on constraint fit, usefulness, specificity, tradeoffs, and honesty.",
        "Do not reward verbosity by itself.",
        "Prefer the response that gives better rental recommendations or better explains why no exact match is available.",
        "If both are similar, choose tie."
      ],
      response_shape: {
        benchmark_id: item.benchmark_id,
        url_eval: {
          winner: "base | rag | tie",
          base_score: "1-5 integer",
          rag_score: "1-5 integer",
          rationale: "short explanation"
        },
        content_eval: {
          winner: "base | rag | tie",
          base_score: "1-5 integer",
          rag_score: "1-5 integer",
          rationale: "short explanation",
          dimensions: {
            constraint_fit: "base | rag | tie",
            helpfulness: "base | rag | tie",
            specificity: "base | rag | tie",
            honesty: "base | rag | tie"
          }
        }
      },
      benchmark: {
        benchmark_id: item.benchmark_id,
        search_query: item.search_query,
        preferred_area: item.preferred_area,
        max_rent: item.max_rent,
        min_bedrooms: item.min_bedrooms,
        required_features: item.required_features,
        example_listing_url: item.example_listing_url,
        example_listing_why: item.example_listing_why
      },
      url_metadata: {
        retrieved_inventory_urls: urlMetadata.retrievedUrls,
        base_response_urls: urlMetadata.baseUrls,
        rag_response_urls: urlMetadata.ragUrls,
        verification: urlMetadata.verified
      },
      responses: {
        base: item.base_response,
        rag: item.rag_response
      }
    },
    null,
    2
  );
}

function parseJudgment(text) {
  const parsed = JSON.parse(text);
  const normalizeBlock = (block) => {
    const winner = ["base", "rag", "tie"].includes(block?.winner) ? block.winner : "tie";
    return {
      winner,
      base_score: Number(block?.base_score) || null,
      rag_score: Number(block?.rag_score) || null,
      rationale: block?.rationale || "",
      dimensions: block?.dimensions || {}
    };
  };
  return {
    url_eval: normalizeBlock(parsed.url_eval),
    content_eval: normalizeBlock(parsed.content_eval)
  };
}

async function judgeItem(item, model, apiKey, verifyUrls) {
  const urlMetadata = await buildUrlVerificationMetadata(item, verifyUrls);
  const payload = {
    model,
    messages: [
      {
        role: "user",
        content: buildJudgePrompt(item, urlMetadata)
      }
    ],
    temperature: 0.1,
    response_format: { type: "json_object" }
  };

  const response = await postWithBackoff(
    "https://api.openai.com/v1/chat/completions",
    {
      "Content-Type": "application/json",
      Authorization: `Bearer ${apiKey}`
    },
    payload
  );

  return parseJudgment(response.choices[0].message.content);
}

async function main() {
  const options = parseArgs(process.argv.slice(2));
  const apiKey = process.env.OPENAI_API_KEY;

  if (!apiKey) {
    throw new Error("Missing OPENAI_API_KEY for survey benchmark judge.");
  }

  const raw = JSON.parse(fs.readFileSync(options.inputFile, "utf8"));
  const cache = loadCache(options.cacheFile);
  const judgedResults = [];

  for (const item of raw.results || []) {
    const fingerprint = fingerprintItem(item);
    const cacheKey = item.benchmark_id;
    const cached = cache[cacheKey];

    if (cached && cached.fingerprint === fingerprint) {
      judgedResults.push({
        benchmark_id: item.benchmark_id,
        ...cached.judgment
      });
      continue;
    }

    console.log(`Judging ${item.benchmark_id}`);
    const judgment = await judgeItem(item, options.model, apiKey, options.verifyUrls);
    cache[cacheKey] = { fingerprint, judgment };
    saveCache(options.cacheFile, cache);
    judgedResults.push({
      benchmark_id: item.benchmark_id,
      ...judgment
    });
  }

  function summarizeBlock(blockName) {
    return {
      base_wins: judgedResults.filter((item) => item[blockName]?.winner === "base").length,
      rag_wins: judgedResults.filter((item) => item[blockName]?.winner === "rag").length,
      ties: judgedResults.filter((item) => item[blockName]?.winner === "tie").length,
      average_base_score:
        judgedResults.reduce((sum, item) => sum + (Number(item[blockName]?.base_score) || 0), 0) / Math.max(judgedResults.length, 1),
      average_rag_score:
        judgedResults.reduce((sum, item) => sum + (Number(item[blockName]?.rag_score) || 0), 0) / Math.max(judgedResults.length, 1)
    };
  }

  const summary = {
    url_eval: summarizeBlock("url_eval"),
    content_eval: summarizeBlock("content_eval")
  };

  fs.mkdirSync(path.dirname(options.outputFile), { recursive: true });
  fs.writeFileSync(
    options.outputFile,
    JSON.stringify(
      {
        created_at: new Date().toISOString(),
        model: options.model,
        input_file: options.inputFile,
        summary,
        judgments: judgedResults
      },
      null,
      2
    ) + "\n",
    "utf8"
  );

  console.log(`Wrote LLM judgment results to ${options.outputFile}`);
}

main().catch((error) => {
  console.error("Failed to judge survey benchmark:", error);
  process.exitCode = 1;
});
