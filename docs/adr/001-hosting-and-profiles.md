# ADR-001 · Hosting and execution profiles

Status: accepted · 2026-12-17

## Decision
- Local development uses Docker Compose (`deploy/docker-compose.yml`). Kubernetes (Helm) is deferred to the enterprise profile.
- Images are pinned by tag; digests are locked in `deploy/images.lock` when the flagship profile lands.
- Ports bind to 127.0.0.1. Credentials are generated into `deploy/.env` on first run and never committed. Licenses (`nes.license`, `gds.license`) are mounted read-only from the repo root and ignored by git.
- Profiles: `local` (Neo4j, Studio, PostgreSQL, API, UI) now; `flagship` adds services per architecture and runs memory-heavy ones one at a time; `enterprise` targets external systems.
- Write operations (seed, migrate, reset) refuse any Neo4j endpoint that is not loopback or the Compose service name.
