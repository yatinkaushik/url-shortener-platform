## Summary
Describe what changed and why.

## Type of Change
- [ ] Bug fix
- [ ] Feature / enhancement
- [ ] Security / hardening
- [ ] Observability / reliability
- [ ] Documentation / CI

## Verification Checklist
- [ ] Backend unit & integration tests pass (`pytest --cov=app --cov-fail-under=90`)
- [ ] Frontend lint, tests & production build pass (`npm run lint && npx vitest run --coverage && npm run build`)
- [ ] Prometheus config & alert rules pass `promtool` checks (if modified)
- [ ] Dependency audits clean (`pip-audit`, `npm audit --omit=dev`)
- [ ] No secrets, `.env` files, database dumps, or raw personal screenshots staged
- [ ] Primary database (`urlshortener`) and port `:8081` were not mutated by tests
