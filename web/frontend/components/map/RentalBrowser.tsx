"use client";

import dynamic from "next/dynamic";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { BrowseFilters, RentalFilters } from "./RentalFilters";
import { RentalResults } from "./RentalResults";
import {
  BrowseListing,
  LocatedBrowseListing,
  normalizeBrowseCity,
  normalizeListingLocation
} from "./rentalBrowserData";

const RentalMap = dynamic(() => import("./RentalMap"), {
  ssr: false,
  loading: () => <div className="browse-map browse-map-loading">Loading map...</div>
});

type RentalBrowserProps = {
  apiUrl: string;
};

function useDebouncedValue<T>(value: T, delayMs: number) {
  const [debounced, setDebounced] = useState(value);

  useEffect(() => {
    const timeout = window.setTimeout(() => setDebounced(value), delayMs);
    return () => window.clearTimeout(timeout);
  }, [delayMs, value]);

  return debounced;
}

const DEFAULT_FILTERS: BrowseFilters = {
  city: "all",
  minPrice: "",
  maxPrice: "",
  beds: "any",
  sortBy: "price",
  sortOrder: "asc"
};

const PAGE_SIZE = 50;

export function RentalBrowser({ apiUrl }: RentalBrowserProps) {
  const [listings, setListings] = useState<BrowseListing[]>([]);
  const [filters, setFilters] = useState<BrowseFilters>(DEFAULT_FILTERS);
  const [error, setError] = useState("");
  const [isLoading, setIsLoading] = useState(true);
  const [page, setPage] = useState(1);
  const [selectedListingId, setSelectedListingId] = useState<string | null>(null);
  const debouncedFilters = useDebouncedValue(filters, 300);

  useEffect(() => {
    let cancelled = false;
    setIsLoading(true);
    fetch(`${apiUrl}/api/listings`)
      .then((response) => {
        if (!response.ok) {
          throw new Error(`Listings request failed with status ${response.status}.`);
        }
        return response.json() as Promise<{ listings?: BrowseListing[] }>;
      })
      .then((payload) => {
        if (!cancelled) {
          setListings(Array.isArray(payload.listings) ? payload.listings : []);
          setError("");
        }
      })
      .catch((loadError) => {
        if (!cancelled) {
          setError(loadError instanceof Error ? loadError.message : "Unable to load listings.");
        }
      })
      .finally(() => {
        if (!cancelled) {
          setIsLoading(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [apiUrl]);

  const cities = useMemo(
    () => Array.from(new Set(listings.map((listing) => normalizeBrowseCity(listing)).filter(Boolean))).sort(),
    [listings]
  );

  const filteredListings = useMemo(() => {
    const minPrice = Number(debouncedFilters.minPrice);
    const maxPrice = Number(debouncedFilters.maxPrice);
    const minBeds = Number(debouncedFilters.beds);
    const direction = debouncedFilters.sortOrder === "asc" ? 1 : -1;

    const sortListings = (left: BrowseListing, right: BrowseListing) => {
      if (debouncedFilters.sortBy === "price") {
        const leftPrice = Number.isFinite(left.price_monthly) ? Number(left.price_monthly) : Number.POSITIVE_INFINITY;
        const rightPrice = Number.isFinite(right.price_monthly) ? Number(right.price_monthly) : Number.POSITIVE_INFINITY;
        if (leftPrice !== rightPrice) {
          return (leftPrice - rightPrice) * direction;
        }
      }

      if (debouncedFilters.sortBy === "beds") {
        const leftBeds = Number.isFinite(left.beds) ? Number(left.beds) : Number.POSITIVE_INFINITY;
        const rightBeds = Number.isFinite(right.beds) ? Number(right.beds) : Number.POSITIVE_INFINITY;
        if (leftBeds !== rightBeds) {
          return (leftBeds - rightBeds) * direction;
        }
      }

      if (debouncedFilters.sortBy === "city") {
        const cityCompare = String(left.city || "").localeCompare(String(right.city || ""), "en-CA", { sensitivity: "base" });
        if (cityCompare !== 0) {
          return cityCompare * direction;
        }
      }

      return String(left.address || left.location || left.id).localeCompare(
        String(right.address || right.location || right.id),
        "en-CA",
        { sensitivity: "base" }
      );
    };

    return [...listings]
      .filter((listing) => {
        const normalizedCity = normalizeBrowseCity(listing);

        if (debouncedFilters.city !== "all" && normalizedCity !== debouncedFilters.city) {
          return false;
        }

        if (debouncedFilters.minPrice && Number.isFinite(minPrice) && Number(listing.price_monthly) < minPrice) {
          return false;
        }

        if (debouncedFilters.maxPrice && Number.isFinite(maxPrice) && Number(listing.price_monthly) > maxPrice) {
          return false;
        }

        if (debouncedFilters.beds !== "any" && listing.beds !== null && listing.beds < minBeds) {
          return false;
        }

        return true;
      })
      .sort(sortListings);
  }, [debouncedFilters, listings]);

  const totalResults = filteredListings.length;
  const totalPages = Math.max(1, Math.ceil(totalResults / PAGE_SIZE));

  useEffect(() => {
    setPage(1);
  }, [
    debouncedFilters.city,
    debouncedFilters.minPrice,
    debouncedFilters.maxPrice,
    debouncedFilters.beds,
    debouncedFilters.sortBy,
    debouncedFilters.sortOrder
  ]);

  useEffect(() => {
    if (page > totalPages) {
      setPage(totalPages);
    }
  }, [page, totalPages]);

  const pagedListings = useMemo(() => {
    const start = (page - 1) * PAGE_SIZE;
    return filteredListings.slice(start, start + PAGE_SIZE);
  }, [filteredListings, page]);

  const locatedListings = useMemo(
    () =>
      filteredListings
        .map(normalizeListingLocation)
        .filter((listing): listing is LocatedBrowseListing => Boolean(listing)),
    [filteredListings]
  );

  useEffect(() => {
    if (!selectedListingId) {
      return;
    }

    const stillVisible = filteredListings.some((listing) => listing.id === selectedListingId);
    if (!stillVisible) {
      setSelectedListingId(null);
    }
  }, [filteredListings, selectedListingId]);

  return (
    <main className="browse-shell">
      <section className="browse-main">
        <div className="browse-toolbar">
          <div className="browse-toolbar-header">
            <div>
            <p className="recommendation-panel-eyebrow">Browse</p>
            <h1>Rental Map</h1>
            </div>
            <Link href="/" className="surface-nav-link">
              Back to chat
            </Link>
          </div>
          <RentalFilters filters={filters} onChange={setFilters} cities={cities} />
          <div className="browse-pagination" aria-label="Map/listing pagination">
            <button
              type="button"
              onClick={() => setPage((current) => Math.max(1, current - 1))}
              disabled={page <= 1}
            >
              Previous
            </button>
            <p>
              Page {page} of {totalPages} · {totalResults.toLocaleString("en-CA")} total listings · {PAGE_SIZE} per page
            </p>
            <button
              type="button"
              onClick={() => setPage((current) => Math.min(totalPages, current + 1))}
              disabled={page >= totalPages}
            >
              Next
            </button>
          </div>
        </div>

        {error ? <div className="recommendation-empty">{error}</div> : null}
        {!error && isLoading ? <div className="recommendation-empty">Loading listings...</div> : null}
        {!error && !isLoading ? (
          <RentalMap
            listings={locatedListings}
            selectedCity={debouncedFilters.city}
            selectedListingId={selectedListingId}
            onSelectListing={setSelectedListingId}
          />
        ) : null}
      </section>

      <aside className="browse-results-panel" aria-label="Rental results">
        <div className="browse-results-header">
          <p className="recommendation-panel-eyebrow">Results</p>
          <h2>{pagedListings.length.toLocaleString("en-CA")} listings on this page</h2>
          <p className="browse-results-copy">
            Sorted by {debouncedFilters.sortBy} {debouncedFilters.sortOrder === "asc" ? "ascending" : "descending"}.
          </p>
        </div>
        <RentalResults
          listings={pagedListings}
          selectedListingId={selectedListingId}
          onSelectListing={setSelectedListingId}
        />
      </aside>
    </main>
  );
}
