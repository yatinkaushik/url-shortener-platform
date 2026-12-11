# ADR-0012: Privacy-Conscious Visitor Estimation via Daily UTC-Rotated HMAC

**Status:** Accepted (Phase 6)

## Context
Analytics dashboards need approximate unique-visitor counts without storing raw visitor IP addresses, cookies, third-party scripts, or full identifying User-Agent strings.

## Decision
Compute `visitor_hash` before queueing using keyed HMAC-SHA256 (`ANALYTICS_HMAC_SECRET`, strictly distinct from `CSRF_SECRET_KEY`) over `v1:{UTC_date}:{client_ip}`, discard raw IPs/cookies/query params immediately, extract only coarse browser/OS/device categories + punycode referrer hostnames, and prune events after `ANALYTICS_RETENTION_DAYS` (`90`d).

## Alternatives Considered
- **Persisting raw or salted static IP hashes:** Rejected to reduce long-term re-identification risk across days.

## Consequences & Limitations
- Prevents cross-day linkability and never stores raw visitor IPs.
- Daily rotation means period-wide distinct visitor counts represent an upper bound (`daily_rotated_hmac_upper_bound`) rather than exact multi-day deduplication. Pseudonymization reduces risk rather than claiming full formal anonymization.
