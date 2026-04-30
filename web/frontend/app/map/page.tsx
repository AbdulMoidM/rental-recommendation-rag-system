import { RentalBrowser } from "../../components/map/RentalBrowser";

export const dynamic = "force-dynamic";

export default function MapPage() {
  const apiUrl = process.env.API_URL || process.env.NEXT_PUBLIC_API_URL || "http://localhost:5000";
  return <RentalBrowser apiUrl={apiUrl} />;
}
