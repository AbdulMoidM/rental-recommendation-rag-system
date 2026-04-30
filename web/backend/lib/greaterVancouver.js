const GREATER_VANCOUVER_CITIES = [
  "Vancouver",
  "Burnaby",
  "Richmond",
  "Surrey",
  "Coquitlam",
  "Port Coquitlam",
  "Port Moody",
  "North Vancouver",
  "West Vancouver",
  "New Westminster",
  "Delta",
  "Langley",
  "White Rock",
  "Maple Ridge",
  "Pitt Meadows"
];

const GREATER_VANCOUVER_CITY_SET = new Set(GREATER_VANCOUVER_CITIES);
const CITY_MATCH_CANDIDATES = GREATER_VANCOUVER_CITIES
  .map((city) => ({ city, needle: city.toLowerCase() }))
  .sort((left, right) => right.needle.length - left.needle.length);

function cityFromText(value) {
  const text = String(value || "").toLowerCase();

  for (const candidate of CITY_MATCH_CANDIDATES) {
    if (text.includes(candidate.needle)) {
      return candidate.city;
    }
  }

  return "";
}

function isGreaterVancouverCity(value) {
  return GREATER_VANCOUVER_CITY_SET.has(String(value || "").trim());
}

module.exports = {
  GREATER_VANCOUVER_CITIES,
  GREATER_VANCOUVER_CITY_SET,
  cityFromText,
  isGreaterVancouverCity
};
