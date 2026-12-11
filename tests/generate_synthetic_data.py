"""
Deterministic synthetic dataset generator for isolated Phase 8 benchmarks.

STRICT ISOLATION: Refuses to run against the primary database (`urlshortener`),
primary container (`url-shortener-postgres`), or primary compose project (`url-shortener`).
Uses PostgreSQL COPY FROM STDIN for low-memory, fast bulk loading.
"""

from __future__ import annotations

import argparse
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import random
import subprocess
import tempfile
import time
import uuid

BASE62 = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
DEFAULT_OUTPUT = str(
    Path(tempfile.gettempdir()) / "urlshortener_phase8_manifest.json"
)
SYNTH_PASSWORD = "BenchSynthUser-2026!"

REFERRERS = [
    ("Direct / Unknown", 0.38),
    ("github.com", 0.22),
    ("news.ycombinator.com", 0.14),
    ("docs.example.invalid", 0.12),
    ("search.example.invalid", 0.08),
    ("social.example.invalid", 0.06),
]

CLIENT_PROFILES = [
    ("Chrome", "Windows", "Desktop", False, 0.34),
    ("Chrome", "macOS", "Desktop", False, 0.14),
    ("Safari", "iOS", "Mobile", False, 0.14),
    ("Chrome", "Android", "Mobile", False, 0.12),
    ("Firefox", "Linux", "Desktop", False, 0.07),
    ("Safari", "iOS", "Tablet", False, 0.04),
    ("Edge", "Windows", "Desktop", False, 0.03),
    ("Bot / Automated", "Bot / Automated", "Bot", True, 0.12),
]


def assert_isolated_target(project: str, db_name: str, pg_container: str) -> None:
    if project.strip() in {"url-shortener", "primary", ""}:
        raise SystemExit(f"REFUSING to run against non-isolated project '{project}'.")
    if db_name.strip() == "urlshortener":
        raise SystemExit("REFUSING to target primary database 'urlshortener'.")
    if pg_container.strip() == "url-shortener-postgres":
        raise SystemExit("REFUSING to target primary container 'url-shortener-postgres'.")


def run_psql(pg_container: str, db_name: str, sql: str, user: str = "test_admin") -> str:
    return subprocess.check_output(
        ["docker", "exec", pg_container, "psql", "-U", user, "-d", db_name, "-X", "-q", "-tAc", sql],
        text=True,
    ).strip()


def psql_copy_csv(pg_container: str, db_name: str, table_cols: str, csv_bytes: bytes) -> None:
    proc = subprocess.run(
        [
            "docker",
            "exec",
            "-i",
            pg_container,
            "psql",
            "-U",
            "test_admin",
            "-d",
            db_name,
            "-v",
            "ON_ERROR_STOP=1",
            "-c",
            f"\\copy {table_cols} FROM STDIN WITH (FORMAT csv)",
        ],
        input=csv_bytes,
        capture_output=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"COPY {table_cols} failed ({proc.returncode}): {proc.stderr.decode(errors='replace')}"
        )


def _weighted_choice(rng: random.Random, items: list[tuple]) -> tuple:
    r = rng.random()
    acc = 0.0
    for item in items:
        acc += item[-1]
        if r <= acc:
            return item
    return items[-1]


def _make_base62(idx: int) -> str:
    # Deterministic 7-char Base62 outside reserved words
    chars = []
    n = idx + 10_000_000
    for _ in range(7):
        chars.append(BASE62[n % 62])
        n //= 62
    return "".join(reversed(chars))


def main() -> None:
    parser = argparse.ArgumentParser(description="Isolated synthetic dataset generator")
    parser.add_argument("--project", default="url-shortener-bench")
    parser.add_argument("--db-name", default="test_db")
    parser.add_argument("--urls", type=int, default=10_000)
    parser.add_argument("--events", type=int, default=100_000)
    parser.add_argument("--users", type=int, default=10)
    parser.add_argument("--seed", type=int, default=20261210)
    parser.add_argument("--reset", action="store_true", help="Clear existing isolated test_db rows first")
    parser.add_argument("--manifest", default=DEFAULT_OUTPUT)
    args = parser.parse_args()

    pg_c = f"{args.project}-postgres-1"
    be_c = f"{args.project}-backend-1"
    assert_isolated_target(args.project, args.db_name, pg_c)

    t0 = time.perf_counter()
    rng = random.Random(args.seed)
    now_utc = datetime.now(timezone.utc)

    # Generate one real Argon2id hash inside the isolated backend container
    pw_hash = subprocess.check_output(
        [
            "docker",
            "exec",
            be_c,
            "python",
            "-c",
            f"from app.core.security import hash_password; print(hash_password({SYNTH_PASSWORD!r}))",
        ],
        text=True,
    ).strip()

    if args.reset:
        reset_sql = (
            "DELETE FROM click_events;"
            "DELETE FROM urls;"
            "DELETE FROM user_sessions;"
            "DELETE FROM users;"
            "ALTER SEQUENCE users_id_seq RESTART WITH 1;"
            "ALTER SEQUENCE urls_id_seq RESTART WITH 1;"
            "ALTER SEQUENCE click_events_id_seq RESTART WITH 1;"
        )
        run_psql(pg_c, args.db_name, reset_sql)

    # 1. Seed users
    user_ids: list[int] = []
    user_emails: list[str] = []
    for u_idx in range(args.users):
        email = f"synth_user_{u_idx:02d}@bench.invalid"
        user_emails.append(email)
        uid_str = run_psql(
            pg_c,
            args.db_name,
            (
                "INSERT INTO users (email, password_hash, is_active) "
                f"VALUES ('{email}', '{pw_hash}', TRUE) "
                "ON CONFLICT (email) DO UPDATE SET updated_at = users.updated_at "
                "RETURNING id;"
            ),
        )
        user_ids.append(int(uid_str.splitlines()[0]))

    primary_uid = user_ids[0]

    # 2. Seed URLs via COPY
    url_buf = io.StringIO()
    url_writer = csv.writer(url_buf, lineterminator="\n")
    anon_active_codes: list[str] = []
    primary_active_codes: list[str] = []
    primary_active_ids: list[int] = []
    primary_all_ids: list[int] = []
    expired_codes: list[str] = []
    deactivated_codes: list[str] = []
    deleted_codes: list[str] = []

    base_url_id = int(run_psql(pg_c, args.db_name, "SELECT COALESCE(MAX(id), 0) FROM urls;")) + 1
    hot_target_ids: list[int] = []

    status_counts = {"active": 0, "expired": 0, "deactivated": 0, "deleted": 0}
    ownership_counts = {"anonymous": 0, "owned": 0, "primary_owned": 0}

    for i in range(args.urls):
        uid_row = base_url_id + i
        if i % 10 == 0 and i >= 100:
            short_code = f"s{args.seed % 10000}-alias-{i:06d}"
        else:
            short_code = _make_base62(uid_row + args.seed % 1000)

        created_at = now_utc - timedelta(days=rng.randint(15, 60), minutes=rng.randint(0, 1440))
        updated_at = created_at

        # 40% anonymous, 60% owned (primary user owns 25% of all URLs)
        r_own = rng.random()
        if r_own < 0.40:
            owner_id = None
            ownership_counts["anonymous"] += 1
        elif r_own < 0.65:
            owner_id = primary_uid
            ownership_counts["owned"] += 1
            ownership_counts["primary_owned"] += 1
        else:
            owner_id = rng.choice(user_ids[1:] if len(user_ids) > 1 else user_ids)
            ownership_counts["owned"] += 1

        # Status mix: 75% active, 10% expired, 10% deactivated (owned), 5% deleted (owned)
        r_status = rng.random()
        expires_at = None
        deactivated_at = None
        deleted_at = None
        if r_status < 0.75:
            status = "active"
            if rng.random() < 0.35:
                expires_at = now_utc + timedelta(days=rng.randint(7, 180))
        elif r_status < 0.85:
            status = "expired"
            expires_at = created_at + timedelta(days=rng.randint(1, 7))
            if expires_at >= now_utc:
                expires_at = now_utc - timedelta(hours=1)
        elif r_status < 0.95 and owner_id is not None:
            status = "deactivated"
            deactivated_at = now_utc - timedelta(days=rng.randint(1, 5))
        elif owner_id is not None:
            status = "deleted"
            deactivated_at = now_utc - timedelta(days=rng.randint(1, 5))
            deleted_at = deactivated_at
        else:
            status = "expired"
            expires_at = created_at + timedelta(days=2)
            if expires_at >= now_utc:
                expires_at = now_utc - timedelta(hours=1)

        status_counts[status] += 1

        dest = f"https://bench.example.invalid/item/{i}?campaign=synth_{i % 25}"
        title = f"Synthetic Campaign {i:05d}" if owner_id is not None else None

        url_writer.writerow(
            [
                uid_row,
                short_code,
                dest,
                created_at.isoformat(),
                expires_at.isoformat() if expires_at else None,
                owner_id,
                title,
                updated_at.isoformat(),
                deactivated_at.isoformat() if deactivated_at else None,
                deleted_at.isoformat() if deleted_at else None,
            ]
        )

        if owner_id == primary_uid:
            primary_all_ids.append(uid_row)
            if status == "active":
                primary_active_codes.append(short_code)
                primary_active_ids.append(uid_row)
        elif owner_id is None and status == "active":
            anon_active_codes.append(short_code)

        if status == "expired" and len(expired_codes) < 50:
            expired_codes.append(short_code)
        elif status == "deactivated" and len(deactivated_codes) < 50:
            deactivated_codes.append(short_code)
        elif status == "deleted" and len(deleted_codes) < 50:
            deleted_codes.append(short_code)

        if owner_id == primary_uid and status == "active" and len(hot_target_ids) < 25:
            hot_target_ids.append(uid_row)

    # Guarantee at least a few primary_all_ids exist
    assert primary_active_ids and anon_active_codes, "Synthetic URLs missing active codes"
    psql_copy_csv(
        pg_c,
        args.db_name,
        "urls (id, short_code, original_url, created_at, expires_at, owner_id, title, updated_at, deactivated_at, deleted_at)",
        url_buf.getvalue().encode("utf-8"),
    )
    run_psql(pg_c, args.db_name, "SELECT setval('urls_id_seq', (SELECT MAX(id) FROM urls));")

    # 3. Seed click_events in chunks of 25,000 so memory stays bounded
    # Weight 85% of events onto primary_uid links so /api/v1/analytics/overview scans ~85k+ rows at 100k scale
    other_url_pool = [i for i in range(base_url_id, base_url_id + args.urls)]
    chunk_size = 25_000
    written_events = 0
    visitor_hashes_pool = [
        hashlib.sha256(f"synth-visitor-{v}".encode("utf-8")).hexdigest()
        for v in range(4000)
    ]

    while written_events < args.events:
        batch_n = min(chunk_size, args.events - written_events)
        ev_buf = io.StringIO()
        ev_writer = csv.writer(ev_buf, lineterminator="\n")
        for j in range(batch_n):
            seq_idx = written_events + j
            r_dest = rng.random()
            if r_dest < 0.50:
                # Hot head among primary user's links
                url_id = rng.choice(hot_target_ids)
            elif r_dest < 0.85:
                url_id = rng.choice(primary_all_ids)
            else:
                url_id = rng.choice(other_url_pool)

            # Distributed over last 29 days (fits default 30d analytics range + 7d heavy tail)
            day_offset = int((rng.random() ** 1.4) * 29)
            occurred_at = now_utc - timedelta(
                days=day_offset,
                seconds=rng.randint(0, 86399),
            )
            vh = visitor_hashes_pool[rng.randint(0, len(visitor_hashes_pool) - 1)]
            ref = _weighted_choice(rng, REFERRERS)[0]
            browser, os_name, device, is_bot, _ = _weighted_choice(rng, CLIENT_PROFILES)
            ev_uuid = str(uuid.UUID(int=(args.seed << 64) + seq_idx + 1))

            ev_writer.writerow(
                [
                    ev_uuid,
                    url_id,
                    occurred_at.isoformat(),
                    occurred_at.isoformat(),
                    vh,
                    ref,
                    browser,
                    os_name,
                    device,
                    "true" if is_bot else "false",
                ]
            )
        psql_copy_csv(
            pg_c,
            args.db_name,
            "click_events (event_id, url_id, occurred_at, received_at, visitor_hash, referrer_host, browser, os, device, is_bot)",
            ev_buf.getvalue().encode("utf-8"),
        )
        written_events += batch_n

    run_psql(pg_c, args.db_name, "ANALYZE urls; ANALYZE click_events; ANALYZE users;")
    elapsed_s = round(time.perf_counter() - t0, 3)

    db_stats = run_psql(
        pg_c,
        args.db_name,
        (
            "SELECT "
            "(SELECT count(*) FROM urls) || '|' || "
            "(SELECT count(*) FROM click_events) || '|' || "
            "pg_size_pretty(pg_total_relation_size('urls')) || '|' || "
            "pg_size_pretty(pg_total_relation_size('click_events')) || '|' || "
            "pg_size_pretty(pg_database_size(current_database()));"
        ),
    )
    total_urls_db, total_events_db, urls_sz, events_sz, db_sz = db_stats.split("|")

    manifest = {
        "seed": args.seed,
        "generated_in_sec": elapsed_s,
        "urls_requested": args.urls,
        "events_requested": args.events,
        "total_urls_in_db": int(total_urls_db),
        "total_events_in_db": int(total_events_db),
        "storage": {
            "urls_total": urls_sz,
            "click_events_total": events_sz,
            "database_total": db_sz,
        },
        "ownership_distribution": ownership_counts,
        "status_distribution": status_counts,
        "primary_user": {
            "id": primary_uid,
            "email": user_emails[0],
            "password": SYNTH_PASSWORD,
        },
        "sample_codes": {
            "anon_active": anon_active_codes[:500],
            "primary_active": primary_active_codes[:200],
            "hot_primary_code": primary_active_codes[0],
            "expired": expired_codes[:20],
            "deactivated": deactivated_codes[:20],
            "deleted": deleted_codes[:20],
        },
    }

    manifest_path = Path(args.manifest)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    summary = {k: v for k, v in manifest.items() if k != "sample_codes"}
    summary["sample_code_counts"] = {k: len(v) for k, v in manifest["sample_codes"].items()}
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
