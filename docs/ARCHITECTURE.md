# Architecture Documentation (`docs/ARCHITECTURE.md`)

> **Architectural Characterization:** This system is a **modular monolith** backed by a dedicated asynchronous stream worker (`analytics-worker`), PostgreSQL 17 as the authoritative store, triple-isolated Redis 7 instances, an Nginx edge gateway, and an optional monitoring profile (`prometheus`, `grafana`, `postgres-exporter`, `redis-exporter`). It is intentionally **not** a microservices mesh.

---

## 1. System Context & Container Architecture

```mermaid
flowchart TB
    User["Browser / API Client (127.0.0.1)"] -->|HTTP :8081| Gateway["Nginx Gateway (non-root :8080, CSP, limit_req, json_sanitized logs)"]
    Gateway -->|"Static SPA & /assets/ (immutable)"| Frontend["React 19 + Vite SPA (non-root :8080)"]
    Gateway -->|"/api/*, /{short_code}, /health, /ready, /live"| Backend["FastAPI + Uvicorn (2 workers, non-root :8000, shortener_app)"]
    Gateway -->|"/metrics & /internal/ -> 404"| Blocked["Blocked Publicly"]

    Backend -->|"Primary Pool (<=12) / Analytics Pool (<=4)"| Postgres["PostgreSQL 17 (urlshortener)"]
    Backend -->|"Positive + Negative Cache (2s circuit breaker)"| RedisCache["Redis Cache (allkeys-lru, 128MB)"]
    Backend -->|"Atomic Lua Sliding Counters"| RedisRL["Redis Rate Limit (noeviction, 64MB)"]
    Backend -->|"BackgroundTasks XADD (MAXLEN ~50k)"| RedisAnalytics["Redis Analytics Streams (AOF, noeviction, 64MB)"]

    RedisAnalytics -->|"XREADGROUP + XAUTOCLAIM"| Worker["Analytics Worker (non-root, shortener_worker)"]
    Worker -->|"Batch INSERT ON CONFLICT DO NOTHING / Prune"| Postgres
    Worker -->|"Dead-Letter Queue"| RedisAnalytics

    Migrator["One-Shot Migrator (urladmin, schema_migrations)"] -->|"Advisory Lock + DDL + Role Grants"| Postgres

    Prom["Prometheus v3.2.1 (127.0.0.1:9090, --profile monitoring)"] -->|"/metrics (15s)"| Backend
    Prom -->|":9101/metrics"| Worker
    Prom -->|"port 9187 (pg_monitor)"| PGExp["postgres-exporter (shortener_monitor)"]
    Prom -->|"/scrape (3 targets)"| RedisExp["redis-exporter"]
    PGExp --> Postgres
    RedisExp --> RedisCache
    RedisExp --> RedisRL
    RedisExp --> RedisAnalytics
    Grafana["Grafana 11.5.2 (127.0.0.1:3000, Auth Mandatory)"] -->|Datasource Proxy| Prom
```

---

## 2. Backend Module Boundaries & Frontend Architecture

- **Frontend (`frontend/src/`):** React 19 + Vite 8 SPA using lazy code-splitting (`DashboardPage`, `AnalyticsView`, `AccountPages`, `qrGenerator`), React context state (`AuthContext` keeping memory-only `csrfToken` without touching `localStorage`, `ThemeContext` driving Light/Dark/System CSS tokens cleanly without inline `<script>`/`style={}`), browser-local guest history (`useLinkHistory`, `100`-entry cap), and native accessible UI primitives (`Dialog`, `ConfirmationDialog`, `DataTable`, SVG charts).
- **Backend (`backend/app/`):**
  - `api/`: HTTP routing (`health.py`, `redirect.py`, `v1/urls.py`, `v1/auth.py`, `v1/links.py`, `v1/analytics.py`).
  - `schemas/`: Strict Pydantic v2 contracts (`url.py`, `auth.py`, `analytics.py`).
  - `core/`: Settings validation (`config.py`), Argon2id & HMAC CSRF/session crypto (`security.py`), auth/CSRF/same-origin dependencies (`dependencies.py`), syntactic destination safety (`url_validator.py`), reserved namespace & alias validation (`alias_validator.py`), analytics parser & daily HMAC hashing (`analytics_parser.py`), trusted-proxy atomic Redis rate limiter (`rate_limiter.py`), sanitized JSON logging (`logging.py`), multiprocess Prometheus metrics (`metrics.py`), and domain exceptions (`exceptions.py`).
  - `services/`: Business logic (`shortener.py`, `auth.py`, `cache.py`, `analytics_ingest.py`, `analytics_query.py`).
  - `db/`: Bounded dual connection pools + triple Redis clients (`connection.py`), versioned SQL migrations (`migrate.py`), and parameterized repositories (`url_repository.py`, `auth_repository.py`, `analytics_repository.py`).
  - `workers/`: Standalone stream consumer + metrics server (`analytics_worker.py`).

---

## 3. Why Three Separate Redis Instances?

| Instance | Policy | Persistence | Failure Mode | Rationale |
|---|---|---|---|---|
| `redis` (`cache`) | `allkeys-lru` (`128MB`) | AOF (`redis_data`) | **Fail open** via `2s` circuit breaker to PostgreSQL | URL cache can safely evict cold links under memory pressure without dropping security counters or telemetry |
| `redis-ratelimit` | `noeviction` (`64MB`) | Disabled (`--save ""`) | **Fail closed** (`503`) on shorten/auth/links/analytics; **fail open** on redirect (protected by Nginx `limit_req`) | Attackers must not evict rate-limit keys by spamming cacheable lookups |
| `redis-analytics` | `noeviction` (`64MB`) | AOF (`redis_analytics_data`) | **Fail open** (`dropped` metric incremented; `302` unaffected) | Bounded click streams (`MAXLEN ~ 50000`) survive restarts cleanly without competing with LRU cache eviction |

---

## 4. PostgreSQL Schema & Least-Privilege Roles

- **Tables (`0001`–`0006`):** `schema_migrations`, `users`, `user_sessions` (UUID PK, `token_hash` unique `CHAR(64)`), `urls` (`short_code` unique `VARCHAR(32)`, nullable `owner_id`, `expires_at`, `deactivated_at`, `deleted_at`), `click_events` (`event_id` unique UUID, `url_id` FK `ON DELETE RESTRICT`, `occurred_at`, `visitor_hash` `CHAR(64)`, `referrer_host`, `browser`, `os`, `device`, `is_bot`).
- **Four Separated Roles:** `urladmin` (`migrator` only), `shortener_app` (`backend` — column-scoped updates, zero `DELETE` on `urls`/`users`/`click_events`), `shortener_worker` (`analytics-worker` — `click_events` `SELECT, INSERT, DELETE` only), and `shortener_monitor` (`postgres-exporter` — `pg_monitor` role with zero table grants).

---

## 5. Sequence Diagrams (Core Flows)

### 5.1 Anonymous URL Creation
```mermaid
sequenceDiagram
    participant C as Client
    participant N as Nginx Gateway
    participant B as FastAPI (/api/v1/shorten)
    participant RL as redis-ratelimit
    participant PG as PostgreSQL (primary)
    participant RC as Redis Cache

    C->>N: POST /api/v1/shorten (url, optional alias/expiry)
    N->>N: Check shorten_limit (15r/m), overwrite X-Real-IP & X-Request-ID
    N->>B: Proxy POST /api/v1/shorten
    B->>RL: Lua INCR+TTL+EXPIRE (scope=shorten, fail_closed=True)
    RL-->>B: Allowed (<=10/60s)
    B->>B: Validate URL safety, alias syntax & RESERVED_ALIASES
    B->>PG: INSERT INTO urls (owner_id=NULL) RETURNING id, created_at
    PG-->>B: 201 Row (or UniqueViolation -> 409)
    B->>RC: SET url:{code} {u, e, id} EX ttl (clears negative sentinel)
    B-->>N: 201 Created ShortenResponse
    N-->>C: 201 Created + X-Request-ID + CSP headers
```

### 5.2 Authenticated URL Creation
```mermaid
sequenceDiagram
    participant C as Authenticated Browser
    participant N as Nginx Gateway
    participant B as FastAPI (/api/v1/shorten)
    participant PG as PostgreSQL
    participant RC as Redis Cache

    C->>N: POST /api/v1/shorten (Cookie: session + X-CSRF-Token)
    N->>B: Proxy POST + Origin/Referer headers
    B->>PG: Lookup active session by SHA-256(token)
    PG-->>B: AuthenticatedSession (user_id, csrf_secret)
    B->>B: Verify Origin/Referer & HMAC X-CSRF-Token
    B->>PG: INSERT INTO urls (owner_id=user_id, title=...)
    PG-->>B: Created record
    B->>RC: DEL url:{code} (owned links bypass positive cache)
    B-->>C: 201 Created (is_owned=true)
```

### 5.3 Cached Redirect (Anonymous Link, `X-Cache: HIT`)
```mermaid
sequenceDiagram
    participant C as Visitor Browser
    participant N as Nginx Gateway
    participant B as FastAPI (/{short_code})
    participant RL as redis-ratelimit
    participant RC as Redis Cache
    participant RA as redis-analytics

    C->>N: GET /{short_code}
    N->>B: Proxy GET (limit_req redirect_limit 180r/m)
    B->>RL: Lua redirect limit (120/60s, fail_open=True)
    B->>RC: GET url:{short_code}
    RC-->>B: {"u": "...", "e": ts_or_null, "id": 123}
    B->>B: Verify ts_or_null not expired
    B-->>C: 302 Found Location=<url>, X-Cache=HIT
    B-)RA: BackgroundTasks XADD analytics:clicks (bounded 0.35s, MAXLEN ~50k)
```

### 5.4 Uncached Redirect & Negative Caching (`X-Cache: MISS` / `404`)
```mermaid
sequenceDiagram
    participant C as Visitor Browser
    participant B as FastAPI (/{short_code})
    participant RC as Redis Cache
    participant PG as PostgreSQL

    C->>B: GET /{short_code}
    B->>B: is_valid_lookup_code? (false -> 404 immediately, 0 DB/Redis calls)
    B->>RC: GET url:{short_code} -> None (miss)
    Note over B: Acquire striped _miss_locks[hash(code) % 256] + double-check cache
    B->>PG: SELECT id, original_url, expires_at, is_owned, is_disabled
    alt Link missing / disabled / expired
        B->>RC: SET url:{code} __NEGATIVE__ NX EX 30
        B-->>C: 404 Not Found
    else Anonymous active link
        B->>RC: SET url:{code} payload EX min(ttl, 7d) - jitter
        B-->>C: 302 Found Location=<url>, X-Cache=MISS
    end
```

### 5.5 Owned-Link Redirect (Strict Cache Bypass)
```mermaid
sequenceDiagram
    participant C as Visitor Browser
    participant B as FastAPI (/{short_code})
    participant RC as Redis Cache
    participant PG as PostgreSQL

    C->>B: GET /{owned_code}
    B->>RC: GET url:{owned_code} -> Miss (never positively cached)
    B->>PG: SELECT id, original_url, expires_at, (owner_id IS NOT NULL), is_disabled
    PG-->>B: row (is_owned=True, is_disabled=False)
    Note over B: Skips set_cached_url because is_owned=True
    B-->>C: 302 Found Location=<url>, X-Cache=MISS
```

### 5.6 Link Deactivation / Edit / Soft-Delete
```mermaid
sequenceDiagram
    participant C as Owner Browser
    participant B as FastAPI (/api/v1/links/{code})
    participant PG as PostgreSQL
    participant RC as Redis Cache

    C->>B: PATCH /api/v1/links/{code} (Cookie + X-CSRF-Token + is_active=false)
    B->>B: Verify session + CSRF + Origin
    B->>PG: UPDATE urls SET deactivated_at=NOW(), updated_at=NOW() WHERE short_code=%s AND owner_id=%s AND deleted_at IS NULL
    PG-->>B: Updated row (or None -> uniform 404)
    B->>RC: DEL url:{code} (best-effort; clears any stale sentinel)
    B-->>C: 200 OwnedLinkResponse (status="deactivated")
```

### 5.7 Authentication & Session Validation Lifecycle
```mermaid
sequenceDiagram
    participant C as Browser (React AuthContext)
    participant B as FastAPI (/api/v1/auth/*)
    participant PG as PostgreSQL

    C->>B: POST /api/v1/auth/login (pre_csrf cookie + X-CSRF-Token + email/password)
    B->>B: Verify pre-CSRF HMAC + Origin + IP/Account rate limits
    B->>PG: SELECT user BY normalized lowercase email
    B->>B: Argon2id verify (or DUMMY_PASSWORD_HASH constant work if missing)
    B->>PG: Revoke prior cookie hash (if any), prune stale sessions, insert new SHA-256(token) + csrf_secret
    B-->>C: 200 AuthStatusResponse (Set-Cookie session HttpOnly; SameSite=Lax, memory csrf_token, Cache-Control: no-store)
```

### 5.8 Analytics Ingestion & Worker Persistence
```mermaid
sequenceDiagram
    participant B as FastAPI Redirect BackgroundTasks
    participant RA as redis-analytics Stream
    participant W as analytics-worker
    participant PG as PostgreSQL (click_events)

    B->>B: Daily HMAC(ANALYTICS_HMAC_SECRET, UTC_date + client_ip) + coarse UA/referrer parse
    B->>RA: XADD analytics:clicks MAXLEN ~ 50000
    loop Consumer Loop
        W->>RA: XAUTOCLAIM stale PEL entries + XREADGROUP COUNT 500 BLOCK 1000
        W->>PG: INSERT INTO click_events ... ON CONFLICT (event_id) DO NOTHING
        alt Batch commits cleanly
            PG-->>W: COMMIT
            W->>RA: XACK message IDs
        else Poison ForeignKey/Integrity row
            W->>PG: Row-by-row isolation
            W->>RA: XADD analytics:clicks:dlq + XACK poison ID
        end
    end
```

### 5.9 Prometheus Metrics Collection
```mermaid
sequenceDiagram
    participant P as Prometheus (:9090, every 15s)
    participant B as FastAPI Backend (:8000, 2 workers)
    participant W as analytics-worker (:9101)
    participant PE as postgres-exporter (:9187)
    participant RE as redis-exporter (:9121)

    P->>B: GET /metrics (internal shortener_network only)
    B->>B: Refresh DB pool stats & MultiProcessCollector(/tmp/prom_multiproc/*.db)
    B-->>P: OpenMetrics exposition
    P->>W: GET :9101/metrics (worker_registry counters + stream lag/PEL/DLQ)
    P->>PE: GET :9187/metrics (shortener_monitor pg_monitor views)
    P->>RE: GET /scrape?target=redis://redis*, redis-ratelimit, redis-analytics
```

---

## 6. Horizontal Scaling & Failure Handling Notes

- **Stateless Backend & Gateway Dynamic Upstream Discovery:** Both `backend_upstream` and `frontend_upstream` in Nginx resolve via Docker DNS (`resolver 127.0.0.11 valid=5s`), supporting `--scale backend=2` cleanly without restarting Nginx (verified in Phase 8 resilience tests).
- **Session Store vs Redis:** Sessions live in PostgreSQL, making horizontally scaled backend workers stateless without Redis session SPOFs.
- **Per-Worker Pools & Semaphores:** Connection limits (`DB_POOL_MAX_SIZE=12`, `ANALYTICS_DB_POOL_MAX_SIZE=4`, `ANALYTICS_MAX_CONCURRENT_QUERIES=2`) apply per Uvicorn worker process; scaling replicas horizontally requires sizing PostgreSQL `max_connections` proportionally (`workers * 16 + worker + exporter`).
