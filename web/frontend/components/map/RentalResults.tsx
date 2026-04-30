import { normalizeListingLink, sourceFromUrl } from "../ui/listingLinks";
import { BrowseListing } from "./rentalBrowserData";

type RentalResultsProps = {
  listings: BrowseListing[];
  selectedListingId: string | null;
  onSelectListing: (listingId: string) => void;
};

function formatBedsBaths(listing: BrowseListing) {
  const beds = listing.beds === null || !Number.isFinite(listing.beds)
    ? null
    : listing.beds === 0
      ? "studio"
      : `${listing.beds}b`;
  const baths = listing.baths === null || !Number.isFinite(listing.baths) || listing.baths <= 0 ? null : `${listing.baths}ba`;
  return [beds, baths].filter(Boolean).join(" / ") || "Details pending";
}

export function RentalResults({ listings, selectedListingId, onSelectListing }: RentalResultsProps) {
  return (
    <div className="browse-results-table" role="table" aria-label="Rental results">
      <div className="browse-results-columns" role="row">
        <span>Price</span>
        <span>Address</span>
        <span>Beds/Baths</span>
        <span>Source</span>
        <span>Link</span>
      </div>
      {listings.map((listing) => {
        const link = normalizeListingLink(listing.url);
        const isSelected = selectedListingId === listing.id;

        return (
          <div
            className={`browse-result-row ${isSelected ? "selected" : ""}`}
            role="row"
            key={listing.id}
            onClick={() => onSelectListing(listing.id)}
            onKeyDown={(event) => {
              if (event.key === "Enter" || event.key === " ") {
                event.preventDefault();
                onSelectListing(listing.id);
              }
            }}
            tabIndex={0}
          >
            <span className="browse-result-price browse-result-price-cell">{listing.price}</span>
            <span className="browse-result-address browse-result-address-cell" title={listing.address}>
              {listing.address}
            </span>
            <span className="browse-result-details-cell">{formatBedsBaths(listing)}</span>
            <span className="browse-result-source-cell">{listing.source || sourceFromUrl(listing.url)}</span>
            <span className="browse-result-link-cell">
              {link ? (
                <a
                  href={link.href}
                  target="_blank"
                  rel="noreferrer"
                  onClick={(event) => event.stopPropagation()}
                >
                  View
                </a>
              ) : (
                "Unavailable"
              )}
            </span>
          </div>
        );
      })}
    </div>
  );
}
