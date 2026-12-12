# Chirp: production-style Twitter clone (FastAPI)

## Quick start
```bash
# Create the four env files from their templates (all four are git-ignored)
for f in .db_env .api_env .cache_env .env; do cp "$f.example" "$f"; done
# Build and start Postgres, Redis(+Bloom), Vault(dev), run migrations, start the API
docker compose up --build
# Create an admin account (prompts for the password; run inside the api container)
docker compose exec api python -m scripts.create_admin alice_admin
# Open the interactive API docs
open http://localhost:8000/docs
```

## Endpoints
| Method & path | Purpose |
|---|---|
| `POST /register` | Create account; bloom filter skips the DB read when a name is definitely free |
| `POST /token` | OAuth2 password form; JWT set as `HttpOnly` cookie |
| `POST /logout` | Clear the cookie |
| `GET /friends` | Accepted friends |
| `POST /friendrequest` `{username}` / `GET /friendrequest` | Send request / list incoming |
| `PUT /request/{user_name}` `{action: accept\|decline}` | Respond to a request from `user_name` |
| `POST /post` `GET/DELETE /post/{id}` | Create (5-255 chars) / read / soft-delete own |
| `POST /post/comment` `GET /post/{id}/comments` | Comment or reply (`response_to_id`) |
| `POST /post/interaction` | Report dwell seconds (feeds engagement score) |
| `GET /feed` | Ranked feed (engagement, then recency; last 48h; max 250) |
| `GET /health`, `GET /ready` | Kubernetes liveness / readiness |
| `/admin/*` | Admin-only: list users, set role, take down posts |

## Design decisions you should check
- **Friend model**: accepted friendships are stored as two directed rows; `friend_count` is denormalised for the 125k popularity test.
- **Feed**: fan-out on write in a background task for authors under 125,000 friends; above that, posts are pulled at read time and merged (and persisted) into the viewer's feed. Rows older than 48h are dropped and each feed is capped at 250 (oldest evicted).
- **Engagement**: `sum(weight_i * log1p(seconds_i))` over friends > behaviourally-correlated users > "nearby" users > everyone. "Nearby" is interpreted as friends-of-friends because the schema has no location data. Weights are set in `.api_env`.
- **RBAC**: Postgres roles `app_end_user` (column-level UPDATEs, no role changes, no DDL) and `app_admin` (full DML), plus an app-level `role` column. Admin routes need both.
- **Secrets**: JWT key, DB role passwords and other API keys come from Vault (`chirp/app`, `chirp/db`). The compose Vault is dev-mode only.

## Kubernetes probes
```yaml
# Restart the pod only if the process is wedged
livenessProbe:  {httpGet: {path: /health, port: 8000}, periodSeconds: 10}
# Stop routing traffic when Postgres or Redis is unreachable
readinessProbe: {httpGet: {path: /ready,  port: 8000}, periodSeconds: 5}
```

## Before real production traffic
- Replace dev Vault with a real cluster and AppRole/Kubernetes auth; secrets are read once at startup (restart or add renewal to rotate).
- Serve over HTTPS and set `API_COOKIE_SECURE=true`. The cookie is `SameSite=Strict`; add CSRF tokens if you ever need cross-site requests.
- Fan-out runs as an in-process background task. Move it to a durable queue (Redis Streams/Arq/Celery) for retries and horizontal scaling.
- Add `GRANT`s in new migrations for any new tables; the end_user role gets nothing by default.
- No automated test suite is included yet.
