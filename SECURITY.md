# Security

## Reporting a vulnerability

Please report vulnerabilities privately through the repository's **GitHub private vulnerability reporting** (Security tab → "Report a vulnerability"), not in public issues. Include the affected version or commit, the steps to reproduce, and the impact. We aim to acknowledge within 7 days.

## Design principles

- **Read-only towards trading accounts.** Pajoru never asks for exchange API keys, private keys or account passwords. Hyperliquid accounts are read by **public address** through the public `info` endpoints. MyFundedPerps accounts are read through the firm's official REST API, with `GET` requests only. The key is sent with one request, used, and then discarded: it is never stored, logged or returned. A Read Only key is enough. Other accounts are analysed from uploaded CSV statements.
- **No scraping of private systems.** Data comes from public archives (Binance data portal, with SHA-256 verification), public APIs (Hyperliquid `info`) and user uploads.
- **Least privilege.** Roles `viewer` < `researcher` < `admin` map to scopes `read`, `research`, `admin`. An API key can never hold a scope its owner's role lacks.

## Controls

| Area | Control | Where |
|------|---------|-------|
| Passwords | scrypt (N=2¹⁴, r=8, p=1), per-user salt, constant-time comparison; minimum 10 characters | `nexus.core.security` |
| Browser sessions | Opaque random tokens stored as SHA-256 hashes; `HttpOnly`, `SameSite=Lax`, `Secure` required in production; fixed TTL | `nexus.api.routes.auth` |
| CSRF | Double-submit token (`nexus_csrf` cookie + `X-CSRF-Token` header, compared in constant time) on every unsafe method made with a cookie session | `nexus.api.deps` |
| API keys | `nxk_` prefix, shown once, stored hashed, scoped, revocable, last-used tracking | `nexus.control.users` |
| Rate limiting | Token bucket per principal or IP: in memory, or atomic in Redis (Lua) and shared across processes. Heavy POSTs (simulations, experiments, investigations, ingestion) cost 10 tokens. `429` with `Retry-After`. Falls back to the in-memory bucket if Redis fails | `nexus.api.ratelimit` |
| Resource limits | Caps on Monte Carlo paths and horizon, grid size and bars per request; uploads ≤ 25 MB (data) and ≤ 10 MB (statements); long work runs as background jobs | `nexus.config`, upload routes |
| Public read mode | `NEXUS_PUBLIC_READ=true` lets anonymous visitors read analytics and run bounded simulations. Private items (investigations, experiments, memory, accounts) always need an owner | `nexus.api.deps` |
| Secrets | `SecretStr` settings; log redaction of tokens, keys and passwords; production refuses a missing, short or placeholder `NEXUS_SECRET_KEY` | `nexus.config`, `nexus.core.logging` |
| Privacy | The audit log stores an HMAC-SHA-256 of the client IP, never the IP itself. Anonymous rate-limit buckets are keyed by IP in memory or Redis and expire | `nexus.core.security.ip_fingerprint`, `nexus.api.deps` |
| Audit | Every mutating request is logged with principal, route, status and request ID | Control Center → Audit |
| HTTP headers | Web app: CSP (`default-src 'self'`, `frame-ancestors 'none'`), `X-Content-Type-Options`, `Referrer-Policy`, `X-Frame-Options`, `Permissions-Policy`. API: `X-Content-Type-Options`, `Referrer-Policy: no-referrer`, `X-Frame-Options: DENY` | `frontend/next.config.ts`, `nexus.api.app` |
| Containers | Non-root users in both images; no secrets baked into images | `infra/docker/` |
| Dependencies | `pip-audit` and `npm audit --omit=dev --audit-level=high` gate CI | `.github/workflows/ci.yml` |
| LLM | Tools are called through a permission table per agent; the report generator may only cite the evidence ledger; a monthly budget guard; the API key is read from the environment and never logged | `nexus.investigator` |

## Production checklist

1. `NEXUS_ENV=production`, a random `NEXUS_SECRET_KEY` of at least 32 characters (startup refuses the documented placeholder), and `NEXUS_COOKIE_SECURE=true` behind TLS.
2. Put the web app and API behind one TLS-terminating origin (the web app proxies `/api` to keep cookies same-site).
3. Decide on `NEXUS_PUBLIC_READ` and `NEXUS_ALLOW_REGISTRATION` (both default to `true` in `docker-compose.yml`, which targets local use).
4. Run PostgreSQL/TimescaleDB and Redis on a private network; change the default database password in `docker-compose.yml`.
5. Set `NEXUS_LLM_MONTHLY_BUDGET_USD` if the Anthropic provider is enabled.
6. Back up the database and the object store volume.

## Known limitations

- Without Redis, rate limits are per API process.
- Anonymous Monte Carlo and simulator requests are bounded by caps and rate limits, but a public deployment should still sit behind a reverse proxy with its own connection limits.
- No formal penetration test has been performed.
