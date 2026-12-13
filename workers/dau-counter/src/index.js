const CORS_HEADERS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
  "Access-Control-Allow-Headers": "Content-Type",
};

const VALID_CLIENT_ID_RE = /^[0-9a-f]{16,64}$/i;
const ALLOWED_OS = new Set(["windows", "linux", "macos", "other"]);

function utcDayString(date = new Date()) {
  return date.toISOString().slice(0, 10);
}

function utcDaysAgoString(days) {
  return new Date(Date.now() - days * 86400 * 1000).toISOString().slice(0, 10);
}

async function sha256Hex(input) {
  const bytes = new TextEncoder().encode(input);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
}

function jsonResponse(payload, status = 200, extraHeaders = {}) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      ...CORS_HEADERS,
      ...extraHeaders,
    },
  });
}

function normalizeOs(rawOs) {
  const v = String(rawOs || "other").trim().toLowerCase();
  return ALLOWED_OS.has(v) ? v : "other";
}

function normalizeVersion(rawVersion) {
  return String(rawVersion || "").replace(/[^0-9A-Za-z._-]/g, "").slice(0, 24);
}

async function handlePing(request, env) {
  let body;
  try {
    body = await request.json();
  } catch {
    return jsonResponse({ ok: false, error: "Invalid JSON body" }, 400);
  }

  const clientId = String(body?.client_id || "").trim().toLowerCase();
  if (!VALID_CLIENT_ID_RE.test(clientId)) {
    return jsonResponse({ ok: false, error: "Invalid client_id format" }, 400);
  }

  const day = utcDayString();
  const osName = normalizeOs(body?.os);
  const appVersion = normalizeVersion(body?.version);
  const serverSalt = String(env.SERVER_SALT || "");
  const clientHash = await sha256Hex(`${day}:${serverSalt}:${clientId}`);
  const nowEpoch = Math.floor(Date.now() / 1000);

  await env.DB.prepare(
    "INSERT OR IGNORE INTO daily_pings (day, client_hash, os, version, first_seen_at) VALUES (?, ?, ?, ?, ?)"
  )
    .bind(day, clientHash, osName, appVersion, nowEpoch)
    .run();

  const row = await env.DB.prepare("SELECT COUNT(*) AS cnt FROM daily_pings WHERE day = ?")
    .bind(day)
    .first();

  return jsonResponse({
    ok: true,
    day,
    daily_users: Number(row?.cnt || 0),
  });
}

async function handleBadge(env) {
  const day = utcDayString();
  const row = await env.DB.prepare("SELECT COUNT(*) AS cnt FROM daily_pings WHERE day = ?")
    .bind(day)
    .first();
  const count = Number(row?.cnt || 0);

  return jsonResponse(
    {
      schemaVersion: 1,
      label: "Daily Users",
      message: String(count),
      color: "0EA5E9",
      cacheSeconds: 300,
    },
    200,
    {
      "Cache-Control": "public, max-age=300",
    }
  );
}

async function handleStats(env) {
  const day = utcDayString();
  const cutoff7d = utcDaysAgoString(6);

  const todayRow = await env.DB.prepare("SELECT COUNT(*) AS cnt FROM daily_pings WHERE day = ?")
    .bind(day)
    .first();
  const weekRow = await env.DB.prepare("SELECT COUNT(*) AS cnt FROM daily_pings WHERE day >= ?")
    .bind(cutoff7d)
    .first();
  const osRows = await env.DB.prepare(
    "SELECT os, COUNT(*) AS cnt FROM daily_pings WHERE day = ? GROUP BY os"
  )
    .bind(day)
    .all();

  const byOs = {};
  for (const r of osRows?.results || []) {
    byOs[r.os] = Number(r.cnt || 0);
  }

  return jsonResponse(
    {
      day,
      daily_users: Number(todayRow?.cnt || 0),
      trailing_7d_total: Number(weekRow?.cnt || 0),
      by_os: byOs,
      updated_at: new Date().toISOString(),
    },
    200,
    {
      "Cache-Control": "public, max-age=60",
    }
  );
}

export default {
  async fetch(request, env) {
    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: CORS_HEADERS });
    }

    const url = new URL(request.url);
    const path = url.pathname;

    if (request.method === "GET" && path === "/health") {
      return jsonResponse({ ok: true, service: "openzenless-dau" });
    }
    if (request.method === "POST" && path === "/ping") {
      return handlePing(request, env);
    }
    if (request.method === "GET" && (path === "/badge.json" || path === "/badge/dau.json")) {
      return handleBadge(env);
    }
    if (request.method === "GET" && path === "/stats") {
      return handleStats(env);
    }

    return jsonResponse({ ok: false, error: "Not found" }, 404);
  },

  async scheduled(_event, env) {
    const pruneBefore = utcDaysAgoString(30);
    await env.DB.prepare("DELETE FROM daily_pings WHERE day < ?")
      .bind(pruneBefore)
      .run();
  },
};
