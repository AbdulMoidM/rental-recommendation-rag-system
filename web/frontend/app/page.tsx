import { ChatInterface } from "../components/ChatInterface";

export const dynamic = "force-dynamic";

export default function HomePage() {
  const apiUrl = process.env.API_URL || process.env.NEXT_PUBLIC_API_URL || "http://localhost:5000";
  return <ChatInterface apiUrl={apiUrl} />;
}
