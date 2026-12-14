# OpenZenless Private Telemetry Worker (Cloudflare Workers + D1)

Serverless backend collecting **explicitly opted-in** OpenZenless diagnostics (`POST /ping`, `POST /telemetry/export`, `POST /telemetry/crash`) and rendering a **private, password-protected admin dashboard** (`GET /admin`). Public `/badge.json` and `/stats` routes are intentionally disabled so telemetry data is only visible to you.

## Setup & Secrets

```bash
cd workers/dau-counter

# 1. Apply schema updates to remote D1
npx wrangler d1 execute openzenless-dau --remote --yes --file=schema.sql

# 2. Set your private dashboard password (required before /admin unlocks)
npx wrangler secret put ADMIN_PASSWORD

# 3. Deploy updated Worker
npx wrangler deploy
```

## Private Endpoints

| Method & Path | Description |
| :--- | :--- |
| `GET /admin` | Password-protected admin UI showing DAU/WAU trends, export timings, failure rates & grouped crash tracebacks |
| `POST /telemetry/export` | Record category, status, duration, OS & version for opted-in exports |
| `POST /telemetry/crash` | Upsert sanitized crash/error reports deduplicated by `(fingerprint, version)` |
| `POST /ping` | Record 1 daily-rotated client hash (`PRIMARY KEY (day, client_hash)`) |
| `GET /health` | Health check (`{ ok: true }`) |
