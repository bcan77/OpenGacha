const VALID_CLIENT_ID_RE = /^[0-9a-f]{16,64}$/i;
const ALLOWED_OS = new Set(["windows", "linux", "macos", "other"]);
const ALLOWED_STATUS = new Set(["done", "failed", "cancelled"]);
const MAX_DAILY_EVENTS_PER_CLIENT = 250;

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

async function hmacHex(secret, message) {
  const key = await crypto.subtle.importKey(
    "raw",
    new TextEncoder().encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"]
  );
  const sig = new Uint8Array(await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(message)));
  return Array.from(sig, (b) => b.toString(16).padStart(2, "0")).join("");
}

function cookieSecret(env) {
  return `${env.ADMIN_PASSWORD || ""}::${env.SERVER_SALT || "oz-admin-session"}`;
}

async function createSessionCookie(requestUrl, env) {
  const exp = Math.floor(Date.now() / 1000) + 86400;
  const sig = await hmacHex(cookieSecret(env), String(exp));
  const secure = requestUrl.protocol === "https:" ? "; Secure" : "";
  return `oz_admin=${exp}.${sig}; HttpOnly; SameSite=Lax; Path=/admin; Max-Age=86400${secure}`;
}

async function verifySessionCookie(request, env) {
  const hdr = request.headers.get("Cookie") || "";
  const m = hdr.match(/(?:^|;\s*)oz_admin=(\d+)\.([0-9a-f]{64})/);
  if (!m) return false;
  const exp = Number(m[1]);
  if (!Number.isFinite(exp) || exp <= Math.floor(Date.now() / 1000)) return false;
  const expected = await hmacHex(cookieSecret(env), m[1]);
  return constantTimeEqual(m[2], expected);
}

async function isAdminAuthorized(request, env) {
  const adminPw = String(env.ADMIN_PASSWORD || "").trim();
  if (!adminPw) return { configured: false, authorized: false };
  const authHdr = request.headers.get("Authorization") || "";
  if (authHdr.startsWith("Bearer ")) {
    const ok = await constantTimeEqual(authHdr.slice(7).trim(), adminPw);
    return { configured: true, authorized: ok };
  }
  return { configured: true, authorized: await verifySessionCookie(request, env) };
}

function jsonResponse(payload, status = 200, extraHeaders = {}) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      ...extraHeaders,
    },
  });
}

function htmlResponse(html, status = 200, extraHeaders = {}) {
  return new Response(html, {
    status,
    headers: {
      "Content-Type": "text/html; charset=utf-8",
      "Cache-Control": "no-store",
      "X-Frame-Options": "DENY",
      "X-Content-Type-Options": "nosniff",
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

function normalizeText(val, maxLen) {
  return String(val || "").slice(0, maxLen);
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

  const category = normalizeText(body?.category || "general", 48).replace(/[^A-Za-z0-9_.-]/g, "") || "general";
  const rawStatus = String(body?.status || "done").trim().toLowerCase();
  const status = ALLOWED_STATUS.has(rawStatus) ? rawStatus : "done";
  const durationMs = Math.max(0, Math.min(86_400_000, Math.floor(Number(body?.duration_ms) || 0)));
  const itemCount = Math.max(1, Math.min(10_000, Math.floor(Number(body?.item_count) || 1)));
  const errorCode = normalizeText(body?.error_code, 500);
  const nowEpoch = Math.floor(Date.now() / 1000);

  await recordDailySession(env, day, clientHash, osName, appVersion, nowEpoch);
  await env.DB.prepare(
    "INSERT INTO export_events (day, client_hash, os, version, category, status, duration_ms, item_count, error_code, created_at) " +
      "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
  )
    .bind(day, clientHash, osName, appVersion, category, status, durationMs, itemCount, errorCode, nowEpoch)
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
  const traceback = normalizeText(body?.traceback, 12000);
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

async function handleAdminOverview(env) {
  const day = utcDayString();
  const cut7 = utcDaysAgoString(6);
  const cut30 = utcDaysAgoString(29);

  const [todayRow, weekRow, monthRow, dailyRows, osRows, verRows, expRows, failRows, crashRows] = await Promise.all([
    env.DB.prepare("SELECT COUNT(*) AS cnt FROM daily_pings WHERE day = ?").bind(day).first(),
    env.DB.prepare("SELECT COUNT(*) AS cnt FROM daily_pings WHERE day >= ?").bind(cut7).first(),
    env.DB.prepare("SELECT COUNT(*) AS cnt FROM daily_pings WHERE day >= ?").bind(cut30).first(),
    env.DB.prepare("SELECT day, COUNT(*) AS cnt FROM daily_pings WHERE day >= ? GROUP BY day ORDER BY day DESC LIMIT 14").bind(cut30).all(),
    env.DB.prepare("SELECT os, COUNT(*) AS cnt FROM daily_pings WHERE day >= ? GROUP BY os ORDER BY cnt DESC").bind(cut7).all(),
    env.DB.prepare("SELECT version, COUNT(*) AS cnt FROM daily_pings WHERE day >= ? GROUP BY version ORDER BY cnt DESC LIMIT 10").bind(cut7).all(),
    env.DB.prepare("SELECT category, status, duration_ms FROM export_events WHERE day >= ?").bind(cut7).all(),
    env.DB.prepare("SELECT day, category, version, os, duration_ms, error_code, created_at FROM export_events WHERE day >= ? AND status = 'failed' ORDER BY created_at DESC LIMIT 20").bind(cut7).all(),
    env.DB.prepare("SELECT fingerprint, version, context, title, message, traceback, breadcrumbs, os, count, resolved, first_seen_at, last_seen_at FROM crash_reports ORDER BY resolved ASC, last_seen_at DESC LIMIT 60").all(),
  ]);

  const byCat = {};
  for (const r of expRows?.results || []) {
    const c = r.category || "general";
    if (!byCat[c]) byCat[c] = { category: c, total: 0, done: 0, failed: 0, cancelled: 0, durations: [] };
    const slot = byCat[c];
    slot.total += 1;
    if (r.status === "done") slot.done += 1;
    else if (r.status === "failed") slot.failed += 1;
    else slot.cancelled += 1;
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

  return jsonResponse({
    day,
    dau_today: Number(todayRow?.cnt || 0),
    user_days_7d: Number(weekRow?.cnt || 0),
    user_days_30d: Number(monthRow?.cnt || 0),
    daily_series: dailyRows?.results || [],
    os_7d: osRows?.results || [],
    versions_7d: verRows?.results || [],
    exports_by_category: exportsByCategory,
    recent_failures: failRows?.results || [],
    crashes: crashRows?.results || [],
  });
}

function renderLoginHtml(errMsg = "") {
  return `<!doctype html><html><head><meta charset="utf-8"><title>OpenZenless Telemetry Admin</title>
<style>body{margin:0;font-family:system-ui,sans-serif;background:#0b0f19;color:#e2e8f0;display:grid;place-items:center;min-height:100vh}
.card{width:340px;background:#111827;border:1px solid #243045;border-radius:12px;padding:24px;box-shadow:0 20px 50px #0008}
h1{margin:0 0 6px;font-size:18px;color:#f59e0b}p{margin:0 0 16px;font-size:12px;color:#94a3b8}
input{width:100%;box-sizing:border-box;padding:10px 12px;border-radius:8px;border:1px solid #334155;background:#0f172a;color:#f8fafc;margin-bottom:12px}
button{width:100%;padding:10px;border-radius:8px;border:0;background:#f59e0b;color:#111827;font-weight:700;cursor:pointer}
.err{color:#fca5a5;font-size:12px;margin-bottom:10px}</style></head>
<body><form class="card" method="POST" action="/admin/login"><h1>OpenZenless Admin</h1><p>Private telemetry &amp; crash dashboard</p>${errMsg ? `<div class="err">${errMsg}</div>` : ""}<input type="password" name="password" placeholder="Admin password" autofocus required /><button type="submit">Sign In</button></form></body></html>`;
}

function renderDashboardHtml() {
  return `<!doctype html><html><head><meta charset="utf-8"><title>OpenZenless Telemetry Admin</title>
<style>
body{margin:0;font-family:system-ui,sans-serif;background:#0b0f19;color:#e2e8f0;padding:24px}
.wrap{max-width:1200px;margin:0 auto}.top{display:flex;justify-content:space-between;align-items:center;margin-bottom:20px}
h1{margin:0;font-size:20px;color:#f59e0b}.muted{color:#94a3b8;font-size:12px}
.btns{display:flex;gap:8px}button{padding:7px 12px;border-radius:7px;border:1px solid #334155;background:#1e293b;color:#e2e8f0;cursor:pointer}
button.pri{background:#f59e0b;color:#111827;border-color:#f59e0b;font-weight:700}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px;margin-bottom:20px}
.card{background:#111827;border:1px solid #1f2a3c;border-radius:10px;padding:14px}.k{font-size:11px;color:#94a3b8;text-transform:uppercase}.v{font-size:24px;font-weight:700;margin-top:4px;color:#f8fafc}
.panel{background:#111827;border:1px solid #1f2a3c;border-radius:10px;padding:16px;margin-bottom:18px}
table{width:100%;border-collapse:collapse;font-size:13px}th,td{text-align:left;padding:8px;border-bottom:1px solid #1f293b}th{color:#94a3b8;font-size:11px;text-transform:uppercase}
pre{background:#090d16;padding:10px;border-radius:6px;overflow-x:auto;font-size:11px;color:#cbd5e1;max-height:260px}
.pill{display:inline-block;padding:2px 8px;border-radius:999px;font-size:11px;font-weight:600;background:#1e293b}
.open{background:#3b1820;color:#fca5a5}.res{background:#123020;color:#86efac}
</style></head><body><div class="wrap">
<div class="top"><div><h1>OpenZenless Private Telemetry</h1><div class="muted" id="meta">Loading...</div></div>
<div class="btns"><button class="pri" id="btnRefresh" type="button">Refresh</button><form method="POST" action="/admin/logout" style="margin:0"><button type="submit">Log Out</button></form></div></div>
<div class="grid" id="cards"></div>
<div class="panel"><h3>Exports by Category (Last 7 Days)</h3><table id="expTbl"><thead><tr><th>Category</th><th>Total</th><th>Success %</th><th>Failed</th><th>Avg</th><th>p95</th></tr></thead><tbody></tbody></table></div>
<div class="panel"><h3>OS, Version &amp; Daily Activity</h3><div id="split" class="muted"></div></div>
<div class="panel"><h3>Automatic Crash &amp; Error Reports</h3><div id="crashes"></div></div>
<div class="panel"><h3>Recent Failed Exports</h3><table id="failTbl"><thead><tr><th>Day</th><th>Category</th><th>Version</th><th>OS</th><th>Duration</th><th>Error</th></tr></thead><tbody></tbody></table></div>
</div><script>
const esc=s=>String(s??"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const fmtMs=ms=>ms>=1000?(ms/1000).toFixed(2)+"s":ms+"ms";
const NL=String.fromCharCode(10,10);
async function resolveCrash(fp,ver,resolved){
  try{
    const r=await fetch("/admin/api/crashes/resolve",{
      method:"POST",
      credentials:"same-origin",
      headers:{"Content-Type":"application/json"},
      body:JSON.stringify({fingerprint:fp,version:ver,resolved})
    });
    if(r.status===401){location.reload();return;}
    if(!r.ok)throw new Error("HTTP "+r.status);
    await loadData();
  }catch(err){
    document.getElementById("meta").textContent="Failed to update crash state: "+err.message;
  }
}
async function loadData(){
  try{
    const r=await fetch("/admin/api/overview",{credentials:"same-origin"});
    if(r.status===401){location.reload();return;}
    if(!r.ok)throw new Error("HTTP "+r.status);
    const d=await r.json();
    const openCrashes=(d.crashes||[]).filter(c=>!c.resolved).length;
    document.getElementById("meta").textContent="UTC Day: "+d.day+" | Daily pings + export & crash telemetry";
    document.getElementById("cards").innerHTML=[
      ["Active Today",d.dau_today],["Active User-Days (7d)",d.user_days_7d],["Active User-Days (30d)",d.user_days_30d],
      ["Open Crash Groups",openCrashes],["Export Categories (7d)",(d.exports_by_category||[]).length]
    ].map(([k,v])=>'<div class="card"><div class="k">'+esc(k)+'</div><div class="v">'+esc(v)+'</div></div>').join("");
    document.querySelector("#expTbl tbody").innerHTML=(d.exports_by_category||[]).map(x=>
      '<tr><td><b>'+esc(x.category)+'</b></td><td>'+x.total+'</td><td>'+x.success_pct+'%</td><td>'+x.failed+'</td><td>'+fmtMs(x.avg_ms)+'</td><td>'+fmtMs(x.p95_ms)+'</td></tr>'
    ).join("")||'<tr><td colspan="6" class="muted">No export events recorded in last 7 days.</td></tr>';
    const osTxt=(d.os_7d||[]).map(x=>esc(x.os)+": "+x.cnt).join(" | ")||"none";
    const verTxt=(d.versions_7d||[]).map(x=>"v"+esc(x.version||"?")+": "+x.cnt).join(" | ")||"none";
    const dailyTxt=(d.daily_series||[]).map(x=>esc(x.day)+": "+x.cnt).join(" | ")||"none";
    document.getElementById("split").innerHTML="<b>OS (7d):</b> "+osTxt+"<br/><b>Versions (7d):</b> "+verTxt+"<br/><b>Daily Pings (14d):</b> "+dailyTxt;
    document.getElementById("crashes").innerHTML=(d.crashes||[]).map(c=>{
      const cls=c.resolved?"res":"open"; const lbl=c.resolved?"Resolved":"Open";
      const btnLbl=c.resolved?"Reopen":"Mark Resolved"; const nextVal=c.resolved?0:1;
      return '<details style="border-bottom:1px solid #1f293b;padding:8px 0"><summary style="cursor:pointer"><span class="pill '+cls+'">'+lbl+'</span> <b>'+esc(c.title)+'</b> <span class="muted">v'+esc(c.version)+' | '+esc(c.os)+' | x'+c.count+'</span> <button type="button" class="res-btn" data-fp="'+esc(c.fingerprint)+'" data-ver="'+esc(c.version)+'" data-next="'+nextVal+'" style="float:right">'+btnLbl+'</button></summary><div class="muted" style="margin:6px 0">'+esc(c.message)+'</div><pre>'+esc(c.traceback||"(no traceback)")+NL+"Breadcrumbs: "+esc(c.breadcrumbs)+'</pre></details>';
    }).join("")||'<div class="muted">Zero crash reports logged.</div>';
    document.querySelector("#failTbl tbody").innerHTML=(d.recent_failures||[]).map(f=>
      '<tr><td>'+esc(f.day)+'</td><td>'+esc(f.category)+'</td><td>'+esc(f.version)+'</td><td>'+esc(f.os)+'</td><td>'+fmtMs(f.duration_ms)+'</td><td>'+esc(f.error_code)+'</td></tr>'
    ).join("")||'<tr><td colspan="6" class="muted">Zero failed exports recorded.</td></tr>';
  }catch(err){
    document.getElementById("meta").textContent="Failed to load telemetry: "+err.message;
  }
}
document.getElementById("btnRefresh").addEventListener("click",loadData);
document.getElementById("crashes").addEventListener("click",e=>{
  const btn=e.target.closest&&e.target.closest("button.res-btn");
  if(!btn)return;
  e.preventDefault();
  e.stopPropagation();
  resolveCrash(btn.dataset.fp||"",btn.dataset.ver||"",Number(btn.dataset.next||"0"));
});
loadData();
</script></body></html>`;
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const path = url.pathname;

    if (request.method === "GET" && path === "/health") {
      return jsonResponse({ ok: true, service: "openzenless-telemetry" });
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
      const auth = await isAdminAuthorized(request, env);
      if (!auth.configured) {
        return htmlResponse(
          "<h2>Admin dashboard locked</h2><p>Set <code>ADMIN_PASSWORD</code> via <code>npx wrangler secret put ADMIN_PASSWORD</code> first.</p>",
          503
        );
      }
      if (request.method === "POST" && path === "/admin/login") {
        let pw = "";
        const ctype = request.headers.get("Content-Type") || "";
        if (ctype.includes("application/json")) {
          const j = await request.json().catch(() => ({}));
          pw = String(j?.password || "");
        } else {
          const fd = await request.formData().catch(() => null);
          pw = fd ? String(fd.get("password") || "") : "";
        }
        if (!(await constantTimeEqual(pw, env.ADMIN_PASSWORD))) {
          return htmlResponse(renderLoginHtml("Invalid password."), 401);
        }
        const cookie = await createSessionCookie(url, env);
        return new Response(null, { status: 303, headers: { Location: "/admin", "Set-Cookie": cookie } });
      }
      if (request.method === "POST" && path === "/admin/logout") {
        return new Response(null, {
          status: 303,
          headers: { Location: "/admin", "Set-Cookie": "oz_admin=; HttpOnly; Path=/admin; Max-Age=0" },
        });
      }
      if (request.method === "GET" && path === "/admin") {
        return htmlResponse(auth.authorized ? renderDashboardHtml() : renderLoginHtml());
      }
      if (!auth.authorized) {
        return jsonResponse({ ok: false, error: "Unauthorized" }, 401);
      }
      if (request.method === "GET" && path === "/admin/api/overview") {
        return handleAdminOverview(env);
      }
      if (request.method === "POST" && path === "/admin/api/crashes/resolve") {
        const body = await request.json().catch(() => ({}));
        const fp = String(body?.fingerprint || "");
        const ver = String(body?.version || "");
        const resolved = body?.resolved ? 1 : 0;
        if (!fp || !ver) return jsonResponse({ ok: false, error: "Missing fingerprint or version" }, 400);
        await env.DB.prepare("UPDATE crash_reports SET resolved = ? WHERE fingerprint = ? AND version = ?")
          .bind(resolved, fp, ver)
          .run();
        return jsonResponse({ ok: true });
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
