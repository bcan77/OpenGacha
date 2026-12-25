const VALID_CLIENT_ID_RE = /^[0-9a-f]{16,64}$/i;
const VALID_SESSION_TOKEN_RE = /^[0-9a-f]{64}$/i;
const ALLOWED_OS = new Set(["windows", "linux", "macos", "other"]);
const ALLOWED_STATUS = new Set(["done", "failed", "cancelled"]);
const ALLOWED_GAMES = new Set(["zzz", "hsr", "genshin", "hi3", "unity"]);
const MAX_DAILY_EVENTS_PER_CLIENT = 250;
const COOKIE_NAME = "og_admin";
const LEGACY_COOKIE_NAME = "oz_admin";
const COOKIE_MAX_AGE_SECONDS = 34560000; // 400 days (browser cap); slid forward on every authenticated request

function utcDayString(date = new Date()) {
  return date.toISOString().slice(0, 10);
}

function utcDaysAgoString(days) {
  return new Date(Date.now() - days * 86400 * 1000).toISOString().slice(0, 10);
}

async function sha256Bytes(input) {
  const bytes = new TextEncoder().encode(input);
  return new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
}

async function sha256Hex(input) {
  const digest = await sha256Bytes(input);
  return Array.from(digest, (b) => b.toString(16).padStart(2, "0")).join("");
}

async function constantTimeEqual(a, b) {
  const ah = await sha256Bytes(String(a || ""));
  const bh = await sha256Bytes(String(b || ""));
  let diff = 0;
  for (let i = 0; i < ah.length; i += 1) {
    diff |= ah[i] ^ bh[i];
  }
  return diff === 0;
}

function randomTokenHex() {
  const buf = new Uint8Array(32);
  crypto.getRandomValues(buf);
  return Array.from(buf, (b) => b.toString(16).padStart(2, "0")).join("");
}

function formatSessionCookie(requestUrl, token) {
  const secure = requestUrl.protocol === "https:" ? "; Secure" : "";
  const expires = new Date(Date.now() + COOKIE_MAX_AGE_SECONDS * 1000).toUTCString();
  return `${COOKIE_NAME}=${token}; HttpOnly; SameSite=Lax; Path=/admin; Max-Age=${COOKIE_MAX_AGE_SECONDS}; Expires=${expires}${secure}`;
}

function clearSessionCookies(requestUrl) {
  const secure = requestUrl.protocol === "https:" ? "; Secure" : "";
  return [
    `${COOKIE_NAME}=; HttpOnly; SameSite=Lax; Path=/admin; Max-Age=0${secure}`,
    `${LEGACY_COOKIE_NAME}=; HttpOnly; SameSite=Lax; Path=/admin; Max-Age=0${secure}`,
  ];
}

function readCookieToken(request, name = COOKIE_NAME) {
  const hdr = request.headers.get("Cookie") || "";
  const parts = hdr.split(";");
  const prefix = `${name}=`;
  for (const part of parts) {
    const trimmed = part.trim();
    if (trimmed.startsWith(prefix)) {
      return trimmed.slice(prefix.length).trim();
    }
  }
  return "";
}

async function createTrustedSession(request, requestUrl, env, rawLabel = "") {
  const token = randomTokenHex();
  const tokenHash = await sha256Hex(token);
  const nowEpoch = Math.floor(Date.now() / 1000);
  const ua = normalizeText(request.headers.get("User-Agent") || "", 180);
  const label = normalizeText(rawLabel || "", 64).trim() || inferDeviceLabel(ua);
  await env.DB.prepare(
    "INSERT INTO admin_sessions (token_hash, label, user_agent, created_at, last_used_at) VALUES (?, ?, ?, ?, ?)"
  )
    .bind(tokenHash, label, ua, nowEpoch, nowEpoch)
    .run();
  return { token, tokenHash, cookie: formatSessionCookie(requestUrl, token) };
}

function inferDeviceLabel(ua) {
  const s = String(ua || "");
  if (/Windows/i.test(s)) return "Windows Browser";
  if (/Linux/i.test(s)) return "Linux Browser";
  if (/Macintosh|Mac OS/i.test(s)) return "macOS Browser";
  if (/Android/i.test(s)) return "Android Browser";
  if (/iPhone|iPad/i.test(s)) return "iOS Browser";
  return "Trusted Machine";
}

async function isAdminAuthorized(request, requestUrl, env) {
  const adminPw = String(env.ADMIN_PASSWORD || "").trim();
  if (!adminPw) return { configured: false, authorized: false, tokenHash: "", refreshCookie: "" };
  const authHdr = request.headers.get("Authorization") || "";
  if (authHdr.startsWith("Bearer ")) {
    const ok = await constantTimeEqual(authHdr.slice(7).trim(), adminPw);
    return { configured: true, authorized: ok, tokenHash: "", refreshCookie: "" };
  }
  const token = readCookieToken(request, COOKIE_NAME);
  if (!VALID_SESSION_TOKEN_RE.test(token)) {
    return { configured: true, authorized: false, tokenHash: "", refreshCookie: "" };
  }
  const tokenHash = await sha256Hex(token);
  const row = await env.DB.prepare(
    "SELECT token_hash, last_used_at FROM admin_sessions WHERE token_hash = ?"
  )
    .bind(tokenHash)
    .first();
  if (!row) {
    return { configured: true, authorized: false, tokenHash: "", refreshCookie: "" };
  }
  const nowEpoch = Math.floor(Date.now() / 1000);
  if (nowEpoch - Number(row.last_used_at || 0) > 3600) {
    await env.DB.prepare("UPDATE admin_sessions SET last_used_at = ? WHERE token_hash = ?")
      .bind(nowEpoch, tokenHash)
      .run();
  }
  return {
    configured: true,
    authorized: true,
    tokenHash,
    refreshCookie: formatSessionCookie(requestUrl, token),
  };
}

function jsonResponse(payload, status = 200, extraHeaders = {}) {
  const hdrs = new Headers({
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "no-store",
  });
  for (const [k, v] of Object.entries(extraHeaders)) {
    if (v) hdrs.set(k, v);
  }
  return new Response(JSON.stringify(payload), { status, headers: hdrs });
}

function htmlResponse(html, status = 200, extraHeaders = {}) {
  const hdrs = new Headers({
    "Content-Type": "text/html; charset=utf-8",
    "Cache-Control": "no-store",
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
  });
  for (const [k, v] of Object.entries(extraHeaders)) {
    if (v) hdrs.set(k, v);
  }
  return new Response(html, { status, headers: hdrs });
}

function normalizeOs(rawOs) {
  const v = String(rawOs || "other").trim().toLowerCase();
  return ALLOWED_OS.has(v) ? v : "other";
}

function normalizeGame(rawGame) {
  const v = String(rawGame || "zzz").trim().toLowerCase().replace(/[^a-z0-9]/g, "");
  return ALLOWED_GAMES.has(v) ? v : v.slice(0, 16) || "zzz";
}

function normalizeVersion(rawVersion) {
  return String(rawVersion || "").replace(/[^0-9A-Za-z._-]/g, "").slice(0, 24);
}

function normalizeText(val, maxLen) {
  return String(val || "").slice(0, maxLen);
}

function truncateHeadTail(val, maxLen = 12000, headLen = 3000) {
  const s = String(val || "");
  if (s.length <= maxLen) return s;
  const removed = s.length - maxLen;
  const marker = `\n... [truncated ${removed} chars] ...\n`;
  const tailLen = Math.max(256, maxLen - headLen - marker.length);
  return s.slice(0, headLen) + marker + s.slice(s.length - tailLen);
}

function normalizeFailureKey(raw) {
  let s = String(raw || "").trim();
  if (!s) return "Unknown error (no message)";
  s = s.replace(/\s+\(exit\s+\d+\)\s*$/i, "");
  s = s.replace(/<HOME>[^\s"']*/gi, "<PATH>");
  s = s.replace(/Avatar_[A-Za-z0-9_]+|Monster_[A-Za-z0-9_]+|NPC_[A-Za-z0-9_]+/g, "<ENTITY>");
  s = s.replace(/\b\d{6,}\.blk\b/gi, "<ID>.blk");
  return s.slice(0, 160);
}

async function bumpRateLimit(env, day, clientHash) {
  const row = await env.DB.prepare(
    "INSERT INTO rate_limits (day, client_hash, event_count) VALUES (?, ?, 1) " +
      "ON CONFLICT(day, client_hash) DO UPDATE SET event_count = rate_limits.event_count + 1 " +
      "RETURNING event_count"
  )
    .bind(day, clientHash)
    .first();
  return Number(row?.event_count || 1) <= MAX_DAILY_EVENTS_PER_CLIENT;
}

async function recordDailySession(env, day, clientHash, osName, appVersion, nowEpoch) {
  await env.DB.prepare(
    "INSERT OR IGNORE INTO daily_pings (day, client_hash, os, version, first_seen_at) VALUES (?, ?, ?, ?, ?)"
  )
    .bind(day, clientHash, osName, appVersion, nowEpoch)
    .run();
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
  const clientHash = await sha256Hex(`${day}:${String(env.SERVER_SALT || "")}:${clientId}`);
  const allowed = await bumpRateLimit(env, day, clientHash);
  if (!allowed) return jsonResponse({ ok: false, error: "Rate limited" }, 429);

  await recordDailySession(env, day, clientHash, osName, appVersion, Math.floor(Date.now() / 1000));
  return jsonResponse({ ok: true, day });
}

async function handleExportTelemetry(request, env) {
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
  const clientHash = await sha256Hex(`${day}:${String(env.SERVER_SALT || "")}:${clientId}`);
  const allowed = await bumpRateLimit(env, day, clientHash);
  if (!allowed) return jsonResponse({ ok: false, error: "Rate limited" }, 429);

  const game = normalizeGame(body?.game || "zzz");
  const itemName = normalizeText(body?.item_name || "", 120);
  const engine = normalizeText(body?.engine || "", 24).replace(/[^A-Za-z0-9_.>-]/g, "");
  const sourceKind = normalizeText(body?.source_kind || "", 24).replace(/[^A-Za-z0-9_.-]/g, "");
  const category = normalizeText(body?.category || "general", 48).replace(/[^A-Za-z0-9_.-]/g, "") || "general";
  const rawStatus = String(body?.status || "done").trim().toLowerCase();
  const status = ALLOWED_STATUS.has(rawStatus) ? rawStatus : "done";
  const durationMs = Math.max(0, Math.min(86_400_000, Math.floor(Number(body?.duration_ms) || 0)));
  const itemCount = Math.max(1, Math.min(10_000, Math.floor(Number(body?.item_count) || 1)));
  const errorCode = normalizeText(body?.error_code, 500);
  const logTail = truncateHeadTail(body?.log_tail || "", 2500, 600);
  const nowEpoch = Math.floor(Date.now() / 1000);

  await recordDailySession(env, day, clientHash, osName, appVersion, nowEpoch);
  await env.DB.prepare(
    "INSERT INTO export_events (day, client_hash, os, version, game, item_name, engine, source_kind, category, status, duration_ms, item_count, error_code, log_tail, created_at) " +
      "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
  )
    .bind(day, clientHash, osName, appVersion, game, itemName, engine, sourceKind, category, status, durationMs, itemCount, errorCode, logTail, nowEpoch)
    .run();

  return jsonResponse({ ok: true });
}

async function handleCrashTelemetry(request, env) {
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
  const appVersion = normalizeVersion(body?.version) || "unknown";
  const clientHash = await sha256Hex(`${day}:${String(env.SERVER_SALT || "")}:${clientId}`);
  const allowed = await bumpRateLimit(env, day, clientHash);
  if (!allowed) return jsonResponse({ ok: false, error: "Rate limited" }, 429);

  const title = normalizeText(body?.title || "Unexpected Error", 180);
  const message = normalizeText(body?.message, 2000);
  const traceback = truncateHeadTail(body?.traceback || "", 12000, 3000);
  const context = normalizeText(body?.context || "runtime", 48);
  const fp = normalizeText(body?.fingerprint, 32) || (await sha256Hex(`${context}:${title}`)).slice(0, 16);
  const breadcrumbs = Array.isArray(body?.breadcrumbs)
    ? JSON.stringify(body.breadcrumbs.slice(-10).map((b) => normalizeText(b, 160)))
    : "[]";
  const nowEpoch = Math.floor(Date.now() / 1000);

  await recordDailySession(env, day, clientHash, osName, appVersion, nowEpoch);
  await env.DB.prepare(
    "INSERT INTO crash_reports (fingerprint, version, context, title, message, traceback, breadcrumbs, os, count, resolved, first_seen_at, last_seen_at) " +
      "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, 0, ?, ?) " +
      "ON CONFLICT(fingerprint, version) DO UPDATE SET " +
      "count = crash_reports.count + 1, " +
      "last_seen_at = excluded.last_seen_at, " +
      "resolved = 0, " +
      "os = excluded.os, " +
      "message = excluded.message, " +
      "traceback = excluded.traceback, " +
      "breadcrumbs = excluded.breadcrumbs"
  )
    .bind(fp, appVersion, context, title, message, traceback, breadcrumbs, osName, nowEpoch, nowEpoch)
    .run();

  return jsonResponse({ ok: true, fingerprint: fp });
}

async function handleAdminOverview(env, url, currentTokenHash) {
  const rawDays = Number(url.searchParams.get("days") || 14);
  const windowDays = rawDays === 7 ? 7 : rawDays === 30 ? 30 : 14;
  const day = utcDayString();
  const cutWin = utcDaysAgoString(windowDays - 1);
  const cut30 = utcDaysAgoString(29);

  const [todayRow, winRow, monthRow, dailyRows, osRows, verRows, expRows, failRows, crashRows, sessionRows] = await Promise.all([
    env.DB.prepare("SELECT COUNT(*) AS cnt FROM daily_pings WHERE day = ?").bind(day).first(),
    env.DB.prepare("SELECT COUNT(*) AS cnt FROM daily_pings WHERE day >= ?").bind(cutWin).first(),
    env.DB.prepare("SELECT COUNT(*) AS cnt FROM daily_pings WHERE day >= ?").bind(cut30).first(),
    env.DB.prepare("SELECT day, COUNT(*) AS cnt FROM daily_pings WHERE day >= ? GROUP BY day ORDER BY day ASC").bind(cutWin).all(),
    env.DB.prepare("SELECT os, COUNT(*) AS cnt FROM daily_pings WHERE day >= ? GROUP BY os ORDER BY cnt DESC").bind(cutWin).all(),
    env.DB.prepare("SELECT version, COUNT(*) AS cnt FROM daily_pings WHERE day >= ? GROUP BY version ORDER BY cnt DESC LIMIT 12").bind(cutWin).all(),
    env.DB.prepare("SELECT game, category, os, status, duration_ms, error_code, created_at FROM export_events WHERE day >= ?").bind(cutWin).all(),
    env.DB.prepare("SELECT id, day, game, item_name, category, version, os, engine, source_kind, duration_ms, error_code, log_tail, created_at FROM export_events WHERE day >= ? AND status = 'failed' ORDER BY created_at DESC LIMIT 60").bind(cutWin).all(),
    env.DB.prepare("SELECT fingerprint, version, context, title, message, traceback, breadcrumbs, os, count, resolved, first_seen_at, last_seen_at FROM crash_reports ORDER BY resolved ASC, last_seen_at DESC LIMIT 80").all(),
    env.DB.prepare("SELECT token_hash, label, user_agent, created_at, last_used_at FROM admin_sessions ORDER BY last_used_at DESC LIMIT 40").all(),
  ]);

  const byCat = {};
  const byGame = {};
  const failReasons = {};
  let totalDone = 0;
  let totalFailed = 0;
  let totalCancelled = 0;

  for (const r of expRows?.results || []) {
    const g = r.game || "zzz";
    const c = r.category || "general";
    const key = `${g}:${c}`;
    if (!byCat[key]) byCat[key] = { game: g, category: c, total: 0, done: 0, failed: 0, cancelled: 0, durations: [] };
    if (!byGame[g]) byGame[g] = { game: g, total: 0, done: 0, failed: 0, cancelled: 0 };
    const slot = byCat[key];
    const gslot = byGame[g];
    slot.total += 1;
    gslot.total += 1;
    if (r.status === "done") {
      slot.done += 1;
      gslot.done += 1;
      totalDone += 1;
    } else if (r.status === "failed") {
      slot.failed += 1;
      gslot.failed += 1;
      totalFailed += 1;
      const rk = normalizeFailureKey(r.error_code);
      if (!failReasons[rk]) failReasons[rk] = { reason: rk, count: 0, games: new Set(), last_seen: 0 };
      failReasons[rk].count += 1;
      failReasons[rk].games.add(g);
      const ts = Number(r.created_at || 0);
      if (ts > failReasons[rk].last_seen) failReasons[rk].last_seen = ts;
    } else {
      slot.cancelled += 1;
      gslot.cancelled += 1;
      totalCancelled += 1;
    }
    slot.durations.push(Number(r.duration_ms || 0));
  }

  const exportsByCategory = Object.values(byCat)
    .map((s) => {
      s.durations.sort((a, b) => a - b);
      const n = s.durations.length;
      const avgMs = n ? Math.round(s.durations.reduce((a, b) => a + b, 0) / n) : 0;
      const p95Ms = n ? s.durations[Math.min(n - 1, Math.floor(n * 0.95))] : 0;
      const fin = s.done + s.failed;
      return {
        game: s.game,
        category: s.category,
        total: s.total,
        done: s.done,
        failed: s.failed,
        cancelled: s.cancelled,
        success_pct: fin ? Math.round((s.done / fin) * 1000) / 10 : 100,
        avg_ms: avgMs,
        p95_ms: p95Ms,
      };
    })
    .sort((a, b) => b.total - a.total);

  const gamesBreakdown = Object.values(byGame).sort((a, b) => b.total - a.total);
  const topFailureReasons = Object.values(failReasons)
    .map((f) => ({ reason: f.reason, count: f.count, games: Array.from(f.games), last_seen: f.last_seen }))
    .sort((a, b) => b.count - a.count || b.last_seen - a.last_seen)
    .slice(0, 12);

  const finTotal = totalDone + totalFailed;
  const sessions = (sessionRows?.results || []).map((s) => ({
    token_hash: s.token_hash,
    token_hash_prefix: String(s.token_hash || "").slice(0, 12),
    label: s.label || "Trusted Machine",
    user_agent: s.user_agent || "",
    created_at: Number(s.created_at || 0),
    last_used_at: Number(s.last_used_at || 0),
    is_current: Boolean(currentTokenHash && s.token_hash === currentTokenHash),
  }));

  return {
    day,
    window_days: windowDays,
    dau_today: Number(todayRow?.cnt || 0),
    user_days_window: Number(winRow?.cnt || 0),
    user_days_30d: Number(monthRow?.cnt || 0),
    exports_total: totalDone + totalFailed + totalCancelled,
    exports_done: totalDone,
    exports_failed: totalFailed,
    exports_success_pct: finTotal ? Math.round((totalDone / finTotal) * 1000) / 10 : 100,
    daily_series: dailyRows?.results || [],
    os_window: osRows?.results || [],
    versions_window: verRows?.results || [],
    games_breakdown: gamesBreakdown,
    exports_by_category: exportsByCategory,
    top_failure_reasons: topFailureReasons,
    recent_failures: failRows?.results || [],
    crashes: crashRows?.results || [],
    sessions,
  };
}

function renderLoginHtml(errMsg = "") {
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>OPENGACHA // Telemetry Console</title>
<style>
:root{--bg-void:#09090b;--bg-canvas:#0d0d0f;--bg-surface:#141417;--bg-elevated:#1c1c20;--border:#292930;--border-strong:#3f3f48;--accent:#f5d800;--accent-hover:#ffea3b;--accent-dim:#292508;--accent-ink:#0d0d0f;--text:#ecece8;--text-muted:#8f8f99;--text-dim:#5e5e68;--err:#ef4444}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:grid;place-items:center;padding:24px;background:var(--bg-canvas);color:var(--text);font-family:"Inter","Segoe UI","Noto Sans",system-ui,sans-serif;font-size:12px}
.mono{font-family:"JetBrains Mono","Cascadia Mono","Consolas",monospace}
.card{width:100%;max-width:400px;background:var(--bg-surface);border:1px solid var(--border-strong);border-top:2px solid var(--accent);padding:26px}
.eyebrow{font-size:10px;font-weight:700;letter-spacing:1.2px;color:var(--accent);margin-bottom:8px}
h1{margin:0 0 6px;font-size:19px;letter-spacing:0.4px;color:#f2f2ee}
p{margin:0 0 18px;font-size:12px;color:var(--text-muted);line-height:1.5}
label{display:block;font-size:10px;font-weight:700;letter-spacing:0.8px;color:var(--text-muted);margin:0 0 5px;text-transform:uppercase}
input{width:100%;padding:10px 12px;background:var(--bg-void);border:1px solid var(--border-strong);border-radius:0;color:var(--text);font-size:13px;margin-bottom:14px;outline:none}
input:focus{border-color:var(--accent)}
button{width:100%;padding:11px 14px;border:0;border-radius:0;background:var(--accent);color:var(--accent-ink);font-size:11px;font-weight:800;letter-spacing:1px;text-transform:uppercase;cursor:pointer}
button:hover{background:var(--accent-hover)}
.note{margin-top:14px;padding:10px;border:1px solid var(--border);border-left:2px solid var(--accent);background:var(--bg-elevated);color:var(--text-muted);font-size:11px;line-height:1.45}
.err{margin-bottom:14px;padding:8px 10px;border:1px solid var(--err);background:#2a1215;color:#fca5a5;font-size:11px}
</style></head><body>
<form class="card" method="POST" action="/admin/login">
<div class="eyebrow mono">OPENGACHA // ACCESS GATE</div>
<h1>TELEMETRY CONSOLE</h1>
<p>Private diagnostics, export metrics, and crash triage across OpenGacha studios.</p>
${errMsg ? `<div class="err mono">${errMsg}</div>` : ""}
<label class="mono" for="pw">Admin Password</label>
<input id="pw" type="password" name="password" placeholder="Enter admin password" autofocus required />
<label class="mono" for="lbl">Machine Label (Optional)</label>
<input id="lbl" type="text" name="label" maxlength="64" placeholder="e.g. Home PC / Laptop" />
<button class="mono" type="submit">Authenticate Machine</button>
<div class="note">Trusted device session: stays signed in permanently on this browser until you click Log Out or revoke it in <span class="mono">07 // TRUSTED MACHINES</span>.</div>
</form></body></html>`;
}

function renderDashboardHtml() {
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>OPENGACHA // Telemetry Console</title>
<style>
:root{--bg-void:#09090b;--bg-canvas:#0d0d0f;--bg-surface:#141417;--bg-elevated:#1c1c20;--bg-hover:#25252b;--border:#292930;--border-strong:#3f3f48;--accent:#f5d800;--accent-hover:#ffea3b;--accent-dim:#292508;--accent-ink:#0d0d0f;--paper:#f2f2ee;--text:#ecece8;--text-muted:#8f8f99;--text-dim:#5e5e68;--ok:#22c55e;--info:#38bdf8;--warn:#f59e0b;--err:#ef4444}
*{box-sizing:border-box}
body{margin:0;background:var(--bg-canvas);color:var(--text);font-family:"Inter","Segoe UI","Noto Sans",system-ui,sans-serif;font-size:12px;line-height:1.45}
.mono{font-family:"JetBrains Mono","Cascadia Mono","Consolas",monospace}
.wrap{max-width:1360px;margin:0 auto;padding:18px 20px 40px}
.topbar{display:flex;flex-wrap:wrap;gap:12px;justify-content:space-between;align-items:center;padding:14px 16px;background:var(--bg-surface);border:1px solid var(--border);border-top:2px solid var(--accent);margin-bottom:16px}
.brand-kicker{font-size:10px;font-weight:700;letter-spacing:1.2px;color:var(--accent)}
h1{margin:2px 0 0;font-size:18px;letter-spacing:0.4px;color:var(--paper)}
.meta{font-size:11px;color:var(--text-muted);margin-top:2px}
.controls{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.grp{display:flex;border:1px solid var(--border);background:var(--bg-void)}
.grp button{border:0;border-right:1px solid var(--border);background:transparent;color:var(--text-muted);padding:6px 10px;font-size:10px;font-weight:700;letter-spacing:0.6px;cursor:pointer;font-family:"JetBrains Mono","Cascadia Mono","Consolas",monospace}
.grp button:last-child{border-right:0}
.grp button:hover{color:var(--paper);background:var(--bg-elevated)}
.grp button.active{color:var(--accent);background:var(--accent-dim)}
button.btn{padding:6px 12px;border:1px solid var(--border-strong);border-radius:0;background:var(--bg-elevated);color:var(--text);font-size:10px;font-weight:700;letter-spacing:0.7px;text-transform:uppercase;cursor:pointer;font-family:"JetBrains Mono","Cascadia Mono","Consolas",monospace}
button.btn:hover{border-color:var(--accent);color:var(--accent);background:var(--bg-hover)}
button.btn.pri{background:var(--accent);border-color:var(--accent);color:var(--accent-ink)}
button.btn.pri:hover{background:var(--accent-hover);color:var(--accent-ink)}
button.btn.danger:hover{border-color:var(--err);color:#fca5a5}
.sec{font-size:11px;font-weight:700;letter-spacing:1px;color:var(--accent);margin:0 0 10px;padding-bottom:6px;border-bottom:1px solid var(--border);display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:8px}
.panel{background:var(--bg-surface);border:1px solid var(--border);padding:14px 16px;margin-bottom:16px}
.kpi-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(175px,1fr));gap:10px;margin-bottom:16px}
.kpi{background:var(--bg-surface);border:1px solid var(--border);border-left:2px solid var(--border-strong);padding:12px 14px}
.kpi.acc{border-left-color:var(--accent)}.kpi.bad{border-left-color:var(--err)}.kpi.good{border-left-color:var(--ok)}
.kpi .k{font-size:10px;font-weight:700;letter-spacing:0.7px;color:var(--text-muted);text-transform:uppercase}
.kpi .v{font-size:24px;font-weight:800;color:var(--paper);margin-top:4px;font-family:"JetBrains Mono","Cascadia Mono","Consolas",monospace}
.kpi .s{font-size:10px;color:var(--text-dim);margin-top:2px}
table{width:100%;border-collapse:collapse;font-size:12px}
th,td{text-align:left;padding:7px 8px;border-bottom:1px solid var(--border);vertical-align:top}
th{font-size:10px;font-weight:700;letter-spacing:0.6px;color:var(--text-muted);text-transform:uppercase;background:var(--bg-void);font-family:"JetBrains Mono","Cascadia Mono","Consolas",monospace}
tr.click-row{cursor:pointer}
tr.click-row:hover td{background:var(--bg-elevated)}
tr.detail-row td{background:var(--bg-void);padding:10px 12px}
pre{margin:8px 0 0;background:var(--bg-void);border:1px solid var(--border);padding:10px;overflow-x:auto;font-size:11px;color:#d4d4dc;max-height:280px;white-space:pre-wrap;word-break:break-word;font-family:"JetBrains Mono","Cascadia Mono","Consolas",monospace}
.badge{display:inline-block;padding:1px 6px;border:1px solid var(--border-strong);background:var(--bg-elevated);font-size:10px;font-weight:700;letter-spacing:0.5px;text-transform:uppercase;font-family:"JetBrains Mono","Cascadia Mono","Consolas",monospace}
.b-ok{border-color:#1e5b34;background:#0e2517;color:#86efac}
.b-err{border-color:#6b2121;background:#261214;color:#fca5a5}
.b-warn{border-color:#6b4b12;background:#261c0b;color:#fcd34d}
.b-info{border-color:#1d4f6b;background:#0f202c;color:#7dd3fc}
.b-acc{border-color:#6b5f08;background:var(--accent-dim);color:var(--accent)}
.bar-wrap{width:96px;height:6px;background:var(--bg-void);border:1px solid var(--border);display:inline-block;vertical-align:middle;margin-right:6px}
.bar-fill{height:100%;background:var(--ok)}
.bar-fill.warn{background:var(--warn)}.bar-fill.err{background:var(--err)}
.search{background:var(--bg-void);border:1px solid var(--border-strong);border-radius:0;color:var(--text);padding:5px 9px;font-size:11px;min-width:200px;outline:none}
.search:focus{border-color:var(--accent)}
.chip-row{display:flex;flex-wrap:wrap;gap:6px;margin:6px 0 10px}
.chip{padding:3px 8px;border:1px solid var(--border);background:var(--bg-void);font-size:11px;color:var(--text);font-family:"JetBrains Mono","Cascadia Mono","Consolas",monospace}
.chart{display:flex;align-items:flex-end;gap:4px;height:86px;padding:8px;background:var(--bg-void);border:1px solid var(--border);overflow-x:auto}
.col{flex:1;min-width:24px;display:flex;flex-direction:column;align-items:center;justify-content:flex-end;height:100%}
.col .b{width:100%;max-width:28px;background:var(--accent);min-height:2px}
.col .n{font-size:9px;color:var(--text-muted);margin-bottom:2px;font-family:"JetBrains Mono","Cascadia Mono","Consolas",monospace}
.col .d{font-size:9px;color:var(--text-dim);margin-top:3px;font-family:"JetBrains Mono","Cascadia Mono","Consolas",monospace}
.crash-item{border-bottom:1px solid var(--border);padding:9px 0}
.crash-item:last-child{border-bottom:0}
.crash-head{display:flex;flex-wrap:wrap;gap:8px;align-items:center;justify-content:space-between;cursor:pointer}
.crash-actions{display:flex;gap:6px}
.muted{color:var(--text-muted)}
.dim{color:var(--text-dim)}
</style></head><body><div class="wrap">
<div class="topbar">
  <div>
    <div class="brand-kicker mono">OPENGACHA // PRIVATE DIAGNOSTICS</div>
    <h1>TELEMETRY CONSOLE</h1>
    <div class="meta mono" id="meta">Initializing...</div>
  </div>
  <div class="controls">
    <div class="grp" id="winGrp">
      <button type="button" data-days="7">7D</button>
      <button type="button" data-days="14" class="active">14D</button>
      <button type="button" data-days="30">30D</button>
    </div>
    <div class="grp" id="gameGrp">
      <button type="button" data-game="all" class="active">ALL GAMES</button>
      <button type="button" data-game="zzz">ZZZ</button>
      <button type="button" data-game="hsr">HSR</button>
    </div>
    <div class="grp" id="osGrp">
      <button type="button" data-os="all" class="active">ALL OS</button>
      <button type="button" data-os="windows">WIN</button>
      <button type="button" data-os="linux">LINUX</button>
    </div>
    <button class="btn pri" id="btnRefresh" type="button">Refresh</button>
    <form method="POST" action="/admin/logout" style="margin:0"><button class="btn" type="submit">Log Out</button></form>
  </div>
</div>

<div class="kpi-grid" id="cards"></div>

<div class="panel">
  <div class="sec mono"><span>02 // FAILURE PATTERN SUMMARY</span><span class="dim" id="patMeta"></span></div>
  <table id="patTbl"><thead><tr><th>Hits</th><th>Games</th><th>Normalized Error Pattern</th><th>Last Seen</th></tr></thead><tbody></tbody></table>
</div>

<div class="panel">
  <div class="sec mono"><span>03 // EXPORTS BY GAME &amp; CATEGORY</span><span class="dim" id="catMeta"></span></div>
  <table id="expTbl"><thead><tr><th>Game</th><th>Category</th><th>Total</th><th>Success Rate</th><th>Failed</th><th>Avg</th><th>p95</th></tr></thead><tbody></tbody></table>
</div>

<div class="panel">
  <div class="sec mono">
    <span>04 // RECENT FAILED EXPORTS</span>
    <input class="search mono" id="failSearch" type="search" placeholder="Filter item, error, engine..." />
  </div>
  <table id="failTbl"><thead><tr><th>Time (UTC)</th><th>Game</th><th>Item</th><th>Category</th><th>Engine / Src</th><th>Ver / OS</th><th>Dur</th><th>Error Summary</th></tr></thead><tbody></tbody></table>
</div>

<div class="panel">
  <div class="sec mono">
    <span>05 // AUTOMATIC CRASH &amp; ERROR REPORTS</span>
    <div class="controls">
      <input class="search mono" id="crashSearch" type="search" placeholder="Search title, trace, breadcrumb..." />
      <button class="btn" id="btnToggleResolved" type="button">Show Resolved</button>
    </div>
  </div>
  <div id="crashes"></div>
</div>

<div class="panel">
  <div class="sec mono"><span>06 // PLATFORM, VERSION &amp; DAILY ACTIVITY</span></div>
  <div class="muted mono" style="font-size:10px;margin-bottom:4px">OS SPLIT</div>
  <div class="chip-row" id="osChips"></div>
  <div class="muted mono" style="font-size:10px;margin-bottom:4px">APP VERSIONS</div>
  <div class="chip-row" id="verChips"></div>
  <div class="muted mono" style="font-size:10px;margin-bottom:4px">DAILY ACTIVE PINGS</div>
  <div class="chart" id="dailyChart"></div>
</div>

<div class="panel">
  <div class="sec mono">
    <span>07 // TRUSTED MACHINES (PERMANENT SESSIONS)</span>
    <button class="btn danger" id="btnRevokeOthers" type="button">Revoke All Others</button>
  </div>
  <table id="sessTbl"><thead><tr><th>Machine</th><th>Status</th><th>Token</th><th>Last Used (UTC)</th><th>Created (UTC)</th><th>Action</th></tr></thead><tbody></tbody></table>
</div>
</div>
<script>
const esc=s=>String(s==null?"":s).replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const fmtMs=ms=>ms>=1000?(ms/1000).toFixed(2)+"s":(ms||0)+"ms";
const fmtTs=sec=>{if(!sec)return"-";return new Date(Number(sec)*1000).toISOString().replace("T"," ").slice(0,19);};
const NL=String.fromCharCode(10);
let DATA=null;
let state={days:14,game:"all",os:"all",showResolved:false,failQ:"",crashQ:"",openFailId:null,openCrashKeys:{}};

async function postJson(url,body){
  const r=await fetch(url,{method:"POST",credentials:"same-origin",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
  if(r.status===401){location.reload();return null;}
  if(!r.ok)throw new Error("HTTP "+r.status);
  return r.json();
}
function matchGame(g){return state.game==="all"||(String(g||"zzz").toLowerCase()===state.game);}
function matchOs(o){return state.os==="all"||(String(o||"other").toLowerCase()===state.os);}
function copyText(txt,btn){
  if(navigator.clipboard&&navigator.clipboard.writeText){
    navigator.clipboard.writeText(txt).then(()=>{if(btn){const old=btn.textContent;btn.textContent="COPIED";setTimeout(()=>btn.textContent=old,1200);}});
  }
}
function renderAll(){
  if(!DATA)return;
  const d=DATA;
  const crashesAll=(d.crashes||[]).filter(c=>matchOs(c.os));
  const openCrashes=crashesAll.filter(c=>!c.resolved).length;
  const failsAll=(d.recent_failures||[]).filter(f=>matchGame(f.game)&&matchOs(f.os));
  const catsAll=(d.exports_by_category||[]).filter(c=>matchGame(c.game));
  const totDone=catsAll.reduce((a,b)=>a+(b.done||0),0);
  const totFail=catsAll.reduce((a,b)=>a+(b.failed||0),0);
  const totExp=catsAll.reduce((a,b)=>a+(b.total||0),0);
  const succPct=(totDone+totFail)?((totDone/(totDone+totFail))*100).toFixed(1):"100.0";

  document.getElementById("meta").textContent="UTC "+d.day+" // WINDOW "+d.window_days+"D // FILTER "+(state.game.toUpperCase())+" / "+(state.os.toUpperCase());
  document.getElementById("cards").innerHTML=[
    ["Active Today",d.dau_today,"Unique daily hashes","acc"],
    ["User-Days ("+d.window_days+"d)",d.user_days_window,"30d total: "+d.user_days_30d,""],
    ["Export Success",succPct+"%",totDone+" ok / "+totExp+" total",Number(succPct)<70?"bad":"good"],
    ["Failed Exports",totFail,"Visible rows: "+failsAll.length,totFail>0?"bad":"good"],
    ["Open Crash Groups",openCrashes,"Total tracked: "+crashesAll.length,openCrashes>0?"bad":"good"],
    ["Trusted Machines",(d.sessions||[]).length,"Permanent auth cookies","acc"]
  ].map(([k,v,s,cls])=>'<div class="kpi '+cls+'"><div class="k mono">'+esc(k)+'</div><div class="v">'+esc(v)+'</div><div class="s mono">'+esc(s)+'</div></div>').join("");

  const pats=(d.top_failure_reasons||[]).filter(p=>state.game==="all"||(p.games||[]).includes(state.game));
  document.getElementById("patMeta").textContent=pats.length+" pattern(s)";
  document.querySelector("#patTbl tbody").innerHTML=pats.map(p=>
    '<tr><td><span class="badge b-err">x'+p.count+'</span></td><td>'+esc((p.games||[]).join(", ").toUpperCase())+'</td><td class="mono">'+esc(p.reason)+'</td><td class="muted mono">'+esc(fmtTs(p.last_seen))+'</td></tr>'
  ).join("")||'<tr><td colspan="4" class="muted mono">No failure patterns in selected window.</td></tr>';

  document.getElementById("catMeta").textContent=catsAll.length+" bucket(s)";
  document.querySelector("#expTbl tbody").innerHTML=catsAll.map(x=>{
    const barCls=x.success_pct<50?"err":(x.success_pct<85?"warn":"");
    return '<tr><td><span class="badge b-info">'+esc((x.game||"zzz").toUpperCase())+'</span></td><td><b>'+esc(x.category)+'</b></td><td class="mono">'+x.total+'</td><td class="mono"><span class="bar-wrap"><span class="bar-fill '+barCls+'" style="display:block;width:'+Math.max(2,x.success_pct)+'%"></span></span>'+x.success_pct+'%</td><td class="mono" style="color:'+(x.failed>0?"#fca5a5":"#8f8f99")+'">'+x.failed+'</td><td class="mono">'+fmtMs(x.avg_ms)+'</td><td class="mono">'+fmtMs(x.p95_ms)+'</td></tr>';
  }).join("")||'<tr><td colspan="7" class="muted mono">No export events recorded in this window.</td></tr>';

  const fq=state.failQ.trim().toLowerCase();
  const fails=failsAll.filter(f=>{
    if(!fq)return true;
    const blob=(f.item_name||"")+" "+(f.category||"")+" "+(f.error_code||"")+" "+(f.engine||"")+" "+(f.source_kind||"")+" "+(f.log_tail||"");
    return blob.toLowerCase().includes(fq);
  });
  let fHtml="";
  for(const f of fails){
    const open=state.openFailId===f.id;
    const eng=(f.engine||"-")+(f.source_kind?" / "+f.source_kind:"");
    fHtml+='<tr class="click-row" data-fail-id="'+f.id+'">'
      +'<td class="mono muted">'+esc(fmtTs(f.created_at))+'</td>'
      +'<td><span class="badge b-info">'+esc((f.game||"zzz").toUpperCase())+'</span></td>'
      +'<td><b>'+esc(f.item_name||"(legacy client)")+'</b></td>'
      +'<td class="mono">'+esc(f.category)+'</td>'
      +'<td class="mono muted">'+esc(eng)+'</td>'
      +'<td class="mono muted">v'+esc(f.version||"?")+' / '+esc(f.os)+'</td>'
      +'<td class="mono">'+fmtMs(f.duration_ms)+'</td>'
      +'<td class="mono" style="color:#fca5a5">'+esc(f.error_code||"(no error text)")+'</td>'
      +'</tr>';
    if(open){
      const tail=f.log_tail||"(No log_tail uploaded — client may be older than v2.4.0. Check section 05 for the linked crash report.)";
      fHtml+='<tr class="detail-row"><td colspan="8"><div style="display:flex;justify-content:space-between;align-items:center"><span class="mono muted">EXPORT LOG TAIL // ID #'+f.id+'</span><button type="button" class="btn copy-fail-btn" data-fail-id="'+f.id+'">Copy Debug Info</button></div><pre>'+esc(tail)+'</pre></td></tr>';
    }
  }
  document.querySelector("#failTbl tbody").innerHTML=fHtml||'<tr><td colspan="8" class="muted mono">Zero failed exports match the current filter.</td></tr>';

  const cq=state.crashQ.trim().toLowerCase();
  const crashes=crashesAll.filter(c=>{
    if(!state.showResolved&&c.resolved)return false;
    if(!cq)return true;
    const blob=(c.title||"")+" "+(c.message||"")+" "+(c.traceback||"")+" "+(c.breadcrumbs||"")+" "+(c.context||"");
    return blob.toLowerCase().includes(cq);
  });
  document.getElementById("btnToggleResolved").textContent=state.showResolved?"Hide Resolved":"Show Resolved";
  document.getElementById("crashes").innerHTML=crashes.map(c=>{
    const key=c.fingerprint+"::"+c.version;
    const open=!!state.openCrashKeys[key];
    const stCls=c.resolved?"b-ok":"b-err";
    const stLbl=c.resolved?"Resolved":"Open";
    const btnLbl=c.resolved?"Reopen":"Resolve";
    const nextVal=c.resolved?0:1;
    let body="";
    if(open){
      let bcTxt=c.breadcrumbs||"[]";
      try{bcTxt=JSON.parse(bcTxt).join(NL);}catch{}
      body='<div style="margin-top:8px"><div class="mono muted" style="font-size:11px">'+esc(c.message)+'</div>'
        +'<pre>'+esc(c.traceback||"(no traceback)")+NL+NL+"--- BREADCRUMBS ---"+NL+esc(bcTxt)+'</pre></div>';
    }
    return '<div class="crash-item">'
      +'<div class="crash-head" data-crash-key="'+esc(key)+'">'
      +'<div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center">'
      +'<span class="badge '+stCls+'">'+stLbl+'</span>'
      +'<span class="badge b-warn">x'+c.count+'</span>'
      +'<b>'+esc(c.title)+'</b>'
      +'<span class="mono muted">v'+esc(c.version)+' | '+esc(c.os)+' | '+esc(c.context)+' | '+esc(fmtTs(c.last_seen_at))+'</span>'
      +'</div>'
      +'<div class="crash-actions">'
      +'<button type="button" class="btn copy-crash-btn" data-fp="'+esc(c.fingerprint)+'" data-ver="'+esc(c.version)+'">Copy</button>'
      +'<button type="button" class="btn res-btn" data-fp="'+esc(c.fingerprint)+'" data-ver="'+esc(c.version)+'" data-next="'+nextVal+'">'+btnLbl+'</button>'
      +'<button type="button" class="btn danger del-crash-btn" data-fp="'+esc(c.fingerprint)+'" data-ver="'+esc(c.version)+'">Delete</button>'
      +'</div></div>'+body+'</div>';
  }).join("")||'<div class="muted mono">No crash reports match the current filter.</div>';

  document.getElementById("osChips").innerHTML=(d.os_window||[]).map(x=>'<span class="chip">'+esc(x.os.toUpperCase())+': <b>'+x.cnt+'</b></span>').join("")||'<span class="muted mono">none</span>';
  document.getElementById("verChips").innerHTML=(d.versions_window||[]).map(x=>'<span class="chip">v'+esc(x.version||"?")+': <b>'+x.cnt+'</b></span>').join("")||'<span class="muted mono">none</span>';
  const series=d.daily_series||[];
  const maxCnt=Math.max(1,...series.map(x=>Number(x.cnt||0)));
  document.getElementById("dailyChart").innerHTML=series.map(x=>{
    const h=Math.max(4,Math.round((Number(x.cnt||0)/maxCnt)*54));
    return '<div class="col"><span class="n">'+x.cnt+'</span><div class="b" style="height:'+h+'px"></div><span class="d">'+esc(String(x.day||"").slice(5))+'</span></div>';
  }).join("")||'<span class="muted mono">No pings recorded in this window.</span>';

  document.querySelector("#sessTbl tbody").innerHTML=(d.sessions||[]).map(s=>
    '<tr><td><b>'+esc(s.label)+'</b><div class="dim mono" style="font-size:10px">'+esc(s.user_agent)+'</div></td>'
    +'<td>'+(s.is_current?'<span class="badge b-acc">Current</span>':'<span class="badge b-ok">Active</span>')+'</td>'
    +'<td class="mono muted">'+esc(s.token_hash_prefix)+'...</td>'
    +'<td class="mono muted">'+esc(fmtTs(s.last_used_at))+'</td>'
    +'<td class="mono muted">'+esc(fmtTs(s.created_at))+'</td>'
    +'<td><button type="button" class="btn danger rev-btn" data-hash="'+esc(s.token_hash)+'">'+(s.is_current?"Sign Out":"Revoke")+'</button></td></tr>'
  ).join("")||'<tr><td colspan="6" class="muted mono">No persistent browser sessions active (Bearer token mode or signed out).</td></tr>';
}

async function loadData(){
  try{
    const r=await fetch("/admin/api/overview?days="+state.days,{credentials:"same-origin"});
    if(r.status===401){location.reload();return;}
    if(!r.ok)throw new Error("HTTP "+r.status);
    DATA=await r.json();
    renderAll();
  }catch(err){
    document.getElementById("meta").textContent="FAILED TO LOAD: "+err.message;
  }
}

document.getElementById("winGrp").addEventListener("click",e=>{
  const b=e.target.closest("button");if(!b)return;
  state.days=Number(b.dataset.days||14);
  for(const x of b.parentElement.children)x.classList.toggle("active",x===b);
  loadData();
});
document.getElementById("gameGrp").addEventListener("click",e=>{
  const b=e.target.closest("button");if(!b)return;
  state.game=b.dataset.game||"all";
  for(const x of b.parentElement.children)x.classList.toggle("active",x===b);
  renderAll();
});
document.getElementById("osGrp").addEventListener("click",e=>{
  const b=e.target.closest("button");if(!b)return;
  state.os=b.dataset.os||"all";
  for(const x of b.parentElement.children)x.classList.toggle("active",x===b);
  renderAll();
});
document.getElementById("failSearch").addEventListener("input",e=>{state.failQ=e.target.value||"";renderAll();});
document.getElementById("crashSearch").addEventListener("input",e=>{state.crashQ=e.target.value||"";renderAll();});
document.getElementById("btnToggleResolved").addEventListener("click",()=>{state.showResolved=!state.showResolved;renderAll();});
document.getElementById("btnRefresh").addEventListener("click",loadData);
document.querySelector("#failTbl tbody").addEventListener("click",e=>{
  const cp=e.target.closest("button.copy-fail-btn");
  if(cp){
    const id=Number(cp.dataset.failId);
    const f=(DATA?.recent_failures||[]).find(x=>x.id===id);
    if(f){copyText("["+(f.game||"zzz").toUpperCase()+"] "+(f.item_name||"")+" ("+f.category+") v"+f.version+" "+f.os+NL+"Error: "+f.error_code+NL+"Engine: "+(f.engine||"-")+" / "+(f.source_kind||"-")+NL+"Duration: "+fmtMs(f.duration_ms)+NL+NL+(f.log_tail||""),cp);}
    return;
  }
  const row=e.target.closest("tr.click-row");
  if(!row)return;
  const id=Number(row.dataset.failId);
  state.openFailId=state.openFailId===id?null:id;
  renderAll();
});
document.getElementById("crashes").addEventListener("click",async e=>{
  const resBtn=e.target.closest("button.res-btn");
  if(resBtn){
    e.stopPropagation();
    await postJson("/admin/api/crashes/resolve",{fingerprint:resBtn.dataset.fp,version:resBtn.dataset.ver,resolved:Number(resBtn.dataset.next||"0")});
    return loadData();
  }
  const delBtn=e.target.closest("button.del-crash-btn");
  if(delBtn){
    e.stopPropagation();
    if(!confirm("Delete this crash group permanently?"))return;
    await postJson("/admin/api/crashes/delete",{fingerprint:delBtn.dataset.fp,version:delBtn.dataset.ver});
    return loadData();
  }
  const cpBtn=e.target.closest("button.copy-crash-btn");
  if(cpBtn){
    e.stopPropagation();
    const c=(DATA?.crashes||[]).find(x=>x.fingerprint===cpBtn.dataset.fp&&x.version===cpBtn.dataset.ver);
    if(c){const f=String.fromCharCode(96,96,96);copyText("### "+c.title+NL+"- Version: "+c.version+" | OS: "+c.os+" | Count: x"+c.count+NL+"- Message: "+c.message+NL+NL+f+NL+(c.traceback||"")+NL+f+NL+"Breadcrumbs: "+c.breadcrumbs,cpBtn);}
    return;
  }
  const head=e.target.closest(".crash-head");
  if(head){
    const k=head.dataset.crashKey;
    state.openCrashKeys[k]=!state.openCrashKeys[k];
    renderAll();
  }
});
document.querySelector("#sessTbl tbody").addEventListener("click",async e=>{
  const btn=e.target.closest("button.rev-btn");
  if(!btn)return;
  await postJson("/admin/api/sessions/revoke",{token_hash:btn.dataset.hash});
  return loadData();
});
document.getElementById("btnRevokeOthers").addEventListener("click",async()=>{
  if(!confirm("Revoke all other trusted machine sessions?"))return;
  await postJson("/admin/api/sessions/revoke",{others_only:true});
  return loadData();
});
loadData();
</script></body></html>`;
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const path = url.pathname;

    if (request.method === "GET" && path === "/health") {
      return jsonResponse({ ok: true, service: "opengacha-telemetry", version: "2.5.0" });
    }
    if (request.method === "POST" && path === "/ping") {
      return handlePing(request, env);
    }
    if (request.method === "POST" && path === "/telemetry/export") {
      return handleExportTelemetry(request, env);
    }
    if (request.method === "POST" && path === "/telemetry/crash") {
      return handleCrashTelemetry(request, env);
    }

    if (path === "/admin" || path.startsWith("/admin/")) {
      const auth = await isAdminAuthorized(request, url, env);
      if (!auth.configured) {
        return htmlResponse(
          "<h2>Admin dashboard locked</h2><p>Set <code>ADMIN_PASSWORD</code> via <code>npx wrangler secret put ADMIN_PASSWORD</code> first.</p>",
          503
        );
      }
      if (request.method === "POST" && path === "/admin/login") {
        let pw = "";
        let label = "";
        const ctype = request.headers.get("Content-Type") || "";
        if (ctype.includes("application/json")) {
          const j = await request.json().catch(() => ({}));
          pw = String(j?.password || "");
          label = String(j?.label || "");
        } else {
          const fd = await request.formData().catch(() => null);
          pw = fd ? String(fd.get("password") || "") : "";
          label = fd ? String(fd.get("label") || "") : "";
        }
        if (!(await constantTimeEqual(pw, env.ADMIN_PASSWORD))) {
          return htmlResponse(renderLoginHtml("Invalid password."), 401);
        }
        const sess = await createTrustedSession(request, url, env, label);
        const hdrs = new Headers({ Location: "/admin" });
        hdrs.append("Set-Cookie", sess.cookie);
        hdrs.append("Set-Cookie", `${LEGACY_COOKIE_NAME}=; HttpOnly; SameSite=Lax; Path=/admin; Max-Age=0`);
        return new Response(null, { status: 303, headers: hdrs });
      }
      if (request.method === "POST" && path === "/admin/logout") {
        if (auth.tokenHash) {
          await env.DB.prepare("DELETE FROM admin_sessions WHERE token_hash = ?")
            .bind(auth.tokenHash)
            .run();
        }
        const hdrs = new Headers({ Location: "/admin" });
        for (const c of clearSessionCookies(url)) {
          hdrs.append("Set-Cookie", c);
        }
        return new Response(null, { status: 303, headers: hdrs });
      }
      const extraHdr = auth.refreshCookie ? { "Set-Cookie": auth.refreshCookie } : {};
      if (request.method === "GET" && path === "/admin") {
        return htmlResponse(auth.authorized ? renderDashboardHtml() : renderLoginHtml(), 200, auth.authorized ? extraHdr : {});
      }
      if (!auth.authorized) {
        return jsonResponse({ ok: false, error: "Unauthorized" }, 401);
      }
      if (request.method === "GET" && path === "/admin/api/overview") {
        return jsonResponse(await handleAdminOverview(env, url, auth.tokenHash), 200, extraHdr);
      }
      if (request.method === "POST" && path === "/admin/api/crashes/resolve") {
        const body = await request.json().catch(() => ({}));
        const fp = String(body?.fingerprint || "");
        const ver = String(body?.version || "");
        const resolved = body?.resolved ? 1 : 0;
        if (!fp || !ver) return jsonResponse({ ok: false, error: "Missing fingerprint or version" }, 400, extraHdr);
        await env.DB.prepare("UPDATE crash_reports SET resolved = ? WHERE fingerprint = ? AND version = ?")
          .bind(resolved, fp, ver)
          .run();
        return jsonResponse({ ok: true }, 200, extraHdr);
      }
      if (request.method === "POST" && path === "/admin/api/crashes/delete") {
        const body = await request.json().catch(() => ({}));
        const fp = String(body?.fingerprint || "");
        const ver = String(body?.version || "");
        if (!fp || !ver) return jsonResponse({ ok: false, error: "Missing fingerprint or version" }, 400, extraHdr);
        await env.DB.prepare("DELETE FROM crash_reports WHERE fingerprint = ? AND version = ?")
          .bind(fp, ver)
          .run();
        return jsonResponse({ ok: true }, 200, extraHdr);
      }
      if (request.method === "POST" && path === "/admin/api/sessions/revoke") {
        const body = await request.json().catch(() => ({}));
        if (body?.all) {
          await env.DB.prepare("DELETE FROM admin_sessions").run();
          return jsonResponse({ ok: true }, 200);
        }
        if (body?.others_only) {
          if (auth.tokenHash) {
            await env.DB.prepare("DELETE FROM admin_sessions WHERE token_hash != ?")
              .bind(auth.tokenHash)
              .run();
          }
          return jsonResponse({ ok: true }, 200, extraHdr);
        }
        const th = String(body?.token_hash || "");
        if (!th) return jsonResponse({ ok: false, error: "Missing token_hash" }, 400, extraHdr);
        await env.DB.prepare("DELETE FROM admin_sessions WHERE token_hash = ?").bind(th).run();
        return jsonResponse({ ok: true }, 200, th === auth.tokenHash ? {} : extraHdr);
      }
    }

    return jsonResponse({ ok: false, error: "Not found" }, 404);
  },

  async scheduled(_event, env) {
    const pruneDay = utcDaysAgoString(30);
    const pruneEpoch = Math.floor(Date.now() / 1000) - 30 * 86400;
    await env.DB.batch([
      env.DB.prepare("DELETE FROM daily_pings WHERE day < ?").bind(pruneDay),
      env.DB.prepare("DELETE FROM export_events WHERE day < ?").bind(pruneDay),
      env.DB.prepare("DELETE FROM rate_limits WHERE day < ?").bind(pruneDay),
      env.DB.prepare("DELETE FROM crash_reports WHERE resolved = 1 AND last_seen_at < ?").bind(pruneEpoch),
    ]);
  },
};
