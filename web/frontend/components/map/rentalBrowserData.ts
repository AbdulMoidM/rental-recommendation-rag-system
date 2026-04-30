export type BrowseListing = {
  id: string;
  title: string;
  price: string;
  price_monthly: number | null;
  address: string;
  location: string;
  city: string;
  beds: number | null;
  baths: number | null;
  bathrooms: number | null;
  lat: number | null;
  lng: number | null;
  latitude: number | null;
  longitude: number | null;
  url: string | null;
  source: string;
  image_url: string | null;
};

export type LocatedBrowseListing = BrowseListing & {
  resolvedLat: number;
  resolvedLng: number;
};

const GREATER_VANCOUVER_BOUNDS = {
  minLat: 48.95,
  maxLat: 49.45,
  minLng: -123.35,
  maxLng: -122.45
};

export const CITY_CENTERS: Record<string, { lat: number; lng: number }> = {
  Vancouver: { lat: 49.2827, lng: -123.1207 },
  Burnaby: { lat: 49.2488, lng: -122.9805 },
  Richmond: { lat: 49.1666, lng: -123.1336 },
  Surrey: { lat: 49.1044, lng: -122.8011 },
  Coquitlam: { lat: 49.2838, lng: -122.7932 },
  "Port Coquitlam": { lat: 49.2625, lng: -122.7811 },
  "Port Moody": { lat: 49.2831, lng: -122.8316 },
  "North Vancouver": { lat: 49.3206, lng: -123.0738 },
  "West Vancouver": { lat: 49.3286, lng: -123.1602 },
  "New Westminster": { lat: 49.2057, lng: -122.911 },
  Delta: { lat: 49.0847, lng: -123.0586 },
  Langley: { lat: 49.1042, lng: -122.6604 },
  "White Rock": { lat: 49.0253, lng: -122.8028 },
  "Maple Ridge": { lat: 49.2193, lng: -122.5984 },
  "Pitt Meadows": { lat: 49.2212, lng: -122.6897 }
};

export function cityFromText(value: string | null | undefined) {
  const text = String(value || "").toLowerCase();
  const match = Object.keys(CITY_CENTERS)
    .sort((left, right) => right.length - left.length)
    .find((city) => text.includes(city.toLowerCase()));
  return match || "";
}

export function normalizeBrowseCity(listing: BrowseListing) {
  return String(listing.city || "").trim();
}

export function normalizeListingLocation(listing: BrowseListing): LocatedBrowseListing | null {
  const latitude = Number.isFinite(listing.latitude) ? Number(listing.latitude) : Number(listing.lat);
  const longitude = Number.isFinite(listing.longitude) ? Number(listing.longitude) : Number(listing.lng);

  const isValidLatitude = Number.isFinite(latitude) && latitude >= -90 && latitude <= 90;
  const isValidLongitude = Number.isFinite(longitude) && longitude >= -180 && longitude <= 180;

  if (!isValidLatitude || !isValidLongitude) {
    return null;
  }

  const isInGreaterVancouver =
    latitude >= GREATER_VANCOUVER_BOUNDS.minLat &&
    latitude <= GREATER_VANCOUVER_BOUNDS.maxLat &&
    longitude >= GREATER_VANCOUVER_BOUNDS.minLng &&
    longitude <= GREATER_VANCOUVER_BOUNDS.maxLng;

  if (!isInGreaterVancouver) {
    return null;
  }

  return {
    ...listing,
    resolvedLat: latitude,
    resolvedLng: longitude
  };
}
