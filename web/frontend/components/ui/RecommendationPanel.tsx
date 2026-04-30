import { RecommendationCard } from "./RecommendationCard";
import { RentalRecommendation } from "./rentalUi";

type RecommendationAction = "save" | "remove";

type RecommendationPanelProps = {
  recommendations: RentalRecommendation[];
  mode: "recommended" | "saved";
  savedCount: number;
  isLoading: boolean;
  error: string;
  hasSearched: boolean;
  onModeChange: (mode: "recommended" | "saved") => void;
  onFeedback: (listingId: string, action: RecommendationAction) => void;
  pendingIds: string[];
};

export function RecommendationPanel({
  recommendations,
  mode,
  savedCount,
  isLoading,
  error,
  hasSearched,
  onModeChange,
  onFeedback,
  pendingIds
}: RecommendationPanelProps) {
  return (
    <aside className="recommendation-panel" aria-label="Rental workspace">
      <div className="recommendation-panel-header">
        <div>
          <p className="recommendation-panel-eyebrow">{mode === "saved" ? "Saved" : "Listings"}</p>
          <h2>
            {recommendations.length
              ? mode === "saved"
                ? `${recommendations.length} saved`
                : `${recommendations.length} live matches`
              : mode === "saved"
                ? "Saved cards"
                : "Recommendation cards"}
          </h2>
        </div>
        <div className="sidebar-mode-switch" aria-label="Sidebar listing mode">
          <button
            type="button"
            className={mode === "recommended" ? "active" : ""}
            onClick={() => onModeChange("recommended")}
          >
            Recommended
          </button>
          <button
            type="button"
            className={mode === "saved" ? "active" : ""}
            onClick={() => onModeChange("saved")}
          >
            Saved {savedCount ? `(${savedCount})` : ""}
          </button>
        </div>
      </div>

      <div className="recommendation-panel-body">
        {error ? <div className="recommendation-empty">{error}</div> : null}
        {!recommendations.length && !error && isLoading ? (
          <div className="recommendation-empty">Loading live matches from the vector index...</div>
        ) : null}
        {recommendations.length > 0 ? (
          <div className="recommendation-grid">
            {recommendations.map((recommendation) => (
              <RecommendationCard
                key={recommendation.id}
                recommendation={recommendation}
                onFeedback={onFeedback}
                feedbackPending={pendingIds.includes(recommendation.id)}
              />
            ))}
          </div>
        ) : null}
        {!error && !isLoading && hasSearched && recommendations.length === 0 ? (
          <div className="recommendation-empty">
            {mode === "saved" ? "No saved cards yet." : "No strong live matches came back for that query yet."}
          </div>
        ) : null}
        {!error && !isLoading && !hasSearched ? (
          <div className="recommendation-empty">
            {mode === "saved"
              ? "Saved cards persist here after you tap the heart button."
              : "Submit a rental question to load cards from the vectorized listing inventory."}
          </div>
        ) : null}
      </div>
    </aside>
  );
}
