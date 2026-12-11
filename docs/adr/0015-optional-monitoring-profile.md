# ADR-0015: Optional Loopback Compose Monitoring Profile (No Docker Socket)

**Status:** Accepted (Phase 9)

## Context
Observability (`Prometheus`, `Grafana`, `postgres-exporter`, `redis-exporter`) should provide actionable insights on developer/staging hosts (`16 GiB` RAM) without penalizing minimal deployments or granting root-equivalent `/var/run/docker.sock` access (as cAdvisor requires).

## Decision
Isolate monitoring containers under `profiles: ["monitoring"]`, bind Prometheus (`127.0.0.1:9090`) and Grafana (`127.0.0.1:3000`) strictly to loopback, collect multiprocess backend + worker + exporter metrics directly over internal Docker bridge DNS, block `/metrics` (`404`) at Nginx, and omit cAdvisor/Docker-socket mounting.

## Alternatives Considered
- **Mandatory monitoring services or privileged cAdvisor:** Rejected due to ~115 MiB baseline RAM overhead when unwanted and host-root security exposure via Docker socket.

## Consequences & Limitations
- Core stack operates identically with monitoring stopped (`docker compose up -d`).
- Automated container CPU/RAM TSDB charts are intentionally omitted; host/container usage is collected safely via manual `docker stats --no-stream`.
