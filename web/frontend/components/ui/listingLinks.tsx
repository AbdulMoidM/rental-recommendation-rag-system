type ListingLinkMeta = {
  href: string;
  source: string;
  domain: string;
};

const REDIRECT_PARAM_KEYS = [
  "detailPageUrl",
  "url",
  "u",
  "dest",
  "destination",
  "redirect",
  "redirect_url",
  "target"
];

function safeDecode(value: string) {
  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
}

function looksLikeHttpUrl(value: string) {
  return /^https?:\/\//i.test(value.trim());
}

export function unwrapRedirectUrl(rawUrl: string | null) {
  let current = String(rawUrl || "").trim();
  if (!current) {
    return "";
  }

  for (let depth = 0; depth < 3; depth += 1) {
    try {
      const parsed = new URL(current);
      let nextUrl = "";

      for (const key of REDIRECT_PARAM_KEYS) {
        const candidate = parsed.searchParams.get(key);
        if (candidate && looksLikeHttpUrl(safeDecode(candidate))) {
          nextUrl = safeDecode(candidate);
          break;
        }
      }

      if (!nextUrl) {
        return parsed.toString();
      }

      current = nextUrl;
    } catch {
      return current;
    }
  }

  return current;
}

function toDomain(rawUrl: string) {
  try {
    return new URL(rawUrl).hostname.replace(/^www\./i, "").toLowerCase();
  } catch {
    return "unknown";
  }
}

export function sourceFromUrl(rawUrl: string | null) {
  const cleanUrl = unwrapRedirectUrl(rawUrl);
  const domain = toDomain(cleanUrl);

  if (domain.includes("airbnb.com")) {
    return "Airbnb";
  }
  if (domain.includes("craigslist.org")) {
    return "Craigslist";
  }
  if (domain.includes("kijiji.ca")) {
    return "Kijiji";
  }
  if (domain.includes("trovit")) {
    return "Trovit";
  }
  if (domain.includes("rew.ca")) {
    return "REW";
  }
  if (domain.includes("padmapper.com")) {
    return "PadMapper";
  }

  const base = domain.split(".")[0] || domain;
  return base ? base.charAt(0).toUpperCase() + base.slice(1) : "Unknown";
}

export function normalizeListingLink(rawUrl: string | null): ListingLinkMeta | null {
  const href = unwrapRedirectUrl(rawUrl);
  if (!href) {
    return null;
  }

  const domain = toDomain(href);
  return {
    href,
    source: sourceFromUrl(href),
    domain
  };
}
