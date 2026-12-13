# OpenZenless Daily Active Users Worker (Cloudflare Workers + D1)

Privacy-preserving serverless counter powering OpenZenless's live **Daily Users** Shields.io README badge and anonymous once-per-UTC-day ping (`POST /ping`).

## Privacy Design

- **No IP logging, no usernames, no machine IDs, and no game paths.**
- Each OpenZenless client generates a local random UUID salt once and hashes it with the UTC date: `SHA-256("openzenless-dau:v1:" + YYYY-MM-DD + ":" + salt)`.
- Because the hash rotates every UTC day, active days cannot be correlated over time.
- The Worker re-hashes `(day, SERVER_SALT, client_id)` and stores `PRIMARY KEY (day, client_hash)` via `INSERT OR IGNORE`.
- Rows older than 30 days are automatically pruned by the daily cron trigger (`15 0 * * *`).

## Deploy to Cloudflare (Free Tier)

Requires `wrangler` (`npm i -g wrangler` or `npx wrangler`):

```bash
cd workers/dau-counter

# 1. Authenticate with Cloudflare
npx wrangler login

# 2. Create the D1 SQLite database
npx wrangler d1 create openzenless-dau
# Copy the returned database_id into wrangler.toml (replacing REPLACE_WITH_D1_DATABASE_ID)

# 3. Initialize the schema in D1
npx wrangler d1 execute openzenless-dau --remote --file=schema.sql

# 4. (Optional) Set a random server-side salt for double-hashing
npx wrangler secret put SERVER_SALT

# 5. Deploy the Worker
npx wrangler deploy
```

## Endpoints

| Method & Path | Description |
| :--- | :--- |
| `POST /ping` | Record 1 unique user for the current UTC day (`{ client_id, version, os }`) |
| `GET /badge.json` | Shields.io Endpoint v1 JSON (`{ schemaVersion: 1, label: "Daily Users", message, color }`) |
| `GET /stats` | Aggregate today's count, trailing 7-day user-days, and coarse OS breakdown |
| `GET /health` | Health check (`{ ok: true }`) |

If your deployed subdomain differs from `https://openzenless-dau.dau-counter.workers.dev`, update `DEFAULT_DAU_ENDPOINT` in `openzenless/config.py` and the badge URL in `README.md`.
