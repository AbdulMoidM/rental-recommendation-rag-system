const { execFileSync } = require("child_process");

const { GoogleGenerativeAI } = require("@google/generative-ai");

let cachedVertexToken = null;
let cachedVertexTokenAtMs = 0;

function normalizeSystemInstruction(systemInstruction) {
  if (!systemInstruction) {
    return "";
  }
  if (Array.isArray(systemInstruction)) {
    return systemInstruction.join("\n");
  }
  return String(systemInstruction);
}

function shouldUseVertex(options = {}) {
  if (options.useVertex !== undefined) {
    return Boolean(options.useVertex);
  }
  return String(process.env.GEMINI_USE_VERTEX || "false").toLowerCase() === "true";
}

function getVertexProjectId(options = {}) {
  return options.projectId || process.env.GCP_PROJECT_ID || process.env.VERTEX_PROJECT_ID || "";
}

function getVertexLocation(options = {}) {
  return options.location || process.env.GCP_LOCATION || process.env.VERTEX_LOCATION || "global";
}

function getVertexEmbeddingLocation(options = {}) {
  return (
    options.embeddingLocation ||
    process.env.GCP_EMBEDDING_LOCATION ||
    process.env.VERTEX_EMBEDDING_LOCATION ||
    "us-central1"
  );
}

function getVertexAccessToken() {
  const now = Date.now();
  if (cachedVertexToken && now - cachedVertexTokenAtMs < 45 * 60 * 1000) {
    return cachedVertexToken;
  }

  const token = execFileSync("gcloud", ["auth", "print-access-token"], {
    encoding: "utf8"
  }).trim();

  if (!token) {
    throw new Error("gcloud auth print-access-token returned an empty token.");
  }

  cachedVertexToken = token;
  cachedVertexTokenAtMs = now;
  return token;
}

async function vertexRequest({ model, method, body, projectId, location }) {
  const accessToken = getVertexAccessToken();
  const modelResource = `projects/${projectId}/locations/${location}/publishers/google/models/${model}`;
  const url = `https://aiplatform.googleapis.com/v1/${modelResource}:${method}`;

  const response = await fetch(url, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${accessToken}`,
      "Content-Type": "application/json"
    },
    body: JSON.stringify(body)
  });

  if (response.ok) {
    return response.json();
  }

  let payload = null;
  try {
    payload = await response.json();
  } catch (_error) {
    payload = null;
  }

  const error = new Error(
    payload?.error?.message || `Vertex request failed with ${response.status} ${response.statusText}`
  );
  error.status = response.status;
  error.statusText = response.statusText;
  error.errorDetails = payload?.error?.details || [];
  throw error;
}

function createVertexClient({ projectId, location, embeddingLocation }) {
  if (!projectId) {
    throw new Error("Missing GCP_PROJECT_ID/VERTEX_PROJECT_ID for Vertex-backed Gemini client.");
  }

  return {
    getGenerativeModel({ model, systemInstruction }) {
      const normalizedSystemInstruction = normalizeSystemInstruction(systemInstruction);

      return {
        async generateContent(prompt) {
          const payload = {
            contents: [
              {
                role: "user",
                parts: [{ text: String(prompt) }]
              }
            ]
          };

          if (normalizedSystemInstruction) {
            payload.systemInstruction = {
              role: "system",
              parts: [{ text: normalizedSystemInstruction }]
            };
          }

          const data = await vertexRequest({
            model,
            method: "generateContent",
            body: payload,
            projectId,
            location
          });

          const parts = data?.candidates?.[0]?.content?.parts || [];
          const text = parts.map((part) => part?.text || "").join("").trim();

          return {
            response: {
              text: () => text,
              candidates: data?.candidates || [],
              usageMetadata: data?.usageMetadata || null
            }
          };
        },

        async embedContent(text) {
          const data = await vertexRequest({
            model,
            method: "predict",
            body: {
              instances: [
                {
                  content: String(text),
                  task_type: "RETRIEVAL_QUERY"
                }
              ],
              parameters: {
                autoTruncate: true
              }
            },
            projectId,
            location: embeddingLocation
          });

          const values =
            data?.predictions?.[0]?.embeddings?.values ||
            data?.predictions?.[0]?.values ||
            [];

          return {
            embedding: { values },
            usageMetadata: data?.usageMetadata || null
          };
        }
      };
    }
  };
}

function createGeminiClient(options = {}) {
  if (shouldUseVertex(options)) {
    return createVertexClient({
      projectId: getVertexProjectId(options),
      location: getVertexLocation(options),
      embeddingLocation: getVertexEmbeddingLocation(options)
    });
  }

  const apiKey = options.apiKey || process.env.GEMINI_API_KEY;
  if (!apiKey) {
    throw new Error("Missing GEMINI_API_KEY for Gemini API client.");
  }
  return new GoogleGenerativeAI(apiKey);
}

module.exports = {
  createGeminiClient
};
