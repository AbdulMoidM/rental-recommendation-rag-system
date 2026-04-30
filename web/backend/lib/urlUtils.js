function extractUrls(text) {
  const matches = String(text || "").match(/https?:\/\/[^\s)\]]+/g) || [];
  const cleaned = matches.map((url) => url.replace(/[.,;:!?]+$/, ""));
  return Array.from(new Set(cleaned));
}

function parsePipeSeparatedUrls(value) {
  return Array.from(
    new Set(
      String(value || "")
        .split("|")
        .map((item) => item.trim())
        .filter(Boolean)
    )
  );
}

function appendVerifiedUrlSection(responseText, urls, fallbackMessage) {
  const rawText = String(responseText || "");
  const markerIndex = rawText.toLowerCase().lastIndexOf("verified listing urls:");
  const text = (markerIndex >= 0 ? rawText.slice(0, markerIndex) : rawText).trim();
  const lines = [text];

  if (urls.length) {
    lines.push("", "Verified listing URLs:");
    for (const url of urls) {
      lines.push(`- ${url}`);
    }
  } else {
    lines.push("", `Verified listing URLs: ${fallbackMessage}`);
  }

  return lines.join("\n").trim();
}

module.exports = {
  appendVerifiedUrlSection,
  extractUrls,
  parsePipeSeparatedUrls
};
