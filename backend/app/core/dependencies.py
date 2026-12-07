from typing import Optional
from urllib.parse import urlparse

from fastapi import Depends, Request, Response

from app.core.config import settings
from app.core.exceptions import AuthenticationError, CSRFError
from app.core.security import hash_session_token, verify_csrf_token
from app.services.auth import AuthenticatedSession, resolve_session_token


def _origin_from_header(header_value: Optional[str]) -> Optional[str]:
    if not header_value:
        return None
    parsed = urlparse(header_value.strip())
    if parsed.scheme in {"http", "https"} and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}"
    return None


def validate_same_origin_headers(request: Request) -> None:
    """
    Validate Origin (preferred) and Referer headers when present, blocking cross-origin
    state-changing requests even if browser cookie/CORS policies are probed.
    """
    origin_hdr = request.headers.get("Origin")
    if origin_hdr is not None:
        parsed_origin = _origin_from_header(origin_hdr)
        if not parsed_origin or parsed_origin not in settings.allowed_origins_set:
            raise CSRFError("Cross-origin request rejected.")
        return

    referer_hdr = request.headers.get("Referer")
    if referer_hdr is not None:
        parsed_referer = _origin_from_header(referer_hdr)
        if not parsed_referer or parsed_referer not in settings.allowed_origins_set:
            raise CSRFError("Cross-origin referer rejected.")


def set_no_store_headers(response: Response) -> None:
    """Ensure sensitive auth and owned-link responses are never cached by browsers or proxies."""
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, private"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"


def get_optional_auth(request: Request) -> Optional[AuthenticatedSession]:
    """Return active AuthenticatedSession from the HttpOnly cookie, or None."""
    raw_token = request.cookies.get(settings.SESSION_COOKIE_NAME)
    if not raw_token:
        return None
    return resolve_session_token(raw_token)


def get_optional_raw_token_hash(request: Request) -> Optional[str]:
    """Hash any incoming session cookie token (for rotation cleanup even if expired)."""
    raw_token = request.cookies.get(settings.SESSION_COOKIE_NAME)
    if not raw_token:
        return None
    return hash_session_token(raw_token)


def get_required_auth(
    auth: Optional[AuthenticatedSession] = Depends(get_optional_auth),
) -> AuthenticatedSession:
    """Require an active authenticated session (HTTP 401 otherwise)."""
    if auth is None:
        raise AuthenticationError()
    return auth


def require_authenticated_csrf(
    request: Request,
    auth: AuthenticatedSession = Depends(get_required_auth),
) -> AuthenticatedSession:
    """Require active authentication, same-origin headers, and valid session-bound CSRF token."""
    validate_same_origin_headers(request)
    token = request.headers.get("X-CSRF-Token")
    if not verify_csrf_token(
        token,
        session_id=auth.session_id,
        csrf_secret=auth.csrf_secret,
    ):
        raise CSRFError()
    return auth


def require_pre_or_session_csrf(
    request: Request,
    auth: Optional[AuthenticatedSession] = Depends(get_optional_auth),
) -> Optional[AuthenticatedSession]:
    """
    Protect login and registration against CSRF:
    - If authenticated cookie is present, require session-bound CSRF token.
    - Otherwise require pre-session HttpOnly nonce + signed pre-session CSRF token.
    """
    validate_same_origin_headers(request)
    token = request.headers.get("X-CSRF-Token")
    if auth is not None:
        if not verify_csrf_token(
            token,
            session_id=auth.session_id,
            csrf_secret=auth.csrf_secret,
        ):
            raise CSRFError()
        return auth

    pre_nonce = request.cookies.get(settings.PRE_CSRF_COOKIE_NAME)
    if not verify_csrf_token(token, pre_nonce=pre_nonce):
        raise CSRFError()
    return None


def require_csrf_if_authenticated(
    request: Request,
    auth: Optional[AuthenticatedSession] = Depends(get_optional_auth),
) -> Optional[AuthenticatedSession]:
    """
    For /api/v1/shorten:
    - Anonymous API callers remain backward-compatible (origin verified if sent).
    - Authenticated browser sessions MUST supply a valid session-bound CSRF token.
    """
    validate_same_origin_headers(request)
    if auth is not None:
        token = request.headers.get("X-CSRF-Token")
        if not verify_csrf_token(
            token,
            session_id=auth.session_id,
            csrf_secret=auth.csrf_secret,
        ):
            raise CSRFError()
    return auth
