export type RecommendationFeedback = {
  delta: number;
  removed: boolean;
  saved: boolean;
  compareLater: boolean;
};

export type RecommendationApiItem = {
  id: string;
  title: string;
  price?: string;
  location?: string;
  why_it_fits?: string;
  tradeoff?: string;
  image_url?: string | null;
  listing_urls?: string[];
  url: string | null;
  imageUrl: string | null;
  priceLabel: string;
  beds: number | null;
  bathrooms: number | null;
  sqft: number | null;
  propertyType: string | null;
  locationLabel: string;
  summary: string;
  tags: string[];
  whyRecommended: string[];
  fitReasons?: string[];
  tradeoffReasons?: string[];
  sourceLabel: string;
  notScamConfidence: number;
  petsPolicy?: string | null;
  parking?: boolean | null;
  scamStatus: string;
  matchScore: number;
  rank: number;
  fullAddress?: string | null;
  city?: string | null;
  latitude?: number | null;
  longitude?: number | null;
  feedback: RecommendationFeedback;
};

export type RentalRecommendation = RecommendationApiItem & {
  price: string;
  location: string;
  why_it_fits: string;
  tradeoff: string;
  image_url: string | null;
  listing_urls: string[];
  summary: string;
  tags: string[];
  whyRecommended: string[];
  fitReasons: string[];
  tradeoffReasons: string[];
};

export function createFallbackImage(title: string, location: string, accent: string) {
  const svg = `
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 420">
      <defs>
        <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stop-color="${accent}" />
          <stop offset="100%" stop-color="#f6ead2" />
        </linearGradient>
      </defs>
      <rect width="640" height="420" rx="36" fill="url(#bg)" />
      <circle cx="520" cy="96" r="48" fill="rgba(255,255,255,0.38)" />
      <path d="M0 320 C120 270 200 270 320 320 S520 370 640 292 V420 H0 Z" fill="rgba(255,255,255,0.30)" />
      <path d="M90 272 L194 170 L292 272 V346 H90 Z" fill="rgba(255,250,240,0.92)" />
      <path d="M168 204 L232 204 V272 H168 Z" fill="#c98b55" />
      <path d="M340 246 L434 154 L530 246 V346 H340 Z" fill="rgba(255,255,255,0.82)" />
      <rect x="126" y="292" width="40" height="54" rx="8" fill="#0f766e" opacity="0.88" />
      <rect x="386" y="278" width="36" height="36" rx="8" fill="#0f766e" opacity="0.65" />
      <rect x="438" y="278" width="36" height="36" rx="8" fill="#0f766e" opacity="0.65" />
      <text x="42" y="54" font-family="Georgia, serif" font-size="30" fill="#123b38">${title}</text>
      <text x="42" y="92" font-family="Georgia, serif" font-size="20" fill="#254946">${location}</text>
    </svg>
  `;

  return `data:image/svg+xml;charset=UTF-8,${encodeURIComponent(svg)}`;
}

function cleanSummary(summary: string) {
  const normalized = String(summary || "").replace(/\s+/g, " ").trim();
  const lower = normalized.toLowerCase();
  if (!normalized || lower === "nan" || lower.includes("nan") || normalized.startsWith("{")) {
    return "Summary cannot be displayed for this listing.";
  }

  if (normalized.length <= 180) {
    return normalized;
  }

  return `${normalized.slice(0, 177).trimEnd()}...`;
}

function cleanShortText(value: string, fallback: string, limit = 118) {
  const normalized = String(value || "").replace(/\s+/g, " ").trim();
  const text = normalized && normalized.toLowerCase() !== "nan" ? normalized : fallback;

  if (text.length <= limit) {
    return text;
  }

  return `${text.slice(0, limit - 3).trimEnd()}...`;
}

export function hydrateRecommendation(recommendation: RecommendationApiItem): RentalRecommendation {
  const title = recommendation.title || "Rental listing";
  const location = recommendation.location || recommendation.locationLabel || "Greater Vancouver";
  const url = String(recommendation.url || recommendation.listing_urls?.[0] || "").trim();
  const listingUrls = Array.from(
    new Set(
      [
        ...(Array.isArray(recommendation.listing_urls) ? recommendation.listing_urls : []),
        recommendation.url || ""
      ]
        .map((listingUrl) => String(listingUrl || "").trim())
        .filter(Boolean)
    )
  );
  const fitReasons =
    Array.isArray(recommendation.fitReasons) && recommendation.fitReasons.length
      ? recommendation.fitReasons.filter(Boolean).slice(0, 2)
      : Array.isArray(recommendation.whyRecommended)
        ? recommendation.whyRecommended.filter(Boolean).slice(0, 2)
        : [];
  const tradeoffReasons = Array.isArray(recommendation.tradeoffReasons)
    ? recommendation.tradeoffReasons.filter(Boolean).slice(0, 2)
    : [];
  const whyItFits = cleanShortText(
    recommendation.why_it_fits || fitReasons[0] || "",
    "Matched your rental request from the local listing inventory."
  );
  const tradeoff = cleanShortText(
    recommendation.tradeoff || tradeoffReasons[0] || "",
    "Confirm commute, utilities, and unit details before deciding."
  );

  return {
    ...recommendation,
    price: recommendation.price || recommendation.priceLabel || "Price unavailable",
    location,
    why_it_fits: whyItFits,
    tradeoff,
    image_url: recommendation.image_url || recommendation.imageUrl || null,
    listing_urls: listingUrls,
    url,
    imageUrl: recommendation.imageUrl || recommendation.image_url || null,
    priceLabel: recommendation.priceLabel || recommendation.price || "Price unavailable",
    locationLabel: recommendation.locationLabel || location,
    summary: cleanSummary(recommendation.summary),
    tags: Array.isArray(recommendation.tags) ? recommendation.tags.filter(Boolean).slice(0, 4) : [],
    whyRecommended: Array.isArray(recommendation.whyRecommended)
      ? recommendation.whyRecommended.filter(Boolean).slice(0, 2)
      : [],
    fitReasons,
    tradeoffReasons
  };
}
