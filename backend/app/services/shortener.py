from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
import math
import secrets
import threading
import time
from typing import Optional, Tuple

from psycopg.errors import UniqueViolation

from app.core.alias_validator import RESERVED_ALIASES
from app.core.config import settings
from app.core.exceptions import (
    AliasConflictError,
    ShortCodeGenerationError,
    ShortLinkNotFoundError,
)
from app.core.logging import sanitize_url_for_log
from app.core.metrics import (
    REDIRECTS_TOTAL,
    SECURITY_REJECTIONS_TOTAL,
    SHORTEN_REQUESTS_TOTAL,
)
from app.db import url_repository
from app.schemas.url import (
    LinkCountsResponse,
    OwnedLinkResponse,
    OwnedLinksListResponse,
    PatchLinkRequest,
    ShortenResponse,
)
from app.services import cache as cache_service

logger = logging.getLogger("url_shortener")

BASE62_ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
# Fixed striped mutex array for single-flight coalescing on cold cache misses.
_MISS_COALESCE_STRIPES = 256
_miss_locks = tuple(threading.Lock() for _ in range(_MISS_COALESCE_STRIPES))


def generate_short_code(length: int = settings.SHORT_CODE_LENGTH) -> str:
    """Generate a cryptographically random Base62 short code outside reserved namespaces."""
    while True:
        candidate = "".join(secrets.choice(BASE62_ALPHABET) for _ in range(length))
        if candidate.lower() not in RESERVED_ALIASES:
            return candidate


def _insert_link_record(
    *,
    short_code: str,
    original_url: str,
    expires_at: Optional[datetime],
    owner_id: Optional[int],
    title: Optional[str],
) -> Tuple[Optional[int], datetime]:
    if owner_id is None and title is None:
        created_at = url_repository.insert_short_url(
            short_code=short_code,
            original_url=original_url,
            expires_at=expires_at,
        )
    else:
        created_at = url_repository.insert_short_url(
            short_code=short_code,
            original_url=original_url,
            expires_at=expires_at,
            owner_id=owner_id,
            title=title,
        )
    consume_fn = getattr(url_repository, "consume_last_inserted_id", None)
    url_id = consume_fn() if callable(consume_fn) else None
    return url_id, created_at


def _sync_cache_after_create(
    *,
    short_code: str,
    original_url: str,
    cache_ttl: int,
    expires_at: Optional[datetime],
    owner_id: Optional[int],
    url_id: Optional[int] = None,
) -> None:
    """
    Immutable anonymous links use Redis positive + negative cache.
    Mutable account-owned links bypass positive cache for strict consistency,
    clearing any stale negative-cache sentinel on creation.
    """
    if owner_id is None:
        if url_id is not None:
            cache_service.set_cached_url(
                short_code,
                original_url,
                cache_ttl,
                expires_at=expires_at,
                url_id=url_id,
            )
        else:
            cache_service.set_cached_url(
                short_code,
                original_url,
                cache_ttl,
                expires_at=expires_at,
            )
    else:
        cache_service.delete_cache_entry(short_code)


def create_short_url(
    original_url: str,
    expires_in_minutes: Optional[int],
    custom_alias: Optional[str] = None,
    owner_id: Optional[int] = None,
    title: Optional[str] = None,
) -> ShortenResponse:
    """
    Create a short URL (anonymous or user-owned) using either a validated custom alias
    (HTTP 409 on conflict) or a randomly generated 7-character Base62 code.
    """
    expires_at: Optional[datetime] = None
    cache_ttl = settings.DEFAULT_CACHE_TTL_SECONDS

    if expires_in_minutes is not None:
        now_utc = datetime.now(timezone.utc)
        expires_at = now_utc + timedelta(minutes=expires_in_minutes)
        cache_ttl = min(expires_in_minutes * 60, settings.DEFAULT_CACHE_TTL_SECONDS)

    mode_label = "authenticated" if owner_id is not None else "anonymous"

    if custom_alias is not None:
        try:
            url_id, created_at = _insert_link_record(
                short_code=custom_alias,
                original_url=original_url,
                expires_at=expires_at,
                owner_id=owner_id,
                title=title,
            )
        except UniqueViolation as exc:
            SHORTEN_REQUESTS_TOTAL.labels(
                mode=mode_label, alias_type="custom", outcome="alias_conflict"
            ).inc()
            logger.info("Custom alias conflict: alias=%s", custom_alias)
            raise AliasConflictError() from exc

        _sync_cache_after_create(
            short_code=custom_alias,
            original_url=original_url,
            cache_ttl=cache_ttl,
            expires_at=expires_at,
            owner_id=owner_id,
            url_id=url_id,
        )
        SHORTEN_REQUESTS_TOTAL.labels(mode=mode_label, alias_type="custom", outcome="created").inc()
        logger.info(
            "Created custom alias %s (owned=%s) -> %s",
            custom_alias,
            owner_id is not None,
            sanitize_url_for_log(original_url),
        )
        return ShortenResponse(
            short_code=custom_alias,
            short_url=f"{settings.SHORT_BASE_URL}/{custom_alias}",
            original_url=original_url,
            title=title,
            created_at=created_at,
            expires_at=expires_at,
            is_owned=owner_id is not None,
        )

    for _ in range(settings.MAX_SHORT_CODE_RETRIES):
        short_code = generate_short_code()
        try:
            url_id, created_at = _insert_link_record(
                short_code=short_code,
                original_url=original_url,
                expires_at=expires_at,
                owner_id=owner_id,
                title=title,
            )
            _sync_cache_after_create(
                short_code=short_code,
                original_url=original_url,
                cache_ttl=cache_ttl,
                expires_at=expires_at,
                owner_id=owner_id,
                url_id=url_id,
            )
            SHORTEN_REQUESTS_TOTAL.labels(
                mode=mode_label, alias_type="random", outcome="created"
            ).inc()
            logger.info(
                "Created short URL %s (owned=%s) -> %s",
                short_code,
                owner_id is not None,
                sanitize_url_for_log(original_url),
            )
            return ShortenResponse(
                short_code=short_code,
                short_url=f"{settings.SHORT_BASE_URL}/{short_code}",
                original_url=original_url,
                title=title,
                created_at=created_at,
                expires_at=expires_at,
                is_owned=owner_id is not None,
            )
        except UniqueViolation:
            logger.warning("Short code collision on %s. Retrying...", short_code)
            continue

    SHORTEN_REQUESTS_TOTAL.labels(
        mode=mode_label, alias_type="random", outcome="generation_failed"
    ).inc()
    raise ShortCodeGenerationError()


@dataclass(frozen=True)
class ResolvedRedirect:
    url_id: Optional[int]
    original_url: str
    cache_hit: bool


def _backfill_legacy_cache_url_id(short_code: str, entry: cache_service.CacheLookupResult) -> Optional[int]:
    if not settings.ANALYTICS_ENABLED:
        return None
    try:
        url_id = url_repository.get_url_id_by_short_code(short_code)
    except Exception:
        return None
    if url_id is not None and entry.url:
        now_ts = time.time()
        if entry.expires_at_ts is None:
            ttl = settings.DEFAULT_CACHE_TTL_SECONDS
            exp_dt = None
        else:
            remaining = math.floor(entry.expires_at_ts - now_ts)
            ttl = min(remaining, settings.DEFAULT_CACHE_TTL_SECONDS)
            exp_dt = datetime.fromtimestamp(entry.expires_at_ts, tz=timezone.utc)
        if ttl >= 1:
            cache_service.set_cached_url(
                short_code,
                entry.url,
                ttl,
                expires_at=exp_dt,
                url_id=url_id,
            )
    return url_id


def _consume_cached_entry(short_code: str, entry: cache_service.CacheLookupResult) -> Optional[ResolvedRedirect]:
    if not entry.hit:
        return None
    if entry.is_negative:
        REDIRECTS_TOTAL.labels(link_type="unknown", cache_outcome="negative_hit", outcome="not_found").inc()
        logger.debug("NEGATIVE CACHE HIT: %s", short_code)
        raise ShortLinkNotFoundError()
    if entry.expires_at_ts is not None and time.time() >= entry.expires_at_ts:
        REDIRECTS_TOTAL.labels(link_type="anonymous", cache_outcome="positive_hit", outcome="expired").inc()
        logger.debug("Cached short code %s has reached expiration boundary.", short_code)
        raise ShortLinkNotFoundError()
    if entry.url:
        url_id = entry.url_id
        if url_id is None:
            url_id = _backfill_legacy_cache_url_id(short_code, entry)
        REDIRECTS_TOTAL.labels(link_type="anonymous", cache_outcome="positive_hit", outcome="redirected").inc()
        logger.debug("CACHE HIT: %s -> %s", short_code, sanitize_url_for_log(entry.url))
        return ResolvedRedirect(url_id=url_id, original_url=entry.url, cache_hit=True)
    return None


def resolve_short_url_with_meta(short_code: str) -> ResolvedRedirect:
    """
    Resolve a short code or alias and return stable url_id + destination + cache flag.
    - Immutable anonymous links use Redis positive + negative cache-aside with striped
      single-flight miss coalescing.
    - Mutable account-owned links bypass positive cache and read PostgreSQL directly.
    """
    entry = cache_service.get_cache_entry(short_code)
    cached_res = _consume_cached_entry(short_code, entry)
    if cached_res is not None:
        return cached_res

    lock = _miss_locks[hash(short_code) % _MISS_COALESCE_STRIPES]
    with lock:
        if entry.redis_ok:
            # Re-check cache after acquiring stripe lock in case a concurrent miss populated it.
            recheck = cache_service.get_cache_entry(short_code)
            cached_res = _consume_cached_entry(short_code, recheck)
            if cached_res is not None:
                return cached_res
            redis_healthy = recheck.redis_ok
        else:
            redis_healthy = False

        logger.info("CACHE MISS: %s. Querying PostgreSQL...", short_code)
        miss_label = "miss" if redis_healthy else "redis_unavailable"
        row = url_repository.get_url_by_short_code(short_code)
        if not row:
            if redis_healthy:
                cache_service.set_negative_cache(short_code, settings.CACHE_NEGATIVE_TTL_SECONDS)
            REDIRECTS_TOTAL.labels(link_type="unknown", cache_outcome=miss_label, outcome="not_found").inc()
            raise ShortLinkNotFoundError()

        url_id: Optional[int] = None
        if len(row) == 2:
            original_url, expires_at = row
            is_owned = False
            is_disabled = False
        elif len(row) == 4:
            original_url, expires_at, is_owned, is_disabled = row
        else:
            url_id, original_url, expires_at, is_owned, is_disabled = row

        link_type = "owned" if is_owned else "anonymous"

        if is_disabled:
            logger.debug("Short code %s is deactivated or deleted.", short_code)
            if redis_healthy:
                cache_service.set_negative_cache(short_code, settings.CACHE_NEGATIVE_TTL_SECONDS)
            REDIRECTS_TOTAL.labels(link_type=link_type, cache_outcome=miss_label, outcome="disabled").inc()
            raise ShortLinkNotFoundError()

        if expires_at is not None:
            now_utc = datetime.now(timezone.utc)
            if now_utc >= expires_at:
                logger.debug("Short code %s has expired.", short_code)
                if redis_healthy:
                    cache_service.set_negative_cache(short_code, settings.CACHE_NEGATIVE_TTL_SECONDS)
                REDIRECTS_TOTAL.labels(link_type=link_type, cache_outcome=miss_label, outcome="expired").inc()
                raise ShortLinkNotFoundError()
            remaining_floor = math.floor((expires_at - now_utc).total_seconds())
            cache_ttl = min(remaining_floor, settings.DEFAULT_CACHE_TTL_SECONDS)
        else:
            cache_ttl = settings.DEFAULT_CACHE_TTL_SECONDS

        if redis_healthy and not is_owned and cache_ttl >= 1:
            if url_id is not None:
                cache_service.set_cached_url(
                    short_code,
                    original_url,
                    cache_ttl,
                    expires_at=expires_at,
                    url_id=url_id,
                )
            else:
                cache_service.set_cached_url(
                    short_code,
                    original_url,
                    cache_ttl,
                    expires_at=expires_at,
                )
        REDIRECTS_TOTAL.labels(link_type=link_type, cache_outcome=miss_label, outcome="redirected").inc()
        return ResolvedRedirect(url_id=url_id, original_url=original_url, cache_hit=False)


def resolve_short_url(short_code: str) -> Tuple[str, bool]:
    """Backward-compatible wrapper returning (original_url, cache_hit)."""
    resolved = resolve_short_url_with_meta(short_code)
    return resolved.original_url, resolved.cache_hit


def _to_owned_link_response(row: dict, now_utc: datetime) -> OwnedLinkResponse:
    expires_at = row["expires_at"]
    deactivated_at = row["deactivated_at"]
    if deactivated_at is not None:
        link_status = "deactivated"
    elif expires_at is not None and now_utc >= expires_at:
        link_status = "expired"
    else:
        link_status = "active"

    return OwnedLinkResponse(
        short_code=row["short_code"],
        short_url=f"{settings.SHORT_BASE_URL}/{row['short_code']}",
        original_url=row["original_url"],
        title=row["title"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        expires_at=expires_at,
        deactivated_at=deactivated_at,
        status=link_status,
    )


def list_user_links(
    *,
    owner_id: int,
    page: int,
    page_size: int,
    search: Optional[str],
    status_filter: str,
    sort_by: str,
    sort_order: str,
) -> OwnedLinksListResponse:
    """List paginated links belonging strictly to owner_id."""
    result = url_repository.list_owned_links(
        owner_id=owner_id,
        page=page,
        page_size=page_size,
        search=search,
        status_filter=status_filter,
        sort_by=sort_by,
        sort_order=sort_order,
    )
    now_utc = datetime.now(timezone.utc)
    total = result["total"]
    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1
    return OwnedLinksListResponse(
        items=[_to_owned_link_response(r, now_utc) for r in result["items"]],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
        counts=LinkCountsResponse(**result["counts"]),
    )


def get_user_link(*, short_code: str, owner_id: int) -> OwnedLinkResponse:
    """Fetch a single owned non-deleted link or raise 404."""
    row = url_repository.get_owned_link(short_code, owner_id)
    if not row:
        SECURITY_REJECTIONS_TOTAL.labels(category="link_not_owned_or_missing").inc()
        raise ShortLinkNotFoundError("Short link not found")
    return _to_owned_link_response(row, datetime.now(timezone.utc))


def patch_user_link(
    *,
    short_code: str,
    owner_id: int,
    payload: PatchLinkRequest,
) -> OwnedLinkResponse:
    """Update owned link attributes and invalidate any cached entry safely."""
    fields = payload.model_fields_set
    update_title = "title" in fields
    update_expires_at = "expires_in_minutes" in fields or bool(payload.clear_expiration)
    new_expires_at: Optional[datetime] = None
    if payload.expires_in_minutes is not None:
        new_expires_at = datetime.now(timezone.utc) + timedelta(minutes=payload.expires_in_minutes)

    updated = url_repository.update_owned_link(
        short_code=short_code,
        owner_id=owner_id,
        update_title=update_title,
        title=payload.title,
        original_url=str(payload.url) if payload.url is not None else None,
        update_expires_at=update_expires_at,
        expires_at=new_expires_at,
        update_deactivated_at="is_active" in fields,
        is_active=payload.is_active,
    )
    if not updated:
        SECURITY_REJECTIONS_TOTAL.labels(category="link_not_owned_or_missing").inc()
        raise ShortLinkNotFoundError("Short link not found")

    cache_service.delete_cache_entry(short_code)
    logger.info("Updated owned link %s (owner=%s)", short_code, owner_id)
    return _to_owned_link_response(updated, datetime.now(timezone.utc))


def delete_user_link(*, short_code: str, owner_id: int) -> None:
    """Soft-delete an owned link while permanently retaining its alias and clearing cache."""
    deleted = url_repository.soft_delete_owned_link(short_code, owner_id)
    if not deleted:
        SECURITY_REJECTIONS_TOTAL.labels(category="link_not_owned_or_missing").inc()
        raise ShortLinkNotFoundError("Short link not found")

    cache_service.delete_cache_entry(short_code)
    logger.info("Soft-deleted owned link %s (owner=%s)", short_code, owner_id)
