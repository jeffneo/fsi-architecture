# ADR-005 · Analyst console, NVL licence and recorded runs

Status: accepted · 2026-12-18

## Context
Phase 7 (M7) needs an analyst console for the guided walkthrough of architectures A–G. It must show paths, the incumbent baseline, freshness and which backend answered. It must also keep working when a backend fails. The README asks us to "check NVL licensing" (T39).

## Decision
- **NVL is used under Neo4j's licence, not an open-source one.** `@neo4j-nvl/*` 2.1.2 may only be used with Aura or Neo4j's commercial products under subscription.
  - This reference implementation runs Neo4j Enterprise with a mounted licence, so it qualifies.
  - The console package is `"license": "UNLICENSED"` and must not be published as open source while it bundles NVL.
  - A fork that targets Community Edition must replace the path viewer.
- **NVL telemetry is off.** NVL sends usage events to Segment unless `disableTelemetry: true`. The console sets it on every viewer, so nothing leaves the laptop.
- **The console reads only the gateway's tools.** The browser never talks to Neo4j.
  - Every request goes through the gateway with a persona's development token, so permissions apply as in ADR-004.
  - Each viewer draws at most 25 paths and counts the rest.
- **The console service is not in the trusted path.** `services/presenter` is a loopback-only helper.
  - It serves the console, proxies `/api` to the gateway, mints development tokens for the reference personas, runs the baselines and holds the run controls (reset, B correction, pause/resume ingestion, remove filing).
  - It answers only a loopback Host header (DNS rebinding) and only POSTs that carry `X-CF-Presenter: 1`.
- **State is read from the systems, not remembered.** The run's state (`original`, `corrected`, `paused`, `filing-removed`) is derived from three things: the SourceWatermark, the PostgreSQL outbox and whether filing F2 is present. A restarted console service or a second browser tab sees the truth.
- **Pausing ingestion is a source-side failure.** While paused, the T07 relay holds the correction in the outbox. The watermark records `pausedAt` and `pendingEvents`, and the gateway marks every envelope `stale: true`. The figures do not move until it resumes.
- **A recorded run is evidence, not a mock.**
  - `make record` walks the four states through the real gateway and stores every architecture view's response and every baseline. The file is `evidence/recordings/<time>-<commit>/recording.json`, not committed.
  - The build (commit, dirty flag, contract version) and the recording time are stored with it.
  - The console's backend badge says RECORDED with the date and build on every screen. The state controls switch between recorded states and touch nothing.

## Consequences
- End-to-end verification is one command (`make rehearse`). It checks each walkthrough step's expected figures, the failure modes, recovery and every baseline, then stores a recorded run.
- A recorded run replays only what was asked when it was made. A view that was not recorded shows a "not recorded" error, never an invented answer.
- Replacing NVL (for an open-source release) touches only `PathViewer` in `console/src/components.tsx`. The graph mappings in `console/src/graph.ts` stay.
