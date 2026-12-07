import logging
import math
import secrets
import time
from datetime import datetime, timedelta, timezone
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
) -> datetime:
    if owner_id is None and title is None:
        return url_repository.insert_short_url(
            short_code=short_code,
            original_url=original_url,
            expires_at=expires_at,
        )
    return url_repository.insert_short_url(
        short_code=short_code,
        original_url=original_url,
        expires_at=expires_at,
        owner_id=owner_id,
        title=title,
    )


def _sync_cache_after_create(
    *,
    short_code: str,
    original_url: str,
    cache_ttl: int,
    expires_at: Optional[datetime],
    owner_id: Optional[int],
) -> None:
    """
    Immutable anonymous links use Redis positive + negative cache.
    Mutable account-owned links bypass positive cache for strict consistency,
    clearing any stale negative-cache sentinel on creation.
    """
    if owner_id is None:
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

    if custom_alias is not None:
        try:
            created_at = _insert_link_record(
                short_code=custom_alias,
                original_url=original_url,
                expires_at=expires_at,
                owner_id=owner_id,
                title=title,
            )
        except UniqueViolation as exc:
            logger.info("Custom alias conflict: alias=%s", custom_alias)
            raise AliasConflictError() from exc

        _sync_cache_after_create(
            short_code=custom_alias,
            original_url=original_url,
            cache_ttl=cache_ttl,
            expires_at=expires_at,
            owner_id=owner_id,
        )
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
            created_at = _insert_link_record(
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
            )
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

    raise ShortCodeGenerationError()


def resolve_short_url(short_code: str) -> Tuple[str, bool]:
    """
    Resolve a short code or alias.
    - Immutable anonymous links use Redis positive + negative cache-aside.
    - Mutable account-owned links bypass positive cache and always read authoritative PostgreSQL state.
    Returns (original_url, cache_hit). Raises ShortLinkNotFoundError if missing, disabled, or expired.
    """
    entry = cache_service.get_cache_entry(short_code)
    if entry.hit:
        if entry.is_negative:
            logger.info("NEGATIVE CACHE HIT: %s", short_code)
            raise ShortLinkNotFoundError()
        if entry.expires_at_ts is not None and time.time() >= entry.expires_at_ts:
            logger.info("Cached short code %s has reached expiration boundary.", short_code)
            raise ShortLinkNotFoundError()
        if entry.url:
            logger.info("CACHE HIT: %s -> %s", short_code, sanitize_url_for_log(entry.url))
            return entry.url, True

    logger.info("CACHE MISS: %s. Querying PostgreSQL...", short_code)
    row = url_repository.get_url_by_short_code(short_code)
    if not row:
        cache_service.set_negative_cache(short_code, settings.CACHE_NEGATIVE_TTL_SECONDS)
        raise ShortLinkNotFoundError()

    if len(row) == 2:
        original_url, expires_at = row
        is_owned = False
        is_disabled = False
    else:
        original_url, expires_at, is_owned, is_disabled = row

    if is_disabled:
        logger.info("Short code %s is deactivated or deleted.", short_code)
        cache_service.set_negative_cache(short_code, settings.CACHE_NEGATIVE_TTL_SECONDS)
        raise ShortLinkNotFoundError()

    if expires_at is not None:
        now_utc = datetime.now(timezone.utc)
        if now_utc >= expires_at:
            logger.info("Short code %s has expired.", short_code)
            cache_service.set_negative_cache(short_code, settings.CACHE_NEGATIVE_TTL_SECONDS)
            raise ShortLinkNotFoundError()
        remaining_floor = math.floor((expires_at - now_utc).total_seconds())
        cache_ttl = min(remaining_floor, settings.DEFAULT_CACHE_TTL_SECONDS)
    else:
        cache_ttl = settings.DEFAULT_CACHE_TTL_SECONDS

    if not is_owned and cache_ttl >= 1:
        cache_service.set_cached_url(
            short_code,
            original_url,
            cache_ttl,
            expires_at=expires_at,
        )
    return original_url, False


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
        raise ShortLinkNotFoundError("Short link not found")

    cache_service.delete_cache_entry(short_code)
    logger.info("Updated owned link %s (owner=%s)", short_code, owner_id)
    return _to_owned_link_response(updated, datetime.now(timezone.utc))


def delete_user_link(*, short_code: str, owner_id: int) -> None:
    """Soft-delete an owned link while permanently retaining its alias and clearing cache."""
    deleted = url_repository.soft_delete_owned_link(short_code, owner_id)
    if not deleted:
        raise ShortLinkNotFoundError("Short link not found")

    cache_service.delete_cache_entry(short_code)
    logger.info("Soft-deleted owned link %s (owner=%s)", short_code, owner_id)
