import { CITY_CENTERS } from "./rentalBrowserData";

export type BrowseFilters = {
  city: string;
  minPrice: string;
  maxPrice: string;
  beds: string;
  sortBy: "price" | "beds" | "city";
  sortOrder: "asc" | "desc";
};

type RentalFiltersProps = {
  filters: BrowseFilters;
  onChange: (filters: BrowseFilters) => void;
  cities: string[];
};

export function RentalFilters({ filters, onChange, cities }: RentalFiltersProps) {
  const cityOptions = cities.length ? cities : Object.keys(CITY_CENTERS);

  return (
    <div className="browse-filters" aria-label="Rental filters">
      <label>
        <span>City</span>
        <select value={filters.city} onChange={(event) => onChange({ ...filters, city: event.target.value })}>
          <option value="all">All cities</option>
          {cityOptions.map((city) => (
            <option key={city} value={city}>
              {city}
            </option>
          ))}
        </select>
      </label>

      <label>
        <span>Min price</span>
        <input
          type="number"
          min="0"
          inputMode="numeric"
          value={filters.minPrice}
          onChange={(event) => onChange({ ...filters, minPrice: event.target.value })}
          placeholder="Any"
        />
      </label>

      <label>
        <span>Max price</span>
        <input
          type="number"
          min="0"
          inputMode="numeric"
          value={filters.maxPrice}
          onChange={(event) => onChange({ ...filters, maxPrice: event.target.value })}
          placeholder="Any"
        />
      </label>

      <label>
        <span>Bedrooms</span>
        <select value={filters.beds} onChange={(event) => onChange({ ...filters, beds: event.target.value })}>
          <option value="any">Any</option>
          <option value="0">Studio</option>
          <option value="1">1+</option>
          <option value="2">2+</option>
          <option value="3">3+</option>
          <option value="4">4+</option>
          <option value="5">5+</option>
        </select>
      </label>

      <label>
        <span>Sort by</span>
        <select value={filters.sortBy} onChange={(event) => onChange({ ...filters, sortBy: event.target.value as BrowseFilters["sortBy"] })}>
          <option value="price">Price</option>
          <option value="beds">Beds</option>
          <option value="city">City</option>
        </select>
      </label>

      <label>
        <span>Order</span>
        <select
          value={filters.sortOrder}
          onChange={(event) => onChange({ ...filters, sortOrder: event.target.value as BrowseFilters["sortOrder"] })}
        >
          <option value="asc">Ascending</option>
          <option value="desc">Descending</option>
        </select>
      </label>
    </div>
  );
}
