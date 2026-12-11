# Contributing Guide

Thank you for your interest in this project!

## Development Setup

1. Copy/initialize environment configuration safely (never commit `.env`):
   ```bash
   python3 scripts/init_env.py
   ```
2. Start the isolated test stack (port `18080`, never against your primary `8081` database):
   ```bash
   docker compose -p url-shortener-test -f tests/docker-compose.test.yml -f tests/docker-compose.monitoring.test.yml up -d --build --wait
   ```

## Required Quality Checks Before Opening a Pull Request

- **Backend:**
  ```bash
  docker exec url-shortener-test-backend-1 pytest -v --cov=app --cov-report=term-missing --cov-fail-under=90
  docker exec url-shortener-test-backend-1 pip-audit -r /app/requirements.txt
  ```
- **Frontend:**
  ```bash
  cd frontend && npm ci && npm run lint && npx vitest run --coverage --coverage.thresholds.statements=70 && npm run build && npm audit --omit=dev
  ```
- **Monitoring Rules & Gateway:**
  ```bash
  docker run --rm --entrypoint /bin/promtool -v "${PWD}/infrastructure/monitoring/prometheus:/etc/prometheus:ro" -v "${PWD}/tests/prometheus:/tests:ro" prom/prometheus:v3.2.1 test rules /tests/alerts.test.yml
  ```
- **Integration / E2E:** Run `tests/verify_isolated_api.py`, `SKIP_PRIMARY_READONLY=1 python tests/verify_browser.py`, and `tests/verify_phase9_monitoring.py`, then tear down with `docker compose -p url-shortener-test -f tests/docker-compose.test.yml -f tests/docker-compose.monitoring.test.yml down -v`.

## Coding & Security Rules
- Preserve strict CSP (`script-src 'self'`, `style-src 'self'`) — no inline scripts or inline style props.
- Add forward-only numbered SQL migrations (`backend/migrations/NNNN_*.sql`) without modifying previously applied files.
- Never commit `.env` files, database dumps, private URLs, raw credentials, or raw screenshots containing sensitive data.

## License Status
No open-source license has been selected yet for this repository. Before redistributing or accepting external contributions beyond evaluation, a project license must be explicitly chosen and added by the author.
