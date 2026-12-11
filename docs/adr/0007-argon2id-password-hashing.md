# ADR-0007: Argon2id Password Hashing with Constant-Work Dummy Verification

**Status:** Accepted (Phase 5)

## Context
Password authentication must resist GPU cracking, silent password truncation vulnerabilities, and timing side channels that leak whether an email address is registered.

## Decision
Use `argon2-cffi` (`Argon2id`, `time_cost=2`, `memory_cost=19456` KiB, `parallelism=1`) enforcing `12–128` character length (`<= 512` UTF-8 bytes) without composition bloat, and execute dummy Argon2id verification on nonexistent-email login attempts returning uniform `401`.

## Alternatives Considered
- **bcrypt:** Rejected due to 72-byte silent truncation traps and weaker memory-hardness.

## Consequences & Limitations
- Consistent timing profile across known and unknown accounts; bounded memory usage per login (`~19 MiB`) guarded by IP + account rate limits.
