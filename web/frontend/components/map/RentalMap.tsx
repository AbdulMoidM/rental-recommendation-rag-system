import { useEffect } from "react";
import { CircleMarker, MapContainer, Popup, TileLayer, useMap } from "react-leaflet";
import { normalizeListingLink } from "../ui/listingLinks";
import { CITY_CENTERS, LocatedBrowseListing } from "./rentalBrowserData";

type RentalMapProps = {
  listings: LocatedBrowseListing[];
  selectedCity: string;
  selectedListingId: string | null;
  onSelectListing: (listingId: string) => void;
};

const VANCOUVER_CENTER: [number, number] = [49.2827, -123.1207];
const VANCOUVER_ALL_CITIES_ZOOM = 11;

const CITY_ZOOM_LEVELS: Record<string, number> = {
  Vancouver: 12,
  Burnaby: 12,
  Richmond: 12,
  Surrey: 10.5,
  Coquitlam: 12,
  "Port Coquitlam": 12.5,
  "Port Moody": 12.5,
  "North Vancouver": 12.5,
  "West Vancouver": 12,
  "New Westminster": 13,
  Delta: 11.5,
  Langley: 11.5,
  "White Rock": 13.5,
  "Maple Ridge": 11.5,
  "Pitt Meadows": 12
};

function FitMapToListings({ selectedCity }: { selectedCity: string }) {
  const map = useMap();

  useEffect(() => {
    if (selectedCity === "all") {
      map.setView(VANCOUVER_CENTER, VANCOUVER_ALL_CITIES_ZOOM);
      return;
    }

    const cityCenter = CITY_CENTERS[selectedCity];
    if (cityCenter) {
      const cityZoom = CITY_ZOOM_LEVELS[selectedCity] ?? 12;
      map.setView([cityCenter.lat, cityCenter.lng], cityZoom);
      return;
    }
  }, [map, selectedCity]);

  return null;
}

export default function RentalMap({ listings, selectedCity, selectedListingId, onSelectListing }: RentalMapProps) {
  return (
    <section className="browse-map" aria-label="Greater Vancouver listing map">
      <MapContainer
        center={VANCOUVER_CENTER}
        zoom={VANCOUVER_ALL_CITIES_ZOOM}
        scrollWheelZoom
        preferCanvas
        style={{ height: "100%", width: "100%" }}
      >
        <TileLayer
          attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
          url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
        />
        <FitMapToListings selectedCity={selectedCity} />
        {listings.map((listing) => {
          const isSelected = listing.id === selectedListingId;
          const link = normalizeListingLink(listing.url);
          return (
            <CircleMarker
              key={`marker-${listing.id}`}
              center={[listing.resolvedLat, listing.resolvedLng]}
              radius={isSelected ? 10 : 7}
              pathOptions={{
                color: isSelected ? "#134e4a" : "#0f766e",
                weight: isSelected ? 3 : 2,
                fillColor: isSelected ? "#134e4a" : "#0f766e",
                fillOpacity: 0.75
              }}
              eventHandlers={{
                click: () => onSelectListing(listing.id)
              }}
            >
              <Popup>
                <strong>{listing.price}</strong>
                <br />
                {listing.address}
                <br />
                {link ? (
                  <a href={link.href} target="_blank" rel="noreferrer" className="map-popup-button">
                    View
                  </a>
                ) : null}
              </Popup>
            </CircleMarker>
          );
        })}
      </MapContainer>
    </section>
  );
}
