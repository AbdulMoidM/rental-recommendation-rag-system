const fs = require("fs");
const path = require("path");
const { execFileSync } = require("child_process");
const { DatabaseSync } = require("node:sqlite");

const DEFAULT_LISTING_DB_URI =
  process.env.VECTOR_LISTING_DB_URI ||
  "gs://big-data-lab-2-project-data-store/etl/published/unified_rental/listings.sqlite";
const DEFAULT_LISTING_DB_PATH = process.env.VECTOR_LISTING_DB_PATH || "./data/listing_db/latest/listings.sqlite";

let cachedDb = null;
let cachedDbPath = null;

function resolveListingDbPath(dbPath = DEFAULT_LISTING_DB_PATH) {
  if (path.isAbsolute(dbPath)) {
    return dbPath;
  }

  return path.resolve(__dirname, "..", dbPath);
}

function ensureListingDbFile(dbUri = DEFAULT_LISTING_DB_URI, dbPath = DEFAULT_LISTING_DB_PATH) {
  const resolvedPath = resolveListingDbPath(dbPath);
  if (fs.existsSync(resolvedPath)) {
    return resolvedPath;
  }

  if (!dbUri) {
    return null;
  }

  fs.mkdirSync(path.dirname(resolvedPath), { recursive: true });

  if (dbUri.startsWith("gs://")) {
    execFileSync("gcloud", ["storage", "cp", dbUri, resolvedPath], {
      stdio: "inherit"
    });
    return resolvedPath;
  }

  fs.copyFileSync(dbUri, resolvedPath);
  return resolvedPath;
}

function openListingDb({ dbUri = DEFAULT_LISTING_DB_URI, dbPath = DEFAULT_LISTING_DB_PATH, downloadIfMissing = false } = {}) {
  const resolvedPath = resolveListingDbPath(dbPath);
  const localPath = fs.existsSync(resolvedPath)
    ? resolvedPath
    : downloadIfMissing
      ? ensureListingDbFile(dbUri, dbPath)
      : null;

  if (!localPath) {
    return null;
  }

  if (cachedDb && cachedDbPath === localPath) {
    return cachedDb;
  }

  if (cachedDb) {
    cachedDb.close();
  }

  cachedDb = new DatabaseSync(localPath);
  cachedDbPath = localPath;
  return cachedDb;
}

function getListingDbStatus({ dbUri = DEFAULT_LISTING_DB_URI, dbPath = DEFAULT_LISTING_DB_PATH } = {}) {
  const resolvedPath = resolveListingDbPath(dbPath);
  if (fs.existsSync(resolvedPath)) {
    return {
      ok: true,
      dbPath: resolvedPath,
      sourceUri: dbUri
    };
  }

  return {
    ok: false,
    reason: "missing_local_db",
    dbPath: resolvedPath,
    sourceUri: dbUri
  };
}

function lookupListingById(id, options = {}) {
  if (!id) {
    return null;
  }

  const db = openListingDb({ ...options, downloadIfMissing: true });
  if (!db) {
    return null;
  }

  const lineageMatch = db.prepare("SELECT * FROM listings WHERE lineage_id = ? LIMIT 1").get(id);
  if (lineageMatch) {
    return lineageMatch;
  }

  return db.prepare("SELECT * FROM listings WHERE source_uid = ? LIMIT 1").get(id) || null;
}

function enrichMatchesWithListings(matches, options = {}) {
  if (!Array.isArray(matches) || !matches.length) {
    return matches || [];
  }

  return matches.map((match) => {
    const listing =
      lookupListingById(match.metadata?.lineage_id, options) ||
      lookupListingById(match.metadata?.source_uid, options);

    return {
      ...match,
      listing: listing || null
    };
  });
}

function listListings({ limit = 750, downloadIfMissing = true, options = {} } = {}) {
  const db = openListingDb({ ...options, downloadIfMissing });
  if (!db) {
    return [];
  }

  const safeLimit = Math.max(1, Math.min(5000, Number(limit) || 750));
  return db
    .prepare(
      [
        "SELECT lineage_id, source_uid, source, platform, url, price_monthly, property_type,",
        "beds, bathrooms, city, address, full_address, latitude, longitude, primary_image",
        "FROM listings",
        "WHERE price_monthly IS NOT NULL",
        "ORDER BY last_seen_at DESC, date_posted DESC",
        `LIMIT ${safeLimit}`
      ].join(" ")
    )
    .all();
}

module.exports = {
  DEFAULT_LISTING_DB_PATH,
  DEFAULT_LISTING_DB_URI,
  enrichMatchesWithListings,
  getListingDbStatus,
  listListings,
  lookupListingById,
  openListingDb,
  resolveListingDbPath
};
