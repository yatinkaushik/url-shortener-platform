from datetime import datetime, timedelta, timezone
import os
import uuid

from httpx import ASGITransport, AsyncClient
import psycopg
from psycopg.errors import InsufficientPrivilege
import pytest

from app.core.analytics_parser import (
    DIRECT_REFERRER,
    classify_user_agent,
    compute_visitor_hash,
    normalize_referrer_host,
)
from app.core.config import Settings, settings
from app.db.analytics_repository import (
    insert_click_events_batch,
    prune_expired_click_events_before,
)
from app.db.connection import (
    analytics_redis_client,
    get_db_connection,
    open_db_pool,
    rate_limit_redis_client,
    redis_client,
)
from app.main import app
from app.workers.analytics_worker import AnalyticsWorker, main as worker_main, parse_stream_event


def _clear_rate_limits():
    for key in rate_limit_redis_client.keys("ratelimit:*"):
        rate_limit_redis_client.delete(key)


async def _register_user(client: AsyncClient, prefix: str = "ana") -> dict:
    csrf = (await client.get("/api/v1/auth/csrf")).json()["csrf_token"]
    res = await client.post(
        "/api/v1/auth/register",
        json={"email": f"{prefix}.{uuid.uuid4().hex[:10]}@example.com", "password": "AnalyticsPass-2026!"},
        headers={"X-CSRF-Token": csrf},
    )
    assert res.status_code == 201
    return {"csrf": res.json()["csrf_token"]}


def _drain_stream_into_db(stream_name: str) -> int:
    admin_dsn = os.environ.get("MIGRATION_TEST_DATABASE_URL") or settings.database_conninfo
    worker = AnalyticsWorker(db_conninfo=admin_dsn, consumer_name=f"test-{uuid.uuid4().hex[:6]}")
    worker.stream_name = stream_name
    worker.ensure_group()
    try:
        total = 0
        for _ in range(10):
            cnt = worker.process_once(block_ms=10)
            if cnt == 0:
                break
            total += cnt
        return total
    finally:
        worker.close()


@pytest.fixture(scope="module")
def anyio_backend():
    return "asyncio"


@pytest.fixture(scope="module")
def _pool():
    open_db_pool()
    yield


@pytest.fixture(autouse=True)
def _clean_rl(request):
    if request.node.get_closest_marker("integration") is not None:
        _clear_rate_limits()
    yield
    if request.node.get_closest_marker("integration") is not None:
        _clear_rate_limits()


def test_referrer_sanitization_and_edge_cases():
    assert normalize_referrer_host(None) == DIRECT_REFERRER
    assert normalize_referrer_host("") == DIRECT_REFERRER
    assert normalize_referrer_host("javascript:alert(1)") == DIRECT_REFERRER
    assert normalize_referrer_host("http://192.168.1.10/private?token=1") == DIRECT_REFERRER
    assert normalize_referrer_host("https://bad\nheader.example/path") == DIRECT_REFERRER
    assert (
        normalize_referrer_host(
            "https://alice:secret@www.GitHub.com:8443/org/repo?token=xyz#section",
            self_host="localhost",
        )
        == "github.com"
    )
    assert normalize_referrer_host("http://localhost:8081/abc", self_host="localhost") == DIRECT_REFERRER
    assert normalize_referrer_host("https://exämple.com/p?x=1") == "xn--exmple-cua.com"


def test_user_agent_classification_and_bot_detection():
    win_chrome = classify_user_agent(
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
    assert win_chrome.browser == "Chrome"
    assert win_chrome.os == "Windows"
    assert win_chrome.device == "Desktop"
    assert win_chrome.is_bot is False

    iphone = classify_user_agent(
        "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
    )
    assert iphone.browser == "Safari"
    assert iphone.os == "iOS"
    assert iphone.device == "Mobile"
    assert iphone.is_bot is False

    curl_bot = classify_user_agent("curl/8.7.1")
    assert curl_bot.is_bot is True
    assert curl_bot.device == "Bot"

    prefetch = classify_user_agent(
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0 Safari/537.36",
        is_prefetch=True,
    )
    assert prefetch.is_bot is True and prefetch.device == "Bot"

    bad = classify_user_agent("bad\x00ua" + ("x" * 1000))
    assert bad.browser == "Unknown" and bad.is_bot is False


def test_visitor_hash_daily_rotation_and_config_secret_separation():
    d1 = datetime(2026, 12, 7, 23, 59, tzinfo=timezone.utc)
    d2 = datetime(2026, 12, 8, 0, 1, tzinfo=timezone.utc)
    h1a = compute_visitor_hash("203.0.113.10", "analytics-secret-a", d1)
    h1b = compute_visitor_hash("203.0.113.10", "analytics-secret-a", d1)
    h2 = compute_visitor_hash("203.0.113.10", "analytics-secret-a", d2)
    assert len(h1a) == 64
    assert h1a == h1b
    assert h1a != h2  # UTC day boundary rotates identifier

    with pytest.raises(ValueError, match="ANALYTICS_HMAC_SECRET"):
        Settings(
            _env_file=None,
            APP_ENV="production",
            DATABASE_URL="postgresql://u:p@localhost:5432/db",
            REDIS_URL="redis://localhost:6379/0",
            CSRF_SECRET_KEY="a" * 40,
            ANALYTICS_ENABLED=True,
            ANALYTICS_HMAC_SECRET="a" * 40,  # Equal to CSRF_SECRET_KEY must fail
        )


@pytest.mark.integration
@pytest.mark.anyio
async def test_redirect_captures_eligible_excludes_ineligible_and_handles_outages(_pool, monkeypatch):
    stream = f"analytics:clicks:{uuid.uuid4().hex[:8]}"
    monkeypatch.setattr(settings, "ANALYTICS_STREAM_NAME", stream)
    monkeypatch.setattr(settings, "ANALYTICS_ENABLED", True)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost:8081") as client:
        state = await _register_user(client, "cap")
        alias = f"cap-{uuid.uuid4().hex[:6]}"
        owned = await client.post(
            "/api/v1/shorten",
            json={"url": "https://example.com/target?secret=tok", "custom_alias": alias, "title": "Cap Link"},
            headers={"X-CSRF-Token": state["csrf"]},
        )
        assert owned.status_code == 201

        # 1. Valid owned redirect -> emits event
        r_ok = await client.get(
            f"/{alias}",
            follow_redirects=False,
            headers={
                "Referer": "https://www.google.com/search?q=private-query",
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Firefox/132.0",
            },
        )
        assert r_ok.status_code == 302 and r_ok.headers["location"] == "https://example.com/target?secret=tok"

        # 2. HEAD, missing link, deactivated link -> emit 0 events
        assert (await client.head(f"/{alias}", follow_redirects=False)).status_code == 405
        assert (await client.get("/NoSuch12", follow_redirects=False)).status_code == 404

        await client.patch(
            f"/api/v1/links/{alias}",
            json={"is_active": False},
            headers={"X-CSRF-Token": state["csrf"]},
        )
        assert (await client.get(f"/{alias}", follow_redirects=False)).status_code == 404
        await client.patch(
            f"/api/v1/links/{alias}",
            json={"is_active": True},
            headers={"X-CSRF-Token": state["csrf"]},
        )

        # 3. Cached anonymous link (and legacy cache without 'id' backfill) both capture events
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost:8081") as anon_client:
            anon = await anon_client.post("/api/v1/shorten", json={"url": "https://example.com/anon-cap"})
            assert anon.status_code == 201
            anon_code = anon.json()["short_code"]
            redis_client.set(f"url:{anon_code}", "https://example.com/anon-cap", ex=60)
            assert (await anon_client.get(f"/{anon_code}", follow_redirects=False)).status_code == 302
            # Verify url_id was backfilled into cache
            assert '"id":' in (redis_client.get(f"url:{anon_code}") or "")

        # 4. Analytics Redis outage MUST NOT break redirects & health reports analytics=degraded
        import app.api.health as health_mod
        import app.services.analytics_ingest as ingest_mod

        class BrokenRedis:
            def xadd(self, *args, **kwargs):
                raise ConnectionError("analytics redis down")

            def ping(self):
                raise ConnectionError("analytics redis down")

        monkeypatch.setattr(ingest_mod, "analytics_redis_client", BrokenRedis())
        monkeypatch.setattr(health_mod, "analytics_redis_client", BrokenRedis())

        h_deg = await client.get("/health")
        assert h_deg.status_code == 200
        assert h_deg.json()["status"] == "degraded"
        assert h_deg.json()["services"]["analytics"] == "degraded"

        r_resilient = await client.get(f"/{alias}", follow_redirects=False)
        assert r_resilient.status_code == 302

        # 5. Disabled mode skips ingestion completely
        monkeypatch.setattr(settings, "ANALYTICS_ENABLED", False)
        assert (await client.get(f"/{alias}", follow_redirects=False)).status_code == 302
        monkeypatch.setattr(settings, "ANALYTICS_ENABLED", True)

    monkeypatch.undo()
    processed = _drain_stream_into_db(stream)
    assert processed == 2  # 1 owned ok + 1 anonymous cached ok

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost:8081") as client_check:
        pass

    # Verify via direct DB query using admin conn that raw IP, UA, secret query are absent
    admin_dsn = os.environ.get("MIGRATION_TEST_DATABASE_URL") or settings.database_conninfo
    with psycopg.connect(admin_dsn) as conn:
        row = conn.execute(
            """
            SELECT c.referrer_host, c.browser, c.os, c.device, c.is_bot, c.visitor_hash
            FROM click_events c
            JOIN urls u ON u.id = c.url_id
            WHERE u.short_code = %s;
            """,
            (alias,),
        ).fetchall()
        assert len(row) == 1
        assert row[0][0] == "google.com"
        assert row[0][1] == "Firefox"
        assert row[0][2] == "Windows"
        assert row[0][3] == "Desktop"
        assert row[0][4] is False
        assert len(row[0][5]) == 64

    analytics_redis_client.delete(stream)


@pytest.mark.integration
def test_worker_idempotency_pending_recovery_poison_dlq_and_retention(_pool):
    stream = f"analytics:wrk:{uuid.uuid4().hex[:8]}"
    dlq = f"{stream}:dlq"
    admin_dsn = os.environ.get("MIGRATION_TEST_DATABASE_URL") or settings.database_conninfo

    # Create a test URL row cleanly
    code = f"wrk-{uuid.uuid4().hex[:6]}"
    with psycopg.connect(admin_dsn) as conn:
        url_id = conn.execute(
            "INSERT INTO urls (short_code, original_url) VALUES (%s, 'https://example.com/w') RETURNING id;",
            (code,),
        ).fetchone()[0]
        conn.commit()

    ev_id = str(uuid.uuid4())
    valid_payload = {
        "event_id": ev_id,
        "url_id": str(url_id),
        "occurred_at": datetime.now(timezone.utc).isoformat(),
        "visitor_hash": "a" * 64,
        "referrer_host": "github.com",
        "browser": "Chrome",
        "os": "Linux",
        "device": "Desktop",
        "is_bot": "0",
    }

    w1 = AnalyticsWorker(db_conninfo=admin_dsn, consumer_name="c1")
    w1.stream_name = stream
    w1.dlq_name = dlq
    w1.claim_idle_ms = 0
    w1.ensure_group()

    # 1. Poison event + valid duplicate event (same event_id pushed twice)
    analytics_redis_client.xadd(stream, {"event_id": "not-a-uuid", "url_id": "bad"})
    analytics_redis_client.xadd(stream, valid_payload)
    analytics_redis_client.xadd(stream, valid_payload)  # Duplicate event_id

    # Simulate crashed worker reading without ACK, then w2 recovering via XAUTOCLAIM
    analytics_redis_client.xreadgroup(w1.group_name, "dead-consumer", {stream: ">"}, count=10)
    w2 = AnalyticsWorker(db_conninfo=admin_dsn, consumer_name="c2")
    w2.stream_name = stream
    w2.dlq_name = dlq
    w2.claim_idle_ms = 0
    processed = w2.process_once(block_ms=10)
    assert processed == 2
    assert analytics_redis_client.xlen(dlq) == 1

    # Verify idempotent single DB row despite duplicate event_id
    with psycopg.connect(admin_dsn) as conn:
        cnt = conn.execute("SELECT COUNT(*) FROM click_events WHERE url_id = %s;", (url_id,)).fetchone()[0]
        assert cnt == 1

        # 2. Retention cleanup deletes >90d events while preserving recent events & urls row
        old_ts = datetime.now(timezone.utc) - timedelta(days=120)
        insert_click_events_batch(
            conn,
            [
                {
                    "event_id": uuid.uuid4(),
                    "url_id": url_id,
                    "occurred_at": old_ts,
                    "visitor_hash": "b" * 64,
                    "referrer_host": "Direct / Unknown",
                    "browser": "Unknown",
                    "os": "Unknown",
                    "device": "Other",
                    "is_bot": False,
                }
            ],
        )
        conn.commit()
        deleted = prune_expired_click_events_before(
            conn,
            cutoff_utc=datetime.now(timezone.utc) - timedelta(days=90),
            batch_size=100,
        )
        assert deleted >= 1
        assert conn.execute("SELECT COUNT(*) FROM click_events WHERE url_id = %s;", (url_id,)).fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM urls WHERE id = %s;", (url_id,)).fetchone()[0] == 1

    w1.close()
    w2.close()
    analytics_redis_client.delete(stream, dlq)


@pytest.mark.integration
@pytest.mark.anyio
async def test_analytics_api_isolation_ranges_zero_data_and_export(_pool):
    admin_dsn = os.environ.get("MIGRATION_TEST_DATABASE_URL") or settings.database_conninfo
    async with (
        AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost:8081") as client_a,
        AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost:8081") as client_b,
    ):
        state_a = await _register_user(client_a, "anaA")
        await _register_user(client_b, "anaB")

        alias_a = f"anA-{uuid.uuid4().hex[:6]}"
        empty_alias = f"anE-{uuid.uuid4().hex[:6]}"
        assert (
            await client_a.post(
                "/api/v1/shorten",
                json={"url": "https://example.com/a", "custom_alias": alias_a, "title": "=FormulaTitle"},
                headers={"X-CSRF-Token": state_a["csrf"]},
            )
        ).status_code == 201
        assert (
            await client_a.post(
                "/api/v1/shorten",
                json={"url": "https://example.com/empty", "custom_alias": empty_alias},
                headers={"X-CSRF-Token": state_a["csrf"]},
            )
        ).status_code == 201
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost:8081") as anon_client:
            anon = await anon_client.post("/api/v1/shorten", json={"url": "https://example.com/anon"})
            assert anon.status_code == 201
            anon_code = anon.json()["short_code"]

        # Seed deterministic events directly in DB for precise UTC/breakdown assertions
        now_utc = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        with psycopg.connect(admin_dsn) as conn:
            url_id_a = conn.execute("SELECT id FROM urls WHERE short_code = %s;", (alias_a,)).fetchone()[0]
            insert_click_events_batch(
                conn,
                [
                    {
                        "event_id": uuid.uuid4(),
                        "url_id": url_id_a,
                        "occurred_at": now_utc - timedelta(hours=2),
                        "visitor_hash": "1" * 64,
                        "referrer_host": "+evil-host.example",
                        "browser": "Chrome",
                        "os": "Windows",
                        "device": "Desktop",
                        "is_bot": False,
                    },
                    {
                        "event_id": uuid.uuid4(),
                        "url_id": url_id_a,
                        "occurred_at": now_utc - timedelta(hours=1),
                        "visitor_hash": "2" * 64,
                        "referrer_host": "Direct / Unknown",
                        "browser": "Bot / Automated",
                        "os": "Bot / Automated",
                        "device": "Bot",
                        "is_bot": True,
                    },
                ],
            )
            conn.commit()

        # Zero-click link returns 200 with accurate zeroes
        zero_res = await client_a.get(f"/api/v1/analytics/links/{empty_alias}")
        assert zero_res.status_code == 200
        assert zero_res.json()["total_clicks"] == 0
        assert zero_res.json()["estimated_unique_visitors"] == 0

        # Account A overview & hourly filter
        ov = await client_a.get("/api/v1/analytics/overview?granularity=hour")
        assert ov.status_code == 200
        assert "no-store" in ov.headers["cache-control"]
        assert ov.json()["total_clicks"] == 2
        assert ov.json()["human_clicks"] == 1
        assert ov.json()["bot_clicks"] == 1

        # Include_bots=false excludes bot click
        no_bots = await client_a.get(f"/api/v1/analytics/links/{alias_a}?include_bots=false")
        assert no_bots.status_code == 200
        assert no_bots.json()["estimated_unique_visitors"] == 1
        assert no_bots.json()["devices"][0]["name"] == "Desktop"

        # Date range validation rejects inverted or >90-day range
        assert (
            await client_a.get("/api/v1/analytics/overview?start_date=2026-12-10&end_date=2026-12-01")
        ).status_code == 422
        assert (
            await client_a.get("/api/v1/analytics/overview?start_date=2026-01-01&end_date=2026-12-01")
        ).status_code == 422

        # Cross-account & anonymous analytics blocked (404)
        assert (await client_b.get(f"/api/v1/analytics/links/{alias_a}")).status_code == 404
        assert (await client_b.get(f"/api/v1/analytics/links/{anon_code}")).status_code == 404
        assert (await client_b.get(f"/api/v1/analytics/export?short_code={alias_a}")).status_code == 404
        assert (await client_b.get("/api/v1/analytics/overview")).json()["total_clicks"] == 0

        # CSV & JSON exports neutralize formulas and never leak visitor_hash
        csv_res = await client_a.get(f"/api/v1/analytics/export?format=csv&short_code={alias_a}")
        assert csv_res.status_code == 200
        assert "text/csv" in csv_res.headers["content-type"]
        assert "'+evil-host.example" in csv_res.text
        assert ("1" * 64) not in csv_res.text

        json_res = await client_a.get("/api/v1/analytics/export?format=json")
        assert json_res.status_code == 200
        assert ("1" * 64) not in json_res.text


@pytest.mark.integration
def test_runtime_role_cannot_write_click_events(_pool):
    with psycopg.connect(settings.database_conninfo) as conn:
        with conn.cursor() as cur:
            for forbidden in (
                "INSERT INTO click_events (event_id, url_id, occurred_at, visitor_hash) VALUES ('00000000-0000-0000-0000-000000000001', 1, NOW(), repeat('a', 64));",
                "DELETE FROM click_events WHERE id = -1;",
            ):
                with pytest.raises(InsufficientPrivilege):
                    cur.execute(forbidden)
                conn.rollback()


def test_parse_stream_event_edge_cases_and_malformed_inputs():
    naive_ts = "2026-12-08T12:30:00"
    parsed = parse_stream_event(
        {
            "event_id": str(uuid.uuid4()),
            "url_id": "42",
            "occurred_at": naive_ts,
            "visitor_hash": "F" * 64,
            "referrer_host": "",
            "browser": "",
            "os": "",
            "device": "SmartToaster",
            "is_bot": "true",
        }
    )
    assert parsed["occurred_at"].tzinfo == timezone.utc
    assert parsed["visitor_hash"] == "f" * 64
    assert parsed["referrer_host"] == "Direct / Unknown"
    assert parsed["browser"] == "Unknown"
    assert parsed["os"] == "Unknown"
    assert parsed["device"] == "Other"
    assert parsed["is_bot"] is True

    with pytest.raises(ValueError, match="url_id"):
        parse_stream_event(
            {
                "event_id": str(uuid.uuid4()),
                "url_id": "0",
                "occurred_at": naive_ts,
                "visitor_hash": "a" * 64,
            }
        )

    with pytest.raises(ValueError, match="visitor_hash"):
        parse_stream_event(
            {
                "event_id": str(uuid.uuid4()),
                "url_id": "1",
                "occurred_at": naive_ts,
                "visitor_hash": "z" * 64,
            }
        )


@pytest.mark.integration
def test_worker_mixed_batch_integrity_retry_exhaustion_saturation_and_cli(_pool, monkeypatch):
    import app.workers.analytics_worker as worker_mod

    stream = f"analytics:wadv:{uuid.uuid4().hex[:8]}"
    dlq = f"{stream}:dlq"
    admin_dsn = os.environ.get("MIGRATION_TEST_DATABASE_URL") or settings.database_conninfo

    code = f"wadv-{uuid.uuid4().hex[:6]}"
    with psycopg.connect(admin_dsn) as conn:
        url_id = conn.execute(
            "INSERT INTO urls (short_code, original_url) VALUES (%s, 'https://example.com/wadv') RETURNING id;",
            (code,),
        ).fetchone()[0]
        conn.commit()

    # 1. Mixed batch with one valid FK event and one bogus FK event -> partial commit + DLQ isolation
    w = AnalyticsWorker(db_conninfo=admin_dsn, consumer_name=f"c-{uuid.uuid4().hex[:4]}")
    w.stream_name = stream
    w.dlq_name = dlq
    w.claim_idle_ms = 0
    w.max_retries = 2
    w.ensure_group()

    good_id = str(uuid.uuid4())
    analytics_redis_client.xadd(
        stream,
        {
            "event_id": good_id,
            "url_id": str(url_id),
            "occurred_at": datetime.now(timezone.utc).isoformat(),
            "visitor_hash": "c" * 64,
            "referrer_host": "Direct / Unknown",
            "browser": "Chrome",
            "os": "Linux",
            "device": "Desktop",
            "is_bot": "0",
        },
    )
    analytics_redis_client.xadd(
        stream,
        {
            "event_id": str(uuid.uuid4()),
            "url_id": "999999999",
            "occurred_at": datetime.now(timezone.utc).isoformat(),
            "visitor_hash": "d" * 64,
            "referrer_host": "Direct / Unknown",
            "browser": "Chrome",
            "os": "Linux",
            "device": "Desktop",
            "is_bot": "0",
        },
    )

    processed = w.process_once(block_ms=10)
    assert processed == 1
    assert analytics_redis_client.xlen(dlq) == 1
    with psycopg.connect(admin_dsn) as conn:
        assert conn.execute("SELECT COUNT(*) FROM click_events WHERE event_id = %s;", (uuid.UUID(good_id),)).fetchone()[0] == 1

    # 2. Transient DB OperationalError retries cleanly and DLQs after max_retries=2
    retry_id = str(uuid.uuid4())
    analytics_redis_client.xadd(
        stream,
        {
            "event_id": retry_id,
            "url_id": str(url_id),
            "occurred_at": datetime.now(timezone.utc).isoformat(),
            "visitor_hash": "e" * 64,
            "referrer_host": "Direct / Unknown",
            "browser": "Firefox",
            "os": "Windows",
            "device": "Desktop",
            "is_bot": "0",
        },
    )

    real_insert = worker_mod.insert_click_events_batch
    monkeypatch.setattr(worker_mod, "insert_click_events_batch", lambda *_a, **_kw: (_ for _ in ()).throw(psycopg.OperationalError("temp down")))
    assert w.process_once(block_ms=10) == 0  # Attempt 1 leaves pending in PEL
    assert w.process_once(block_ms=10) == 0  # Attempt 2 reaches max_retries=2 and moves to DLQ via XAUTOCLAIM
    assert analytics_redis_client.xlen(dlq) == 2
    monkeypatch.setattr(worker_mod, "insert_click_events_batch", real_insert)

    # 3. Queue saturation with strict MAXLEN retains only newest bounded entries
    for idx in range(10):
        analytics_redis_client.xadd(
            stream,
            {
                "event_id": str(uuid.uuid4()),
                "url_id": str(url_id),
                "occurred_at": datetime.now(timezone.utc).isoformat(),
                "visitor_hash": f"{idx:064x}",
                "referrer_host": "Direct / Unknown",
                "browser": "Chrome",
                "os": "Linux",
                "device": "Desktop",
                "is_bot": "0",
            },
            maxlen=5,
            approximate=False,
        )
    assert analytics_redis_client.xlen(stream) == 5

    # 4. Retention throttling & CLI --once / --prune-only entry points
    assert w.maybe_prune_retention(force=True) == 0
    assert w.maybe_prune_retention(force=False) == 0  # Throttled cleanly inside interval
    w.close()

    monkeypatch.setattr(settings, "ANALYTICS_STREAM_NAME", stream)
    monkeypatch.setattr(settings, "ANALYTICS_DLQ_STREAM_NAME", dlq)
    monkeypatch.setenv("DATABASE_URL", admin_dsn)
    monkeypatch.setattr(worker_mod, "AnalyticsWorker", lambda: AnalyticsWorker(db_conninfo=admin_dsn, consumer_name="cli-test"))
    assert worker_main(["--once"]) == 0
    assert worker_main(["--prune-only"]) == 0

    analytics_redis_client.delete(stream, dlq)


@pytest.mark.integration
@pytest.mark.anyio
async def test_multiday_unique_rotation_deleted_links_and_outage_counters(_pool, monkeypatch):
    from app.services.analytics_ingest import get_ingest_counters

    admin_dsn = os.environ.get("MIGRATION_TEST_DATABASE_URL") or settings.database_conninfo
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost:8081") as client:
        state = await _register_user(client, "rot")
        alias_live = f"rotL-{uuid.uuid4().hex[:6]}"
        alias_del = f"rotD-{uuid.uuid4().hex[:6]}"

        assert (
            await client.post(
                "/api/v1/shorten",
                json={"url": "https://example.com/live", "custom_alias": alias_live},
                headers={"X-CSRF-Token": state["csrf"]},
            )
        ).status_code == 201
        assert (
            await client.post(
                "/api/v1/shorten",
                json={"url": "https://example.com/deleted", "custom_alias": alias_del},
                headers={"X-CSRF-Token": state["csrf"]},
            )
        ).status_code == 201

        day1 = datetime(2026, 12, 5, 10, 0, tzinfo=timezone.utc)
        day2 = datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)
        h_d1 = compute_visitor_hash("198.51.100.77", settings.ANALYTICS_HMAC_SECRET, day1)
        h_d2 = compute_visitor_hash("198.51.100.77", settings.ANALYTICS_HMAC_SECRET, day2)
        assert h_d1 != h_d2

        with psycopg.connect(admin_dsn) as conn:
            id_live = conn.execute("SELECT id FROM urls WHERE short_code = %s;", (alias_live,)).fetchone()[0]
            id_del = conn.execute("SELECT id FROM urls WHERE short_code = %s;", (alias_del,)).fetchone()[0]
            insert_click_events_batch(
                conn,
                [
                    {
                        "event_id": uuid.uuid4(),
                        "url_id": id_live,
                        "occurred_at": day1,
                        "visitor_hash": h_d1,
                        "referrer_host": "Direct / Unknown",
                        "browser": "Chrome",
                        "os": "Linux",
                        "device": "Desktop",
                        "is_bot": False,
                    },
                    {
                        "event_id": uuid.uuid4(),
                        "url_id": id_live,
                        "occurred_at": day1 + timedelta(hours=2),
                        "visitor_hash": h_d1,
                        "referrer_host": "Direct / Unknown",
                        "browser": "Chrome",
                        "os": "Linux",
                        "device": "Desktop",
                        "is_bot": False,
                    },
                    {
                        "event_id": uuid.uuid4(),
                        "url_id": id_live,
                        "occurred_at": day2,
                        "visitor_hash": h_d2,
                        "referrer_host": "github.com",
                        "browser": "Chrome",
                        "os": "Linux",
                        "device": "Desktop",
                        "is_bot": False,
                    },
                    {
                        "event_id": uuid.uuid4(),
                        "url_id": id_del,
                        "occurred_at": day2 + timedelta(hours=1),
                        "visitor_hash": h_d2,
                        "referrer_host": "Direct / Unknown",
                        "browser": "Firefox",
                        "os": "Windows",
                        "device": "Desktop",
                        "is_bot": False,
                    },
                ],
            )
            conn.commit()

        # Period-wide estimate counts distinct daily-rotated hashes across UTC boundaries (upper bound = 2)
        period_res = await client.get(
            f"/api/v1/analytics/links/{alias_live}?start_date=2026-12-05&end_date=2026-12-06&granularity=day"
        )
        assert period_res.status_code == 200
        pj = period_res.json()
        assert pj["total_clicks"] == 3
        assert pj["estimated_unique_visitors"] == 2
        assert pj["unique_visitors_method"] == "daily_rotated_hmac_upper_bound"

        # Deactivate & delete alias_del: overview keeps historical clicks, per-link & filtered export return 404
        assert (
            await client.patch(
                f"/api/v1/links/{alias_live}",
                json={"is_active": False},
                headers={"X-CSRF-Token": state["csrf"]},
            )
        ).status_code == 200
        assert (await client.get(f"/api/v1/analytics/links/{alias_live}")).status_code == 200  # Deactivated still viewable
        assert (
            await client.delete(
                f"/api/v1/links/{alias_del}",
                headers={"X-CSRF-Token": state["csrf"]},
            )
        ).status_code == 200
        assert (await client.get(f"/api/v1/analytics/links/{alias_del}")).status_code == 404
        ov_res = await client.get("/api/v1/analytics/overview?start_date=2026-12-05&end_date=2026-12-06")
        assert ov_res.status_code == 200
        assert ov_res.json()["total_clicks"] == 4
        assert ov_res.json()["deleted_links_included"] is True

        # Date range & granularity validation edge cases
        assert (
            await client.get("/api/v1/analytics/overview?start_date=not-a-date")
        ).status_code == 422
        assert (
            await client.get("/api/v1/analytics/overview?start_date=2026-11-01&end_date=2026-11-20&granularity=hour")
        ).status_code == 422

        # Trigger ingest failure counter cleanly during analytics outage
        import app.services.analytics_ingest as ingest_mod

        class FailRedis:
            def xadd(self, *_a, **_kw):
                raise ConnectionError("redis-analytics down")

        before_dropped = get_ingest_counters()["dropped"]
        monkeypatch.setattr(ingest_mod, "analytics_redis_client", FailRedis())
        assert (
            await client.patch(
                f"/api/v1/links/{alias_live}",
                json={"is_active": True},
                headers={"X-CSRF-Token": state["csrf"]},
            )
        ).status_code == 200
        assert (await client.get(f"/{alias_live}", follow_redirects=False)).status_code == 302
        assert get_ingest_counters()["dropped"] == before_dropped + 1


def test_worker_run_forever_graceful_shutdown(monkeypatch):
    import app.workers.analytics_worker as worker_mod

    w = AnalyticsWorker(db_conninfo="postgresql://u:p@localhost:5432/db", analytics_redis_url="redis://localhost:6379/0", consumer_name="stop-test")
    calls = {"group": 0, "process": 0, "prune": 0, "closed": False}

    def fake_ensure():
        calls["group"] += 1

    def fake_process(*, block_ms=1000, **_kwargs):
        calls["process"] += 1
        w.stop_requested = True
        return 0

    def fake_prune(*, force=False):
        calls["prune"] += 1
        return 0

    monkeypatch.setattr(w, "ensure_group", fake_ensure)
    monkeypatch.setattr(w, "process_once", fake_process)
    monkeypatch.setattr(w, "maybe_prune_retention", fake_prune)
    monkeypatch.setattr(w, "close", lambda: calls.__setitem__("closed", True))
    monkeypatch.setattr(worker_mod, "_touch_heartbeat", lambda: None)

    w.run_forever()
    assert calls == {"group": 1, "process": 1, "prune": 1, "closed": True}


@pytest.mark.integration
def test_single_pass_analytics_report_equivalence_and_pool_isolation(_pool):
    from app.db.analytics_repository import insert_click_events_batch, query_analytics_report
    from app.db.connection import analytics_db_pool, get_analytics_db_connection, get_db_connection

    admin_dsn = os.environ.get("MIGRATION_TEST_DATABASE_URL") or settings.database_conninfo
    tag = uuid.uuid4().hex[:6]
    with psycopg.connect(admin_dsn) as conn:
        user_id = conn.execute(
            "INSERT INTO users (email, password_hash) VALUES (%s, %s) RETURNING id;",
            (f"equiv_{tag}@example.com", "argon2-placeholder"),
        ).fetchone()[0]
        live_id = conn.execute(
            "INSERT INTO urls (short_code, original_url, owner_id, title) VALUES (%s, 'https://example.com/1', %s, 'Live Link') RETURNING id;",
            (f"eq1-{tag}", user_id),
        ).fetchone()[0]
        del_id = conn.execute(
            "INSERT INTO urls (short_code, original_url, owner_id, title, deleted_at, deactivated_at) VALUES (%s, 'https://example.com/2', %s, 'Deleted Link', NOW(), NOW()) RETURNING id;",
            (f"eq2-{tag}", user_id),
        ).fetchone()[0]

        now_utc = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        events = [
            {
                "event_id": uuid.uuid4(),
                "url_id": live_id,
                "occurred_at": now_utc - timedelta(hours=3),
                "visitor_hash": "a" * 64,
                "referrer_host": "github.com",
                "browser": "Chrome",
                "os": "Linux",
                "device": "Desktop",
                "is_bot": False,
            },
            {
                "event_id": uuid.uuid4(),
                "url_id": live_id,
                "occurred_at": now_utc - timedelta(hours=2),
                "visitor_hash": "a" * 64,
                "referrer_host": "github.com",
                "browser": "Chrome",
                "os": "Linux",
                "device": "Desktop",
                "is_bot": False,
            },
            {
                "event_id": uuid.uuid4(),
                "url_id": del_id,
                "occurred_at": now_utc - timedelta(hours=1),
                "visitor_hash": "b" * 64,
                "referrer_host": "Direct / Unknown",
                "browser": "Bot / Automated",
                "os": "Bot / Automated",
                "device": "Bot",
                "is_bot": True,
            },
        ]
        insert_click_events_batch(conn, events)
        conn.commit()

    start_utc = now_utc - timedelta(days=1)
    end_utc = now_utc + timedelta(hours=1)

    rep_all = query_analytics_report(
        owner_id=user_id,
        start_utc=start_utc,
        end_utc=end_utc,
        granularity="hour",
        include_bots=True,
    )
    assert rep_all["total_clicks"] == 3
    assert rep_all["human_clicks"] == 2
    assert rep_all["bot_clicks"] == 1
    assert rep_all["estimated_unique_visitors"] == 2
    assert len(rep_all["top_links"]) == 1 and rep_all["top_links"][0]["short_code"] == f"eq1-{tag}"

    rep_humans = query_analytics_report(
        owner_id=user_id,
        start_utc=start_utc,
        end_utc=end_utc,
        granularity="hour",
        include_bots=False,
    )
    assert rep_humans["total_clicks"] == 3
    assert rep_humans["human_clicks"] == 2
    assert rep_humans["bot_clicks"] == 1
    assert rep_humans["estimated_unique_visitors"] == 1
    assert [r["name"] for r in rep_humans["referrers"]] == ["github.com"]

    # Bounded analytics pool saturation leaves primary redirect/auth pool responsive
    held = []
    try:
        for _ in range(analytics_db_pool.max_size):
            ctx = get_analytics_db_connection()
            held.append((ctx, ctx.__enter__()))
        with get_db_connection() as primary_conn:
            assert primary_conn.execute("SELECT 1;").fetchone()[0] == 1
    finally:
        for ctx, _conn in held:
            ctx.__exit__(None, None, None)


def test_hotpath_caching_jitter_and_singleflight_coalescing(monkeypatch):
    from app.services import cache as cache_service, shortener as shortener_service
    from app.db import url_repository

    # 1. UA cache returns identical classifications across repeated lookups
    ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/128.0.0.0 Safari/537.36"
    assert classify_user_agent(ua) == classify_user_agent(ua)

    # 2. Downward TTL jitter never exceeds requested TTL / expires_at upper bound
    recorded_ttls = []

    class RecordingRedis:
        def set(self, _key, _val, ex=None):
            recorded_ttls.append(ex)
            return True

    monkeypatch.setattr(cache_service, "redis_client", RecordingRedis())
    assert cache_service.set_cached_url("abc1234", "https://example.com/j", 7200) is True
    assert 7140 <= recorded_ttls[-1] <= 7200

    # 3. Single-flight coalescing avoids redundant DB queries when concurrent misses race
    db_calls = {"count": 0}
    state = {"cached": False}

    def fake_get_entry(_code):
        if state["cached"]:
            return cache_service.CacheLookupResult(hit=True, url="https://example.com/sf", url_id=99)
        return cache_service.CacheLookupResult(hit=False)

    def fake_db_lookup(_code):
        db_calls["count"] += 1
        state["cached"] = True
        return (99, "https://example.com/sf", None, False, False)

    orig_get_entry = cache_service.get_cache_entry
    monkeypatch.setattr(cache_service, "get_cache_entry", fake_get_entry)
    monkeypatch.setattr(cache_service, "set_cached_url", lambda *_a, **_kw: True)
    monkeypatch.setattr(url_repository, "get_url_by_short_code", fake_db_lookup)

    res1 = shortener_service.resolve_short_url_with_meta("sf12345")
    res2 = shortener_service.resolve_short_url_with_meta("sf12345")
    assert res1.original_url == "https://example.com/sf"
    assert res2.cache_hit is True
    assert db_calls["count"] == 1

    # 4. Cache circuit breaker skips repeated socket timeouts and resets when client swaps
    class FailingCacheRedis:
        def __init__(self):
            self.calls = 0

        def get(self, _key):
            self.calls += 1
            raise ConnectionError("redis down")

        def set(self, *_a, **_kw):
            raise ConnectionError("redis down")

    monkeypatch.setattr(cache_service, "get_cache_entry", orig_get_entry)
    failing = FailingCacheRedis()
    monkeypatch.setattr(cache_service, "redis_client", failing)
    first_miss = cache_service.get_cache_entry("cb12345")
    second_miss = cache_service.get_cache_entry("cb12345")
    assert first_miss.hit is False and first_miss.redis_ok is False
    assert second_miss.hit is False and second_miss.redis_ok is False
    assert failing.calls == 1
    assert cache_service.set_negative_cache("cb12345", 30) is False

    # 5. Worker run_forever burst drain drains backlogged batch rounds without blocking
    import app.workers.analytics_worker as worker_mod

    bw = AnalyticsWorker(
        db_conninfo="postgresql://u:p@localhost:5432/db",
        analytics_redis_url="redis://localhost:6379/0",
        consumer_name="burst-test",
    )
    bw.batch_size = 2
    batch_seq = [2, 2, 1]
    seen_calls = []

    def fake_burst_process(*, block_ms=1000, reclaim_pending=True):
        seen_calls.append((block_ms, reclaim_pending))
        if batch_seq:
            return batch_seq.pop(0)
        bw.stop_requested = True
        return 0

    monkeypatch.setattr(bw, "ensure_group", lambda: None)
    monkeypatch.setattr(bw, "process_once", fake_burst_process)
    monkeypatch.setattr(bw, "maybe_prune_retention", lambda *, force=False: 0)
    monkeypatch.setattr(bw, "close", lambda: None)
    monkeypatch.setattr(worker_mod, "_touch_heartbeat", lambda: None)
    bw.run_forever()
    assert seen_calls[:3] == [(1000, True), (0, False), (0, False)]
