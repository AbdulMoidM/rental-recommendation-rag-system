import { useEffect, useState } from "react";
import { createFallbackImage, RentalRecommendation } from "./rentalUi";
import { normalizeListingLink } from "./listingLinks";

type RecommendationAction = "save" | "remove";

type RecommendationCardProps = {
  recommendation: RentalRecommendation;
  onFeedback: (listingId: string, action: RecommendationAction) => void;
  feedbackPending: boolean;
  compact?: boolean;
};

function formatBedrooms(value: number | null) {
  if (value === null || !Number.isFinite(value)) {
    return null;
  }
  return value === 0 ? "Studio" : `${value} bed${value === 1 ? "" : "s"}`;
}

function formatBaths(value: number | null) {
  if (value === null || !Number.isFinite(value) || value <= 0) {
    return null;
  }
  return `${value} bath${value === 1 ? "" : "s"}`;
}

function extractStreet(fullAddress: string | null | undefined) {
  const normalized = String(fullAddress || "").trim();
  if (!normalized) {
    return "";
  }

  return normalized.split(",")[0]?.trim() || "";
}

function inferCity(recommendation: RentalRecommendation) {
  const directCity = String(recommendation.city || "").trim();
  if (directCity) {
    return directCity;
  }

  const fullAddressParts = String(recommendation.fullAddress || "")
    .split(",")
    .map((part) => part.trim())
    .filter(Boolean);
  if (fullAddressParts.length >= 2) {
    return fullAddressParts[1];
  }

  const locationParts = String(recommendation.locationLabel || recommendation.location || "")
    .split(",")
    .map((part) => part.trim())
    .filter(Boolean);
  if (locationParts.length >= 2) {
    return locationParts[1];
  }

  return "";
}

function buildDisplayAddress(recommendation: RentalRecommendation) {
  const street = extractStreet(recommendation.fullAddress);
  const city = inferCity(recommendation);

  if (street && city) {
    return `${street} · ${city}`;
  }

  if (street) {
    return street;
  }

  return recommendation.location || recommendation.locationLabel || "Location unavailable";
}

export function RecommendationCard({
  recommendation,
  onFeedback,
  feedbackPending,
  compact = false
}: RecommendationCardProps) {
  const [isTradeoffOpen, setIsTradeoffOpen] = useState(false);
  const displayAddress = buildDisplayAddress(recommendation);
  const propertyType = recommendation.propertyType || "Rental";
  const priceLabel = recommendation.price || recommendation.priceLabel || "Price unavailable";
  const listingLink = normalizeListingLink(recommendation.listing_urls[0] || recommendation.url);
  const imageSrc =
    recommendation.image_url ||
    recommendation.imageUrl ||
    createFallbackImage(
      recommendation.title || propertyType,
      displayAddress || "Location not specified",
      "#0f766e"
    );

  useEffect(() => {
    setIsTradeoffOpen(false);
  }, [recommendation.id]);

  const cardClassName = compact ? "recommendation-card recommendation-card-compact" : "recommendation-card";
  const bedroomLabel = formatBedrooms(recommendation.beds);
  const bathroomLabel = formatBaths(recommendation.bathrooms);

  return (
    <article className={cardClassName}>
      <div className="recommendation-row">
        <div className="recommendation-row-main">
          <div className="recommendation-media">
            <img
              src={imageSrc}
              alt={recommendation.title || displayAddress}
              className="recommendation-image"
              loading="lazy"
              decoding="async"
            />
          </div>

          <div className="recommendation-row-topline">
            <div className="recommendation-row-address">
              <h3>{recommendation.title}</h3>
              <p>{displayAddress}</p>
            </div>
            <div className="recommendation-row-price">{priceLabel}</div>
          </div>

          <div className="recommendation-row-meta">
            {bedroomLabel ? <span className="recommendation-pill">{bedroomLabel}</span> : null}
            {bathroomLabel ? <span className="recommendation-pill">{bathroomLabel}</span> : null}
            <span className="recommendation-pill">{recommendation.sourceLabel}</span>
            <span className="recommendation-pill">{recommendation.notScamConfidence}% not scam</span>
          </div>

          <div className="recommendation-link-summary">
            <div className="recommendation-link-copy">
              <p className="recommendation-link-address">{recommendation.summary}</p>
            </div>
            {listingLink ? (
              <a href={listingLink.href} target="_blank" rel="noreferrer" className="listing-link-button">
                View Listing
              </a>
            ) : (
              <div className="recommendation-url muted">Listing unavailable</div>
            )}
          </div>

          <div className="recommendation-summary-lines">
            <p><span aria-hidden="true">✓</span>{recommendation.why_it_fits}</p>
            <div className={`tradeoff-row ${isTradeoffOpen ? "open" : ""}`}>
              <button
                type="button"
                className="tradeoff-toggle"
                onClick={() => setIsTradeoffOpen((current) => !current)}
                aria-expanded={isTradeoffOpen}
              >
                <span aria-hidden="true">⚠</span>
                <span>Tradeoff</span>
              </button>
              <div className="tradeoff-copy" aria-hidden={!isTradeoffOpen}>
                <p>{recommendation.tradeoff}</p>
              </div>
            </div>
          </div>

          <div className="recommendation-actions">
            <button
              type="button"
              className={`recommendation-action ${recommendation.feedback.saved ? "active" : ""}`}
              onClick={() => onFeedback(recommendation.id, "save")}
              disabled={feedbackPending}
              aria-label={recommendation.feedback.saved ? "Unsave listing" : "Save listing"}
              title={recommendation.feedback.saved ? "Unsave listing" : "Save listing"}
            >
              <span aria-hidden="true">{recommendation.feedback.saved ? "♥" : "♡"}</span>
            </button>
          </div>
        </div>
      </div>
    </article>
  );
}
