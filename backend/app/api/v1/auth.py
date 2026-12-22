import hmac
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from app.core.config import settings
from app.core.dependencies import (
    get_optional_auth,
    get_optional_raw_token_hash,
    get_required_auth,
    require_authenticated_csrf,
    require_pre_or_session_csrf,
    set_no_store_headers,
)
from app.core.logging import hash_ip_for_log
from app.core.metrics import AUTH_EVENTS_TOTAL
from app.core.rate_limiter import enforce_rate_limit, extract_client_ip, rate_limit
from app.core.security import (
    generate_pre_csrf_nonce,
    issue_pre_csrf_token,
    issue_session_csrf_token,
)
from app.db import auth_repository
from app.schemas.auth import (
    AuthStatusResponse,
    ChangePasswordRequest,
    CsrfResponse,
    LoginRequest,
    MessageResponse,
    RegisterRequest,
    SessionItemResponse,
    SessionsListResponse,
    UserResponse,
)
from app.services import auth as auth_service

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def _auth_mode() -> str:
    return "production" if settings.is_production else "local_dev"


def _registration_mode() -> str:
    return settings.REGISTRATION_MODE


def _set_session_cookie(response: Response, raw_token: str) -> None:
    response.set_cookie(
        key=settings.SESSION_COOKIE_NAME,
        value=raw_token,
        max_age=settings.SESSION_IDLE_TTL_SECONDS,
        path="/",
        httponly=True,
        secure=settings.effective_cookie_secure,
        samesite=settings.COOKIE_SAMESITE,
    )


def _clear_session_cookie(response: Response) -> None:
    response.delete_cookie(
        key=settings.SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        secure=settings.effective_cookie_secure,
        samesite=settings.COOKIE_SAMESITE,
    )


def _ensure_pre_csrf_cookie(request: Request, response: Response) -> str:
    existing = request.cookies.get(settings.PRE_CSRF_COOKIE_NAME)
    nonce = existing if existing and len(existing) >= 16 else generate_pre_csrf_nonce()
    if nonce != existing:
        response.set_cookie(
            key=settings.PRE_CSRF_COOKIE_NAME,
            value=nonce,
            max_age=settings.CSRF_TOKEN_TTL_SECONDS,
            path="/",
            httponly=True,
            secure=settings.effective_cookie_secure,
            samesite=settings.COOKIE_SAMESITE,
        )
    return issue_pre_csrf_token(nonce)


def _clear_pre_csrf_cookie(response: Response) -> None:
    response.delete_cookie(
        key=settings.PRE_CSRF_COOKIE_NAME,
        path="/",
        httponly=True,
        secure=settings.effective_cookie_secure,
        samesite=settings.COOKIE_SAMESITE,
    )


@router.get("/csrf", response_model=CsrfResponse)
def get_csrf_token(
    request: Request,
    response: Response,
    auth: Optional[auth_service.AuthenticatedSession] = Depends(get_optional_auth),
):
    """Issue a time-bounded CSRF token tied to the current session or pre-login nonce."""
    set_no_store_headers(response)
    if auth is not None:
        return CsrfResponse(
            csrf_token=issue_session_csrf_token(auth.session_id, auth.csrf_secret)
        )
    return CsrfResponse(csrf_token=_ensure_pre_csrf_cookie(request, response))


@router.get("/me", response_model=AuthStatusResponse)
def get_current_auth(
    request: Request,
    response: Response,
    auth: Optional[auth_service.AuthenticatedSession] = Depends(get_optional_auth),
):
    """Return current session status and CSRF token cleanly without caching."""
    set_no_store_headers(response)
    if auth is None:
        if settings.SESSION_COOKIE_NAME in request.cookies:
            _clear_session_cookie(response)
        csrf_token = _ensure_pre_csrf_cookie(request, response)
        return AuthStatusResponse(
            authenticated=False,
            user=None,
            csrf_token=csrf_token,
            auth_mode=_auth_mode(),
            registration_mode=_registration_mode(),
        )

    csrf_token = issue_session_csrf_token(auth.session_id, auth.csrf_secret)
    return AuthStatusResponse(
        authenticated=True,
        user=UserResponse(email=auth.email, created_at=auth.user_created_at),
        csrf_token=csrf_token,
        auth_mode=_auth_mode(),
        registration_mode=_registration_mode(),
    )


@router.post(
    "/register",
    response_model=AuthStatusResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[
        Depends(
            rate_limit(
                scope="auth_register",
                limit=settings.RATE_LIMIT_AUTH_REGISTER_LIMIT,
                window_seconds=settings.RATE_LIMIT_AUTH_REGISTER_WINDOW_SECONDS,
                fail_closed=True,
            )
        )
    ],
)
def register(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    _csrf=Depends(require_pre_or_session_csrf),
):
    """Create a new local account with Argon2id hashing and rotated opaque session."""
    set_no_store_headers(response)
    if settings.REGISTRATION_MODE == "disabled":
        AUTH_EVENTS_TOTAL.labels(action="register", outcome="disabled").inc()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Public registration is disabled for this deployment.",
        )
    if settings.REGISTRATION_MODE == "invite_only":
        expected_code = (settings.REGISTRATION_INVITE_CODE or "").strip()
        supplied_code = (payload.invite_code or "").strip()
        if not expected_code or not hmac.compare_digest(
            supplied_code.encode("utf-8"), expected_code.encode("utf-8")
        ):
            AUTH_EVENTS_TOTAL.labels(action="register", outcome="invite_rejected").inc()
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="A valid invitation code is required to create an account.",
            )
    prior_hash = get_optional_raw_token_hash(request)
    raw_token, csrf_token, auth_ctx = auth_service.register_user(
        normalized_email=payload.email,
        password=payload.password,
        user_agent=request.headers.get("User-Agent"),
        prior_token_hash=prior_hash,
    )
    _clear_pre_csrf_cookie(response)
    _set_session_cookie(response, raw_token)
    return AuthStatusResponse(
        authenticated=True,
        user=UserResponse(email=auth_ctx.email, created_at=auth_ctx.user_created_at),
        csrf_token=csrf_token,
        auth_mode=_auth_mode(),
        registration_mode=_registration_mode(),
    )


@router.post(
    "/login",
    response_model=AuthStatusResponse,
    dependencies=[
        Depends(
            rate_limit(
                scope="auth_login_ip",
                limit=settings.RATE_LIMIT_AUTH_LOGIN_LIMIT,
                window_seconds=settings.RATE_LIMIT_AUTH_LOGIN_WINDOW_SECONDS,
                fail_closed=True,
            )
        )
    ],
)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    _csrf=Depends(require_pre_or_session_csrf),
):
    """Authenticate an existing account with per-IP + per-account limits and session rotation."""
    set_no_store_headers(response)
    # Per-account sliding-window rate limit using salted/hashed email key (never permanent lockout)
    acct_ident = f"{extract_client_ip(request)}:{hash_ip_for_log(payload.email)}"
    enforce_rate_limit(
        scope="auth_login_acct",
        identifier=acct_ident,
        limit=settings.RATE_LIMIT_AUTH_ACCOUNT_LIMIT,
        window_seconds=settings.RATE_LIMIT_AUTH_ACCOUNT_WINDOW_SECONDS,
        fail_closed=True,
    )

    prior_hash = get_optional_raw_token_hash(request)
    raw_token, csrf_token, auth_ctx = auth_service.login_user(
        normalized_email=payload.email,
        password=payload.password,
        user_agent=request.headers.get("User-Agent"),
        prior_token_hash=prior_hash,
    )
    _clear_pre_csrf_cookie(response)
    _set_session_cookie(response, raw_token)
    return AuthStatusResponse(
        authenticated=True,
        user=UserResponse(email=auth_ctx.email, created_at=auth_ctx.user_created_at),
        csrf_token=csrf_token,
        auth_mode=_auth_mode(),
        registration_mode=_registration_mode(),
    )


@router.post("/logout", response_model=AuthStatusResponse)
def logout(
    request: Request,
    response: Response,
    auth: auth_service.AuthenticatedSession = Depends(require_authenticated_csrf),
):
    """Invalidate the current server session and clear the session cookie."""
    set_no_store_headers(response)
    auth_repository.revoke_session_by_token_hash(auth.token_hash)
    AUTH_EVENTS_TOTAL.labels(action="logout", outcome="success").inc()
    _clear_session_cookie(response)
    fresh_pre_csrf = _ensure_pre_csrf_cookie(request, response)
    return AuthStatusResponse(
        authenticated=False,
        user=None,
        csrf_token=fresh_pre_csrf,
        auth_mode=_auth_mode(),
        registration_mode=_registration_mode(),
    )


@router.post(
    "/change-password",
    response_model=MessageResponse,
    dependencies=[
        Depends(
            rate_limit(
                scope="auth_password",
                limit=settings.RATE_LIMIT_AUTH_PASSWORD_LIMIT,
                window_seconds=settings.RATE_LIMIT_AUTH_PASSWORD_WINDOW_SECONDS,
                fail_closed=True,
            )
        )
    ],
)
def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    response: Response,
    auth: auth_service.AuthenticatedSession = Depends(require_authenticated_csrf),
):
    """Change password, revoke all existing sessions, and rotate into a fresh session."""
    set_no_store_headers(response)
    try:
        raw_token, csrf_token, _ = auth_service.change_user_password(
            auth_ctx=auth,
            current_password=payload.current_password,
            new_password=payload.new_password,
            user_agent=request.headers.get("User-Agent"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc

    _set_session_cookie(response, raw_token)
    return MessageResponse(
        message="Password updated. All previous sessions have been revoked.",
        csrf_token=csrf_token,
    )


@router.get(
    "/sessions",
    response_model=SessionsListResponse,
    dependencies=[
        Depends(
            rate_limit(
                scope="auth_sessions",
                limit=settings.RATE_LIMIT_AUTH_SESSIONS_LIMIT,
                window_seconds=settings.RATE_LIMIT_AUTH_SESSIONS_WINDOW_SECONDS,
                fail_closed=True,
            )
        )
    ],
)
def list_sessions(
    response: Response,
    auth: auth_service.AuthenticatedSession = Depends(get_required_auth),
):
    """List active sessions belonging strictly to the authenticated user."""
    set_no_store_headers(response)
    rows = auth_repository.list_active_sessions(auth.user_id)
    return SessionsListResponse(
        sessions=[
            SessionItemResponse(
                id=row["id"],
                created_at=row["created_at"],
                last_seen_at=row["last_seen_at"],
                idle_expires_at=row["idle_expires_at"],
                absolute_expires_at=row["absolute_expires_at"],
                user_agent=row["user_agent"],
                is_current=row["id"] == auth.session_id,
            )
            for row in rows
        ]
    )


@router.delete(
    "/sessions/{session_id}",
    response_model=MessageResponse,
    dependencies=[
        Depends(
            rate_limit(
                scope="auth_sessions",
                limit=settings.RATE_LIMIT_AUTH_SESSIONS_LIMIT,
                window_seconds=settings.RATE_LIMIT_AUTH_SESSIONS_WINDOW_SECONDS,
                fail_closed=True,
            )
        )
    ],
)
def revoke_session(
    session_id: UUID,
    response: Response,
    auth: auth_service.AuthenticatedSession = Depends(require_authenticated_csrf),
):
    """Revoke one active session owned by the authenticated user."""
    set_no_store_headers(response)
    revoked = auth_repository.revoke_session_by_id(session_id, auth.user_id)
    if not revoked:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found.")
    AUTH_EVENTS_TOTAL.labels(action="session_revoke", outcome="success").inc()
    if session_id == auth.session_id:
        _clear_session_cookie(response)
    return MessageResponse(message="Session revoked.")
