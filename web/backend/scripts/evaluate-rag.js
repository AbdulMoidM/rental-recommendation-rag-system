const fs = require("fs");
const path = require("path");

const dotenv = require("dotenv");
const { GoogleGenerativeAI } = require("@google/generative-ai");

const { formatRentalContext, searchVectorIndex } = require("../lib/vectorIndex");

dotenv.config({ path: path.resolve(__dirname, "..", ".env") });

const DEFAULT_MODEL = process.env.GEMINI_MODEL || "gemini-2.5-flash";
const DEFAULT_EMBEDDING_MODEL = process.env.GEMINI_EMBEDDING_MODEL || "gemini-embedding-001";
const DEFAULT_QUESTIONS_FILE = path.resolve(__dirname, "..", "data", "eval_questions.json");
const DEFAULT_OUTPUT_FILE = path.resolve(__dirname, "..", "data", "eval_results.json");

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
    questionsFile: DEFAULT_QUESTIONS_FILE,
    outputFile: DEFAULT_OUTPUT_FILE,
    model: DEFAULT_MODEL,
    embeddingModel: DEFAULT_EMBEDDING_MODEL
  };

  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    const next = argv[i + 1];

    if (arg === "--questions-file" && next) {
      result.questionsFile = path.resolve(next);
      i += 1;
    } else if (arg === "--output-file" && next) {
      result.outputFile = path.resolve(next);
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

function loadQuestions(filePath) {
  const text = fs.readFileSync(filePath, "utf8");
  const data = JSON.parse(text);

  if (!Array.isArray(data)) {
    throw new Error("Questions file must contain a JSON array.");
  }

  return data.map((item, index) => ({
    id: item.id || `q${index + 1}`,
    question: String(item.question || "").trim(),
    rubric: item.rubric || ""
  }));
}

function createModel(genAI, modelName) {
  return genAI.getGenerativeModel({
    model: modelName,
    systemInstruction: [
      "You are a retrieval-augmented assistant for a rental recommendation application.",
      "Use the retrieved context when it is relevant, and be transparent when the context is incomplete.",
      "Keep answers concise, helpful, and grounded in the provided information."
    ].join(" ")
  });
}

function buildPrompt(question, retrievedContext) {
  if (!retrievedContext) {
    return [
      "User question:",
      question,
      "",
      "Answer the user's question as helpfully as you can. Be explicit when you are uncertain."
    ].join("\n");
  }

  return [
    "Retrieved context:",
    retrievedContext,
    "",
    "User question:",
    question,
    "",
    "Answer the user's question using the retrieved context where relevant."
  ].join("\n");
}

async function generateText(model, prompt) {
  const response = await withGeminiRetry(
    () => model.generateContent(prompt),
    "Generating Gemini evaluation response"
  );
  return response.response.text();
}

async function main() {
  const options = parseArgs(process.argv.slice(2));
  const geminiApiKey = process.env.GEMINI_API_KEY;

  if (!geminiApiKey) {
    throw new Error("Missing GEMINI_API_KEY for evaluation run.");
  }

  const questions = loadQuestions(options.questionsFile);
  const genAI = new GoogleGenerativeAI(geminiApiKey);
  const model = createModel(genAI, options.model);
  const results = [];

  for (const item of questions) {
    console.log(`Evaluating ${item.id}: ${item.question}`);
    const ragResults = await searchVectorIndex({
      genAI,
      query: item.question,
      embeddingModel: options.embeddingModel
    });
    const retrievedContext =
      ragResults && ragResults.matches.length ? formatRentalContext(ragResults.matches) : null;

    const baseResponse = await generateText(model, buildPrompt(item.question, null));
    const ragResponse = await generateText(model, buildPrompt(item.question, retrievedContext));

    results.push({
      id: item.id,
      question: item.question,
      rubric: item.rubric,
      retrieval_used: Boolean(retrievedContext),
      retrieved_match_count: ragResults?.matches?.length || 0,
      base_response: baseResponse,
      rag_response: ragResponse,
      retrieved_matches:
        ragResults?.matches?.map((match) => ({
          id: match.id,
          score: match.score,
          url: match.metadata.url,
          price_monthly: match.metadata.price_monthly,
          scam_status: match.scam?.status || "unknown"
        })) || []
    });
  }

  fs.mkdirSync(path.dirname(options.outputFile), { recursive: true });
  fs.writeFileSync(
    options.outputFile,
    JSON.stringify(
      {
        created_at: new Date().toISOString(),
        model: options.model,
        embedding_model: options.embeddingModel,
        question_count: results.length,
        results
      },
      null,
      2
    ) + "\n",
    "utf8"
  );

  console.log(`Wrote evaluation results to ${options.outputFile}`);
}

main().catch((error) => {
  console.error("Failed to evaluate base vs RAG:", error);
  process.exitCode = 1;
});
