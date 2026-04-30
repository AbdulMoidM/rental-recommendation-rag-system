// Backend API entrypoint for the scam-aware rental assistant.
// Run from web/backend with: npm run start

const express = require("express");
const cors = require("cors");
const dotenv = require("dotenv");
const path = require("path");
const { GoogleGenerativeAI } = require("@google/generative-ai");
const { cityFromText, isGreaterVancouverCity } = require("./lib/greaterVancouver");
const { enrichMatchesWithListings, getListingDbStatus, listListings, lookupListingById } = require("./lib/listingDb");
const { createRentalAssistantSystemInstruction } = require("./lib/ragPromptContract");
const { getIndexStatus, getListingField, searchVectorIndex } = require("./lib/vectorIndex");

dotenv.config({ path: path.resolve(__dirname, ".env") });

const app = express();
const port = Number(process.env.PORT || 5000);
const host = process.env.HOST || "0.0.0.0";
const frontendUrl = process.env.FRONTEND_URL || "http://localhost:3000";
const geminiApiKey = process.env.GEMINI_API_KEY;
const geminiModel = process.env.GEMINI_MODEL || "gemini-2.5-flash";
const geminiEmbeddingModel = process.env.GEMINI_EMBEDDING_MODEL || "gemini-embedding-001";
const openAiApiKey = process.env.OPENAI_API_KEY || "";
const openAiModel = process.env.OPENAI_MODEL || "gpt-4.1-mini";
const maxChatHistoryMessages = Number(process.env.MAX_CHAT_HISTORY_MESSAGES || 10);

if (!geminiApiKey) {
  throw new Error("Missing GEMINI_API_KEY. Add it to web/backend/.env before starting the server.");
}

function buildCorsOrigin(frontendUrlValue) {
  const raw = String(frontendUrlValue || "").trim();
  if (!raw || raw === "*") {
    return true;
  }

  const allowedOrigins = raw
    .split(",")
    .map((value) => value.trim())
    .filter(Boolean);

  return (origin, callback) => {
    if (!origin || allowedOrigins.includes(origin)) {
      callback(null, true);
      return;
    }

    callback(new Error(`Origin not allowed by CORS: ${origin}`));
  };
}

const genAI = new GoogleGenerativeAI(geminiApiKey);
const model = genAI.getGenerativeModel({
  model: geminiModel,
  systemInstruction: createRentalAssistantSystemInstruction()
});
const recommendationFeedback = new Map();

app.use(
  cors({
    origin: buildCorsOrigin(frontendUrl)
  })
);
app.use(express.json({ limit: "1mb" }));

app.get("/health", (_req, res) => {
  res.json({
    ok: true,
    vectorIndex: getIndexStatus(),
    listingDb: getListingDbStatus()
  });
});

function formatHistoryForGemini(history) {
  if (!Array.isArray(history)) {
    return [];
  }

  return history
    .filter(
      (message) =>
        message &&
        (message.role === "user" || message.role === "assistant") &&
        typeof message.content === "string" &&
        message.content.trim().length > 0
    )
    .slice(-maxChatHistoryMessages)
    .map((message) => ({
      role: message.role === "assistant" ? "model" : "user",
      parts: [{ text: message.content }]
    }));
}

function formatHistoryForOpenAI(history) {
  if (!Array.isArray(history)) {
    return [];
  }

  return history
    .filter(
      (message) =>
        message &&
        (message.role === "user" || message.role === "assistant") &&
        typeof message.content === "string" &&
        message.content.trim().length > 0
    )
    .slice(-maxChatHistoryMessages)
    .map((message) => ({
      role: message.role,
      content: message.content
    }));
}

function normalizeOptionalString(value) {
  const normalized = String(value || "").trim();
  return normalized || null;
}

function toSpecifiedLabel(value) {
  return normalizeOptionalString(value) || "not specified";
}

function hasNegativePhrase(text) {
  return /\b(no listings|no matches|none found|could not find|couldn't find|did not find)\b/i.test(text);
}

function buildListingMentionKey(listing) {
  const title = normalizeOptionalString(listing.title) || "";
  const location = normalizeOptionalString(listing.location) || normalizeOptionalString(listing.fullAddress) || "";
  return `${title} ${location}`.trim().toLowerCase();
}

function answerMentionsRetrievedListings(answer, listings) {
  const normalized = String(answer || "").toLowerCase();
  return listings.some((listing) => {
    const mentionKey = buildListingMentionKey(listing);
    if (!mentionKey) {
      return false;
    }
    return mentionKey
      .split(/\s+/)
      .filter((token) => token.length > 4)
      .some((token) => normalized.includes(token));
  });
}

function asNumber(value) {
  if (value === null || value === undefined || value === "") {
    return null;
  }

  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function asKnownBedroomCount(value) {
  return asNumber(value);
}

function asKnownBathroomCount(value) {
  const bathrooms = asNumber(value);
  return bathrooms !== null && bathrooms > 0 ? bathrooms : null;
}

function isAffirmative(value) {
  if (value === true || value === 1) {
    return true;
  }

  return String(value || "").trim().toLowerCase() === "true";
}

function formatPriceLabel(priceMonthly) {
  const amount = asNumber(priceMonthly);
  if (amount === null) {
    return "Price unavailable";
  }

  return new Intl.NumberFormat("en-CA", {
    style: "currency",
    currency: "CAD",
    maximumFractionDigits: 0
  }).format(amount) + "/mo";
}

function clampMatchScore(score) {
  if (!Number.isFinite(score)) {
    return 0;
  }

  return Math.max(1, Math.min(99, Math.round(score * 100)));
}

function toTitleCase(value) {
  return String(value || "")
    .split(/[\s_-]+/)
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1).toLowerCase())
    .join(" ");
}

function buildSourceLabel(match) {
  const source = String(getListingField(match, "source") || "").trim();
  const platform = String(getListingField(match, "platform") || "").trim();
  return toTitleCase(source || platform || "Inventory");
}

function buildTags(match) {
  const tags = [
    toTitleCase(getListingField(match, "property_type")),
    getListingField(match, "pets_policy") ? `Pets: ${getListingField(match, "pets_policy")}` : null,
    isAffirmative(getListingField(match, "is_furnished")) ? "Furnished" : null,
    isAffirmative(getListingField(match, "has_parking")) ? "Parking" : null,
    isAffirmative(getListingField(match, "utilities_inc")) ? "Utilities included" : null
  ].filter(Boolean);

  return Array.from(new Set(tags)).slice(0, 4);
}

function buildWhyRecommended(match) {
  const reasons = [];
  const beds = asKnownBedroomCount(getListingField(match, "beds"));
  const bathrooms = asKnownBathroomCount(getListingField(match, "bathrooms"));
  const sqft = asNumber(getListingField(match, "sqft"));
  const address = String(getListingField(match, "full_address") || getListingField(match, "city") || "").trim();
  const price = formatPriceLabel(getListingField(match, "price_monthly"));
  const sourceLabel = buildSourceLabel(match);

  if (beds !== null || bathrooms !== null || sqft !== null) {
    const stats = [
      beds !== null ? `${beds} bed` : null,
      bathrooms !== null ? `${bathrooms} bath` : null,
      sqft !== null ? `${sqft} sqft` : null
    ].filter(Boolean);
    reasons.push(`Structured listing data shows ${stats.join(", ")} with pricing at ${price}.`);
  }

  if (address) {
    reasons.push(`Mapped to ${address}, so the ranking can use grounded location signals from the vectorized inventory.`);
  }

  if (reasons.length < 2) {
    reasons.push(`Matched from ${sourceLabel} inventory with a strong retrieval score for this query.`);
  }

  return reasons.slice(0, 2);
}

function buildFitReasons(match) {
  return buildWhyRecommended(match);
}

function buildTradeoffReasons(match) {
  const reasons = [];
  const price = asNumber(getListingField(match, "price_monthly"));
  const beds = asKnownBedroomCount(getListingField(match, "beds"));
  const fullAddress = String(getListingField(match, "full_address") || "").trim();
  const city = String(getListingField(match, "city") || "").trim();

  if (price !== null && price >= 2500) {
    reasons.push(`At ${formatPriceLabel(price)}, this can be a stretch for a student budget.`);
  } else if (price !== null && price < 1100) {
    reasons.push("The very low price suggests a basic setup that may need extra verification.");
  }

  if (beds !== null && beds === 0) {
    reasons.push("Studio-style layouts can feel tight if you need more living or study space.");
  }

  if (!fullAddress && city) {
    reasons.push(`The location is only city-level, so commute precision is lower for ${city}.`);
  } else if (fullAddress && !String(fullAddress).match(/\d/)) {
    reasons.push("The location is neighborhood-level, so the map position is approximate.");
  }

  if (!reasons.length) {
    reasons.push("You may want to confirm commute, utilities, and exact unit details before deciding.");
  }

  return reasons.slice(0, 2);
}

function buildSafetyConfidence(match) {
  const combinedScore = Number(match.scam?.combined_score || 0);
  const status = String(match.scam?.status || "clear");

  if (status === "cleared") {
    return Math.max(85, Math.round((1 - combinedScore) * 100));
  }
  if (status === "confirmed_scam") {
    return Math.min(15, Math.round((1 - combinedScore) * 100));
  }
  if (status === "review_recommended") {
    return Math.max(35, Math.min(70, Math.round((1 - combinedScore) * 100)));
  }

  return Math.max(55, Math.min(96, Math.round((1 - combinedScore) * 100)));
}

function getFeedbackAdjustment(id) {
  const entry = recommendationFeedback.get(id);
  if (!entry) {
    return { delta: 0, removed: false, saved: false, compareLater: false };
  }

  let delta = 0;
  if (entry.saved) {
    delta += 0.2;
  }
  if (entry.compareLater) {
    delta += 0.08;
  }
  if (entry.removed) {
    delta -= 2;
  }

  return {
    delta,
    removed: Boolean(entry.removed),
    saved: Boolean(entry.saved),
    compareLater: Boolean(entry.compareLater)
  };
}

function applyFeedbackAction(listingId, action) {
  const current = recommendationFeedback.get(listingId) || {
    saved: false,
    compareLater: false,
    removed: false
  };

  if (action === "save") {
    current.saved = !current.saved;
    if (current.saved) {
      current.removed = false;
    }
  } else if (action === "compare") {
    current.compareLater = !current.compareLater;
    if (current.compareLater) {
      current.removed = false;
    }
  } else if (action === "remove") {
    current.removed = !current.removed;
    if (current.removed) {
      current.saved = false;
      current.compareLater = false;
    }
  } else {
    throw new Error("Unsupported feedback action.");
  }

  recommendationFeedback.set(listingId, current);
  return getFeedbackAdjustment(listingId);
}

function buildRecommendationTitle(match, rank) {
  const propertyType = toTitleCase(getListingField(match, "property_type"));
  const address = String(getListingField(match, "full_address") || "").split(",")[0].trim();
  const beds = asKnownBedroomCount(getListingField(match, "beds"));

  if (beds === 0 && propertyType) {
    return `Studio ${propertyType}`;
  }

  if (beds !== null && propertyType) {
    return `${beds} Bed ${propertyType}`;
  }

  if (propertyType) {
    return propertyType;
  }

  if (address) {
    return address;
  }

  return `Rental Match ${rank}`;
}

function buildLocationLabel(match) {
  const address = String(getListingField(match, "full_address") || "").trim();
  if (address) {
    return address;
  }

  const latitude = asNumber(getListingField(match, "latitude"));
  const longitude = asNumber(getListingField(match, "longitude"));
  if (latitude !== null && longitude !== null) {
    return `${latitude.toFixed(4)}, ${longitude.toFixed(4)}`;
  }

  const city = String(getListingField(match, "city") || "").trim();
  return city || "Location unavailable";
}

function buildRecommendationPayload(match, index) {
  const latitude = asNumber(getListingField(match, "latitude"));
  const longitude = asNumber(getListingField(match, "longitude"));
  const fullAddress = String(getListingField(match, "full_address") || "").trim();
  const city = String(getListingField(match, "city") || "").trim();
  const url = getListingField(match, "url") || null;
  const imageUrl = getListingField(match, "primary_image") || null;
  const priceLabel = formatPriceLabel(getListingField(match, "price_monthly"));
  const locationLabel = buildLocationLabel(match);
  const fitReasons = buildFitReasons(match);
  const tradeoffReasons = buildTradeoffReasons(match);
  const feedback = getFeedbackAdjustment(match.id || match.metadata?.lineage_id || match.metadata?.source_uid);
  const petsPolicy = normalizeOptionalString(getListingField(match, "pets_policy"));
  const hasParking = getListingField(match, "has_parking");
  const parking = hasParking === null || hasParking === undefined || hasParking === ""
    ? null
    : isAffirmative(hasParking);
  const notScamConfidence = buildSafetyConfidence(match);
  return {
    id: match.id || match.metadata?.lineage_id || match.metadata?.source_uid || `match-${index + 1}`,
    title: buildRecommendationTitle(match, index + 1),
    price: priceLabel,
    location: locationLabel,
    why_it_fits: fitReasons[0] || "Matched your rental request from the local listing inventory.",
    tradeoff: tradeoffReasons[0] || "Confirm commute, utilities, and unit details before deciding.",
    image_url: imageUrl,
    listing_urls: url ? [url] : [],
    url,
    imageUrl,
    priceLabel,
    beds: asKnownBedroomCount(getListingField(match, "beds")),
    bathrooms: asKnownBathroomCount(getListingField(match, "bathrooms")),
    sqft: asNumber(getListingField(match, "sqft")),
    propertyType: String(getListingField(match, "property_type") || "").trim() || null,
    locationLabel,
    fullAddress: fullAddress || null,
    city: city || null,
    latitude,
    longitude,
    summary: String(match.summary || "No summary available.").trim(),
    tags: buildTags(match),
    whyRecommended: fitReasons,
    fitReasons,
    tradeoffReasons,
    sourceLabel: buildSourceLabel(match),
    notScamConfidence,
    petsPolicy,
    parking,
    scamStatus: String(match.scam?.status || "clear"),
    matchScore: clampMatchScore(match.score),
    rank: index + 1,
    feedback
  };
}

function isInGreaterVancouverListing(match) {
  const city =
    String(getListingField(match, "city") || "").trim() ||
    cityFromText(getListingField(match, "full_address"));
  return isGreaterVancouverCity(city);
}

function buildFollowUpPrompts(query, listings) {
  const normalizedQuery = String(query || "").toLowerCase();
  const topCity = String(listings[0]?.city || listings[0]?.location || "").trim();

  if (normalizedQuery.includes("pet") || normalizedQuery.includes("dog") || normalizedQuery.includes("cat")) {
    return [
      "Only show pet-friendly options with the shortest commute.",
      "Filter these to the cheapest pet-friendly listings with parking.",
      "Re-rank these by pet policy strength and neighborhood fit."
    ];
  }

  if (normalizedQuery.includes("sfu") || normalizedQuery.includes("ubc") || normalizedQuery.includes("student")) {
    return [
      "Only keep the listings with the shortest transit commute to campus.",
      "Show cheaper alternatives in Burnaby or Vancouver near transit.",
      "Re-rank these by safety, commute, and total monthly value."
    ];
  }

  return [
    `Only show the cheapest options${topCity ? ` in ${topCity}` : ""}.`,
    "Filter these to listings with parking and stronger pet policies.",
    "Re-rank these by scam safety and neighborhood fit."
  ];
}

function buildBrowseListingPayload(row) {
  const id = row.lineage_id || row.source_uid || row.url;
  const price = formatPriceLabel(row.price_monthly);
  const address = String(row.full_address || row.address || row.city || "Location unavailable").trim();
  const city = String(row.city || "").trim() || cityFromText(address);
  return {
    id,
    title: row.property_type ? toTitleCase(row.property_type) : "Rental listing",
    price,
    price_monthly: asNumber(row.price_monthly),
    address,
    location: address,
    city,
    beds: asKnownBedroomCount(row.beds),
    baths: asKnownBathroomCount(row.bathrooms),
    bathrooms: asKnownBathroomCount(row.bathrooms),
    lat: asNumber(row.latitude),
    lng: asNumber(row.longitude),
    latitude: asNumber(row.latitude),
    longitude: asNumber(row.longitude),
    url: row.url || null,
    source: buildSourceLabel({ listing: row, metadata: row }),
    image_url: row.primary_image || null
  };
}

async function retrieveRecommendations(query, limit = 6) {
  const indexStatus = getIndexStatus();
  if (!indexStatus.ok) {
    return {
      listings: [],
      metadata: {
        unavailableReason: indexStatus.reason || "missing_index",
        indexStatus
      }
    };
  }

  const results = await searchVectorIndex({
    genAI,
    query,
    embeddingModel: geminiEmbeddingModel,
    topK: limit
  });

  if (!results || !results.matches.length) {
    return {
      listings: [],
      metadata: {
        indexStatus,
        retrievalCount: 0
      }
    };
  }

  let matches = results.matches;
  try {
    matches = enrichMatchesWithListings(results.matches);
  } catch (error) {
    console.warn("Listing DB enrichment failed for recommendations, falling back to vector metadata only:", error.message || error);
  }

  matches = matches
    .filter((match) => isInGreaterVancouverListing(match))
    .map((match) => {
      const feedback = getFeedbackAdjustment(match.id || match.metadata?.lineage_id || match.metadata?.source_uid);
      return {
        ...match,
        score: match.score + feedback.delta,
        _feedback: feedback
      };
    })
    .filter((match) => !match._feedback.removed)
    .sort((left, right) => right.score - left.score)
    .slice(0, limit);

  const listings = matches.map((match, index) => buildRecommendationPayload(match, index));

  return {
    listings,
    metadata: {
      indexStatus,
      retrievalCount: listings.length,
      vectorMetadata: results.metadata || null
    }
  };
}

function formatListingForAnswerPrompt(listing) {
  return {
    id: listing.id,
    title: toSpecifiedLabel(listing.title),
    price: toSpecifiedLabel(listing.price),
    location: toSpecifiedLabel(listing.location),
    beds: listing.beds === null ? "not specified" : listing.beds,
    bathrooms: listing.bathrooms === null ? "not specified" : listing.bathrooms,
    sqft: listing.sqft === null ? "not specified" : listing.sqft,
    pets: listing.petsPolicy === null ? "not specified" : listing.petsPolicy,
    parking: listing.parking === null ? "not specified" : listing.parking ? "yes" : "no",
    notScamConfidence: Number.isFinite(Number(listing.notScamConfidence))
      ? `${Number(listing.notScamConfidence)}%`
      : "not specified",
    scamStatus: toSpecifiedLabel(listing.scamStatus),
    url: toSpecifiedLabel(listing.url)
  };
}

function buildGroundedFallbackAnswer(query, listings) {
  const topListings = listings.slice(0, 6);
  const bullets = topListings.map((listing, index) => {
    const pets = listing.petsPolicy || "not specified";
    const parking = listing.parking === null ? "not specified" : listing.parking ? "yes" : "no";
    const scamConfidence = Number.isFinite(Number(listing.notScamConfidence))
      ? `${Number(listing.notScamConfidence)}%`
      : "not specified";
    return `${index + 1}. ${listing.title} (${listing.price} · ${listing.location}) - pets: ${pets}; parking: ${parking}; scam confidence: ${scamConfidence}.`;
  });

  const followUps = buildFollowUpPrompts(query, topListings);

  return [
    `For "${query}", these are the strongest retrieved listings from the current result set:`,
    ...bullets,
    "Each recommendation above is grounded in the retrieved listings shown in the cards.",
    "",
    "Suggested follow-up prompts:",
    ...followUps.map((prompt) => `- ${prompt}`)
  ].join("\n");
}

function buildOrderedListingsAnswer(query, listings) {
  const topListings = listings.slice(0, 6);
  const intro = `Here are the retrieved listings for "${query}" in the same order as the cards:`;
  const bullets = topListings.map((listing, index) => {
    const pets = listing.petsPolicy || "not specified";
    const parking = listing.parking === null ? "not specified" : listing.parking ? "yes" : "no";
    const beds = listing.beds === null ? "not specified" : listing.beds === 0 ? "Studio" : String(listing.beds);
    const bathrooms = listing.bathrooms === null ? "not specified" : String(listing.bathrooms);
    const sqft = listing.sqft === null ? "not specified" : String(listing.sqft);

    return [
      `${index + 1}. "${listing.title}" in ${listing.location}`,
      `**Price:** ${listing.price}`,
      `**Pets:** ${pets}`,
      `**Beds:** ${beds}, Bathrooms: ${bathrooms}, Sqft: ${sqft}, Parking: ${parking}`,
      `${listing.why_it_fits}`,
      `**Trade-offs:** ${listing.tradeoff}`
    ].join("\n");
  });

  const followUps = buildFollowUpPrompts(query, topListings);

  return [
    intro,
    ...bullets,
    "",
    "Suggested follow-up prompts:",
    ...followUps.map((prompt) => `- ${prompt}`)
  ].join("\n");
}

function normalizeForMatch(value) {
  return String(value || "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .trim();
}

function answerMatchesListingOrder(answer, listings) {
  const listingSection = String(answer || "").split(/suggested follow-up prompts:/i)[0] || "";
  const normalizedAnswer = normalizeForMatch(listingSection);
  if (!normalizedAnswer || !listings.length) {
    return false;
  }

  let cursor = 0;
  for (const listing of listings.slice(0, 6)) {
    const locationKey = normalizeForMatch(listing.location);
    const titleKey = normalizeForMatch(listing.title);
    const candidateKeys = [titleKey, `${titleKey} ${locationKey}`]
      .map((key) => key.trim())
      .filter((key) => key.length >= 6);

    const nextPositions = candidateKeys
      .map((key) => normalizedAnswer.indexOf(key, cursor))
      .filter((position) => position >= 0);

    if (!nextPositions.length) {
      return false;
    }

    cursor = Math.min(...nextPositions) + 1;
  }

  const numberedItems = listingSection.match(/(^|\n)\s*\d+\./g) || [];
  return numberedItems.length === Math.min(6, listings.length);
}

function sanitizeGroundedAnswer(answer, query, listings) {
  const cleaned = String(answer || "")
    .replace(/verified listing urls:[\s\S]*$/i, "")
    .trim();

  if (!listings.length) {
    return cleaned || `I couldn't find strong listing matches for "${query}" in the current retrieval result.`;
  }

  if (!cleaned || hasNegativePhrase(cleaned) || !answerMentionsRetrievedListings(cleaned, listings)) {
    return buildGroundedFallbackAnswer(query, listings);
  }

  if (!answerMatchesListingOrder(cleaned, listings)) {
    return buildOrderedListingsAnswer(query, listings);
  }

  return cleaned;
}

async function generateChatAnswer({ query, history, listings, useRetrieval }) {
  const groundedListings = listings.slice(0, 6).map((listing) => formatListingForAnswerPrompt(listing));
  const prompt = useRetrieval
    ? groundedListings.length
      ? [
          "Use only the listings in LISTINGS_JSON below.",
          "Do not mention listings that are not in LISTINGS_JSON.",
          "Return exactly one numbered item per listing in LISTINGS_JSON.",
          "Preserve the exact order of LISTINGS_JSON from first to last.",
          "Do not add extra sections, bonus listings, or alternative options outside that list.",
          "Use bold markdown labels for **Price:**, **Pets:**, **Beds:**, and **Trade-offs:**.",
          "Do not use a 'Why it fits:' label; include the fit explanation as plain text on its own line.",
          "End with a 'Suggested follow-up prompts:' section containing exactly three dash bullets.",
          "If any field is missing, explicitly say 'not specified' instead of rejecting the listing.",
          "Do not say there are no listings because LISTINGS_JSON is non-empty.",
          "Rank and compare the options based on the user's request.",
          "Cite listings by title and location from LISTINGS_JSON.",
          "",
          "LISTINGS_JSON:",
          JSON.stringify(groundedListings, null, 2),
          "",
          "USER_QUERY:",
          query
        ].join("\n")
      : [
          "No listings were retrieved for this user query.",
          "Say that no strong matches were found and suggest what constraints to relax.",
          "",
          "USER_QUERY:",
          query
        ].join("\n")
    : query;

  try {
    const geminiHistory = formatHistoryForGemini(history);
    const response = await model.generateContent({
      contents: [
        ...geminiHistory,
        {
          role: "user",
          parts: [{ text: prompt }]
        }
      ]
    });

    const answer = response?.response?.text?.() || "";
    return sanitizeGroundedAnswer(answer, query, listings);
  } catch (geminiError) {
    console.warn(`Gemini answer generation failed, trying fallback: ${geminiError.message || geminiError}`);
  }

  if (openAiApiKey) {
    try {
      const response = await fetch("https://api.openai.com/v1/chat/completions", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${openAiApiKey}`
        },
        body: JSON.stringify({
          model: openAiModel,
          messages: [
            {
              role: "system",
              content: createRentalAssistantSystemInstruction()
            },
            ...formatHistoryForOpenAI(history),
            {
              role: "user",
              content: prompt
            }
          ],
          temperature: 0.2
        })
      });

      if (!response.ok) {
        const detail = String(await response.text()).trim();
        throw new Error(`OpenAI fallback failed with ${response.status}${detail ? `: ${detail}` : ""}`);
      }

      const payload = await response.json();
      const answer = payload?.choices?.[0]?.message?.content || "";
      return sanitizeGroundedAnswer(answer, query, listings);
    } catch (openAiError) {
      console.warn(`OpenAI answer fallback failed, using deterministic fallback: ${openAiError.message || openAiError}`);
    }
  }

  return useRetrieval && listings.length
    ? buildOrderedListingsAnswer(query, listings)
    : buildGroundedFallbackAnswer(query, listings);
}

async function handleChat(req, res, { useRetrieval }) {
  const { query, history } = req.body || {};
  const limit = Math.max(1, Math.min(12, Number(req.body?.limit || 6)));

  if (typeof query !== "string" || query.trim().length === 0) {
    return res.status(400).json({ error: "The request body must include a non-empty query string." });
  }

  try {
    const normalizedQuery = query.trim();
    const retrievalResult = useRetrieval
      ? await retrieveRecommendations(normalizedQuery, limit)
      : { listings: [], metadata: { retrievalDisabled: true } };
    const listings = retrievalResult.listings || [];
    const answer = await generateChatAnswer({
      query: normalizedQuery,
      history,
      listings,
      useRetrieval
    });

    return res.json({
      answer,
      listings,
      query: normalizedQuery,
      metadata: retrievalResult.metadata || null
    });
  } catch (error) {
    console.error("Chat route error:", error);
    return res.status(500).json({ error: error.message || "Unexpected server error." });
  }
}

app.post("/api/chat", async (req, res) => handleChat(req, res, { useRetrieval: true }));
app.post("/api/chat/base", async (req, res) => handleChat(req, res, { useRetrieval: false }));

app.get("/api/recommendations", async (req, res) => {
  const query = String(req.query.query || "").trim();
  const limit = Math.max(1, Math.min(12, Number(req.query.limit || 6)));

  if (!query) {
    return res.status(400).json({ error: "The query parameter is required." });
  }

  try {
    const payload = await retrieveRecommendations(query, limit);
    return res.json({
      recommendations: payload.listings,
      listings: payload.listings,
      query,
      metadata: payload.metadata || null,
      unavailableReason: payload.metadata?.unavailableReason || undefined
    });
  } catch (error) {
    console.error("Recommendations route error:", error);
    return res.status(500).json({ error: error.message || "Unexpected server error." });
  }
});

app.get("/api/listings", (req, res) => {
  try {
    const limit = Math.max(1, Math.min(1200, Number(req.query.limit || 1200)));
    const listings = listListings({ limit, downloadIfMissing: true })
      .map(buildBrowseListingPayload)
      .filter((listing) => listing.id && isGreaterVancouverCity(listing.city));
    return res.json({ listings });
  } catch (error) {
    console.error("Listings route error:", error);
    return res.status(500).json({ error: error.message || "Unexpected server error." });
  }
});

app.post("/api/recommendations/feedback", (req, res) => {
  const listingId = String(req.body?.listingId || "").trim();
  const action = String(req.body?.action || "").trim().toLowerCase();

  if (!listingId) {
    return res.status(400).json({ error: "listingId is required." });
  }

  if (!["save", "compare", "remove"].includes(action)) {
    return res.status(400).json({ error: "action must be one of save, compare, or remove." });
  }

  try {
    const feedback = applyFeedbackAction(listingId, action);
    return res.json({ ok: true, feedback });
  } catch (error) {
    return res.status(500).json({ error: error.message || "Unexpected server error." });
  }
});

app.get("/api/index-status", (_req, res) => {
  res.json(getIndexStatus());
});

app.get("/api/listing/:id", (req, res) => {
  try {
    const listing = lookupListingById(req.params.id);
    if (!listing) {
      return res.status(404).json({ error: "Listing not found." });
    }
    return res.json({ listing });
  } catch (error) {
    console.error("Listing lookup error:", error);
    return res.status(500).json({ error: error.message || "Unexpected server error." });
  }
});

app.listen(port, host, () => {
  console.log(`Backend listening on http://${host}:${port}`);
});
