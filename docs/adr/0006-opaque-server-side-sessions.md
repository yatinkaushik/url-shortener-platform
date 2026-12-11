# ADR-0006: Opaque Server-Side PostgreSQL Sessions over JWTs

**Status:** Accepted (Phase 5)

## Context
User accounts require immediate revocation on logout, password change, and per-device session termination without exposing session secrets to JavaScript or `localStorage`.

## Decision
Issue cryptographically random 256-bit opaque tokens stored as SHA-256 `token_hash` digests in `user_sessions` (`7d` sliding idle TTL, `30d` absolute cap, max `10` sessions/user) delivered strictly via `HttpOnly; SameSite=Lax; Path=/` cookies alongside session-bound HMAC CSRF tokens.

## Alternatives Considered
- **Stateless JWT access + refresh tokens:** Rejected to avoid refresh-token rotation complexity and delayed revocation windows.

## Consequences & Limitations
- Instant server-side revocation (`logout`, `change-password`, `DELETE /sessions/{id}`), zero token exposure to XSS scripts.
- Authenticated API calls require one indexed PostgreSQL lookup per request.
