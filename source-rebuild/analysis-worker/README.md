# Optional D1 result API

This Worker stores only compact match summaries and action-event labels. It does **not** accept video files, images, player crops, embeddings, or per-frame tracks. The local analysis CLI does not upload by default. Upload requires an explicit `--upload-to` option and a locally configured bearer-token secret.

The schema in `migrations/0001_match_analysis.sql` is additive (`CREATE TABLE IF NOT EXISTS` only). It does not touch the tutorial `Customers` table or notification tables. Keep it separate from the notification API code even if it shares the same D1 database.

## API

- `GET /health` — minimal service health response.
- `POST /api/analyses` — authenticated compact result write; maximum 256 KB and 50 event labels.
- `GET /api/analyses?limit=20` — authenticated latest summaries (limit 1–50).
- `GET /api/analyses/{uuid}` — authenticated summary plus ordered event labels.

All `/api/analyses` routes require `Authorization: Bearer <ANALYSIS_API_TOKEN>`. The token must be at least 32 characters and is configured as a Cloudflare Worker secret, never committed or embedded in the web app. CORS origins are allowlisted through `ALLOWED_ORIGINS`; CLI requests without an Origin header still require the token.

## Safe setup (not deployed by this repository)

1. Copy `wrangler.example.toml` to `wrangler.toml` (git-ignored) and use the exact existing D1 database ID from the `d1-get-started` Cloudflare configuration. Confirm the database name/ID in Cloudflare before continuing.
2. Review the origin allowlist and Worker routes.
3. Apply only the additive migration:
   `npx wrangler d1 execute prod-d1-tutorial --remote --config wrangler.toml --file=migrations/0001_match_analysis.sql`
4. Set a strong random secret using `npx wrangler secret put ANALYSIS_API_TOKEN --config wrangler.toml`; never put it in Vite `.env`, frontend code, or Git.
5. Only after separate deployment authorization, compatibility/fallback review, and migration verification, deploy with Wrangler. No deployment was performed as part of this implementation.

For local Worker development, bind a local D1 database and use a temporary development token. Do not point local tests at the remote database.
