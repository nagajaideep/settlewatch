# SettleWatch

**A trade settlement tracker for a custody bank that watches its own health. When something breaks, it works out the likely cause and opens an incident ticket on its own.**

**🔗 Live demo: [settlewatch.onrender.com](https://settlewatch.onrender.com)**: settlement dashboard over ~500k trades.
Try [client positions](https://settlewatch.onrender.com/clients?clientId=CL01234),
[book a trade](https://settlewatch.onrender.com/book), the
[REST API](https://settlewatch.onrender.com/api/settlements/summary) or the
[incidents raised by the SRE bot](https://settlewatch.onrender.com/incidents).
<sub>Hosted on a free tier: if it's been idle, the first load takes about a minute while the app wakes up.</sub>

SettleWatch books securities trades, runs them through a T+1 settlement cycle (settled, pending or failed,
with real fail reasons such as SSI mismatches) and reports client positions. Around that core is the
production tooling a bank runs on: tuned SQL, metrics, dashboards, alerting, and a Python SRE bot that turns
every alert into a diagnosed, ITIL-prioritised incident ticket. **All of it runs live on free tiers.**

![Grafana dashboard during incident drills](docs/images/grafana-dashboard.png)

## Measured results

From an end-to-end rehearsal of the free deployment (512 MB / 0.1 CPU container, 500k trades). Methods in [docs/metrics.md](docs/metrics.md).

- **Detects and diagnoses incidents in about 3.6 minutes (mean of 3 drills: 164–255 s)**, from fault to prioritised ticket. The diagnosis named the injected fault **3 out of 3** times. Alert firing → ticket takes 18–26 s.
- **Caught a real regression on its own:** after a redeploy, the cold JVM pushed p95 latency past 500 ms. The bot raised a P3, ruled out the database and pointed at the application tier.
- **p50 9 ms / p95 103 ms** API latency at 2 req/s on **0.1 CPU**, with 0 errors across 2,100+ requests including drills.
- **SQL tuning on 1M trades:** hot queries **38–52 ms → 0.2–0.9 ms**; client blotter under 16 concurrent clients **523 ms → 1.2 ms** (31 → 12,937 queries/s).
- **Fits the free tiers:** app + bot use **~280 MiB of 512 MiB**, **~1,065 of 10,000** free metric series, and quiet mode cuts the app's idle database activity from **~13 transactions/min to zero**, so serverless Postgres can sleep.
- **57 automated tests** (Java unit, Testcontainers integration, Python against real PostgreSQL); every push is tested, built and redeployed.

## Highlights

| | |
|---|---|
| **Incident automation** | Grafana alert → authenticated webhook → SRE bot gathers PromQL, `pg_stat_statements`, `pg_stat_activity`, failure breakdowns and app logs → probable cause, evidence, actions, ITIL priority → incident on the [Incidents page](docs/images/incidents.png) (optionally mirrored to Jira). De-duplicated, and auto-resolved when the alert clears. |
| **Self-diagnosis** | Drop a production index and the bot names *that index* as the root cause with the fix command. Inject a fault and it labels the ticket `[DRILL]`. |
| **Drills as a workflow** | The **Incident drill** GitHub Action injects a fault into the live app and reports time to detect, diagnosis correctness and time to recover. |
| **Monitoring as code** | One spec generates the Prometheus rules (local) and the Grafana-managed rules (cloud). `tools/grafana_setup.py` provisions the dashboard, webhook, route and rules idempotently. CI fails if generated config drifts. |
| **SQL tuning** | Index design from `EXPLAIN ANALYZE`, a partial index of 160 kB instead of 30 MB, and an unused 44 MB index removed. [Details](docs/performance.md) |
| **Secure public demo** | Separate tokens for fault injection, metrics scraping and the alert webhook (constant-time checks, tested 401s). |
| **Lessons learned** | 13 real problems with root cause, fix and prevention, from a transaction-proxy bug to free-tier architecture and a credential rotation. [See below](#what-broke-and-how-i-fixed-it). |

## Architecture (live, all free)

```mermaid
flowchart LR
    U[Users / recruiters] --> APP
    subgraph Render["Render free web service · 512 MB / 0.1 CPU"]
        APP[Spring Boot 3 / Java 21<br/>REST API · Thymeleaf console<br/>settlement engine · chaos endpoints]
        BOT[SRE bot · Python<br/>embedded on 127.0.0.1:8000]
        APP -- /ops/alerts relay --> BOT
        BOT -. reads logs .-> APP
    end
    APP --> PG[(Neon Postgres<br/>trades · incidents)]
    BOT -- diagnosis queries,<br/>incidents --> PG
    GC[Grafana Cloud<br/>hosted Prometheus · dashboard<br/>6 alert rules] -- scrape /actuator/prometheus<br/>every 60 s · bearer token --> APP
    GC -- alert webhook · bearer token --> APP
    BOT -- PromQL --> GC
    BOT -. optional .-> JIRA[Jira Cloud]
    GH[GitHub Actions<br/>CI · seed · Grafana setup · drills] -- image --> GHCR[(GHCR)] -- deploy hook --> Render
```

**Why it's shaped like this:** the free tier allows one always-on service, so the bot runs inside the app's
container. Grafana Cloud stores the metrics and evaluates the alerts, and its scrape every minute also keeps
the service awake. Incidents live in Postgres because the container's disk is wiped on every deploy. The full
reasoning is in [lessons-learned #11–13](docs/lessons-learned.md#11-free-hosting-cant-run-five-services-so-the-architecture-changed).
Locally, `docker compose` runs the same components as separate containers (Prometheus, Alertmanager, Grafana, bot).

| Layer | Tech |
|---|---|
| Front end | Thymeleaf console: dashboard, client positions, trade booking, retry failed trades, incidents |
| Middle tier | Java 21, Spring Boot 3.5, Spring Data JPA, Bean Validation, RFC 7807 errors, virtual threads |
| Back end | PostgreSQL 16, Flyway, partial and composite indexes, `FOR UPDATE SKIP LOCKED` |
| Observability | Micrometer, Prometheus / Grafana Cloud, Grafana-managed alerting, Alertmanager (local) |
| SRE automation | Python 3.12, Flask/gunicorn, psycopg 3, Jira Cloud REST API v3 |
| DevOps | Multi-stage multi-arch Docker, GitHub Actions (CI, deploy hook, seed, monitoring setup, drills), GHCR, Render, Neon |

## Quick start (local)

Needs Docker with Compose v2.24 or later.

```bash
docker compose up -d --build                     # app, postgres, prometheus, alertmanager, grafana, sre-bot
docker compose --profile seed run --rm seed      # load 1,000,000 mock trades (~25 s)
docker compose --profile load up -d loadgen      # steady trade flow so the dashboards move
```

| URL | What |
|---|---|
| http://localhost:8080 | Ops console |
| http://localhost:8080/incidents | Incidents raised by the SRE bot |
| http://localhost:3000 | Grafana (admin/admin) |
| http://localhost:9090/alerts | Prometheus alert rules |

### Run an incident drill

```bash
python3 tools/drill.py failure-spike      # or: latency, db-pool (use HOG_CONNECTIONS=9 for the local pool of 10)
```

Or by hand: `curl -XPOST 'localhost:8080/api/admin/chaos/failure-rate?rate=0.5'`, wait about 3 minutes, open
http://localhost:8080/incidents, then `curl -XPOST localhost:8080/api/admin/chaos/reset`.
More drills, including a dropped index, are in [docs/runbooks.md](docs/runbooks.md#rehearsing-incidents-game-day).

## Example: incident raised automatically

![Incidents page](docs/images/incidents.png)

Each incident has a timeline and the full ticket ([screenshot](docs/images/incident-detail.png)). From a real drill run, trimmed:

```
[DRILL] [P1] SettlementFailureSpike: Settlement fail rate above 10% over the last 10 minutes

Priority (ITIL): P1 (impact high, urgency high)   Service: settlement-engine
Runbook: docs/runbooks.md#settlementfailurespike

Probable cause
  Fault injection is ACTIVE (failureRateOverride=0.5). This is a drill, not a market event.
  Fails are spread across reasons (top is MARKET_CLOSED at 21%), which points to a systemic
  issue rather than one data problem: settlement engine, CSD connectivity or market-wide disruption.

Evidence
  - 2910 fails vs 4784 successful settlements in the last 30 min (fail rate 37.8%, baseline ~3%).
  - Fails by reason: MARKET_CLOSED=614, COUNTERPARTY_UNMATCHED=579, INSUFFICIENT_CASH=578, ...
  + sample failed trades, recent WARN/ERROR log lines
```

The dropped-index drill produced this diagnosis:

```
Probable cause
  Expected indexes are MISSING: idx_trades_client_status_date. Queries that depended on them
  are now full table scans (see docs/performance.md).
Recommended actions
  1. Recreate them: psql -f src/main/resources/db/migration/V2__performance_indexes.sql
     (use CREATE INDEX CONCURRENTLY on a live system).
```

## API

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/trades` | Book a trade (validated ISIN, currency and quantities; T+1 business-day default) |
| `GET` | `/api/trades/{ref}` | Trade by reference |
| `GET` | `/api/trades?clientId=&status=&isin=&page=&size=` | Search (paged) |
| `POST` | `/api/trades/{ref}/settle`, `/fail?reason=`, `/retry` | Manual ops actions (illegal transitions return 409) |
| `GET` | `/api/clients/{clientId}/positions` | Net settled positions |
| `GET` | `/api/settlements/summary` | Counts by status, due backlog, fails by reason (24h) |
| `POST` | `/api/settlements/sweep` | Run a settlement sweep now |
| `GET/POST` | `/api/admin/chaos/...` | Fault injection (`failure-rate`, `latency`, `hog-connections`, `reset`); POST needs `X-Admin-Token` when set |
| `GET` | `/ops/incidents`, `/ops/incidents/{key}`, `/ops/incidents/stats` | Incidents raised by the SRE bot, with detection and open-time stats |
| `POST` | `/ops/alerts` | Alert webhook (Grafana or Alertmanager), relayed to the SRE bot; bearer token |
| `GET` | `/actuator/health/liveness`, `/actuator/prometheus` | Health (no DB call) and metrics (bearer token when set) |

## SQL performance

| Query | Before | After | Speed-up |
|---|---:|---:|---:|
| Client blotter (client + status, newest first) | 45.3 ms | 0.22 ms | 210x |
| Settlement engine pickup (due pending trades) | 44.7 ms | 0.93 ms | 48x |
| Failed settlements in last 24h by reason | 50.9 ms | 0.23 ms | 220x |
| Client net positions | 51.6 ms | 0.71 ms | 72x |
| Trades in one security | 37.9 ms | 0.33 ms | 116x |
| **Blotter under 16 concurrent clients (pgbench)** | **523 ms** | **1.2 ms** | **~420x** |

These are measured with `EXPLAIN (ANALYZE, BUFFERS)` on 1M rows. Reproduce them with `perf/benchmark.py` and `perf/load_test.sh`.
The write-up covers why each index has its shape, the partial index that is 160 kB instead of 30 MB, and a
covering index that was **benchmarked and removed** because the planner never used it: [docs/performance.md](docs/performance.md).

## What broke and how I fixed it

Real problems hit while building and deploying this, kept as a blameless problem log.
Full write-up with root causes: **[docs/lessons-learned.md](docs/lessons-learned.md)**.

| # | Problem | Root cause | Fix |
|---|---|---|---|
| 1 | Settlement engine logged "settled" but nothing was saved | Self-call bypassed Spring's `@Transactional` proxy | Moved scheduling to its own bean; integration test now asserts DB state |
| 2 | App crashed only inside Docker | Slim JRE lacked the `jdk.random` module | Used `java.util.Random`; CI builds and tests the image, not just the jar |
| 3 | "BUILD SUCCESS" while the integration test was skipped | Testcontainers too old for Docker Engine 29's API | Upgraded to 1.21.4; 22/22 tests run, 0 skipped |
| 4 | New index used 44 MB and was never chosen by the planner | Too few rows per client for an index-only scan to win | Removed it; every index must prove a plan change in `EXPLAIN ANALYZE` |
| 5 | SRE bot's first ticket exposed a 74 ms full-scan query | `COUNT(*) GROUP BY status` scans the whole table | Short cache to cap scans; counter table is the proper fix (and I retracted an over-optimistic first measurement) |
| 6 | No international credit card for Oracle/AWS free tiers | Domestic RuPay card | Card-free split: Render (app) + Neon (Postgres); monitoring demoed via Compose |
| 7 | Free host has 512 MB RAM / 0.1 CPU | JVM defaults would exceed it | Reproduced limits locally, tuned JVM flags: **~230 MB used** |
| 8 | Flyway migration lock fails on Neon's default URL | PgBouncer transaction pooling | Direct endpoint; converted libpq URL to JDBC format |
| 9 | Seed pipeline failed with a misleading socket error | Secret missing, so empty URL, so `psql` fell back to a local socket | Workflow validates and masks the secret and fails fast with a clear message |
| 10 | Database password exposed in plain text while debugging | Human error during setup | **Rotated** in Neon, updated Render env + GitHub secret, verified health; secrets only in secret stores |
| 11 | Free tier allows one always-on service; the monitoring stack needs five | 750 free hours/month | Bot embedded in the app container; Grafana Cloud does metrics and alerting; incidents stored in Postgres |
| 12 | A 10-second background job would exhaust Neon's free compute in about 17 days | Constant polling keeps serverless Postgres awake | Quiet mode: idle app database activity ~13 transactions/min → 0 (measured) |
| 13 | Public demo exposed fault injection, metrics and the webhook | Open endpoints | Three separate tokens, constant-time checks, integration tests for the 401s |

## Development

```bash
# Java: needs JDK 21 and Maven; integration tests need Docker (Testcontainers)
mvn verify

# run against a local Postgres
createdb settlewatch && mvn spring-boot:run

# SRE bot
cd sre-bot && pip install -r requirements-dev.txt && pytest
python -m sre_bot serve      # webhook on :8000

# Alert rules (Prometheus + Grafana) and the dashboard are generated from one spec
python3 tools/build_monitoring.py
```

Tests: 35 Java (29 unit, 6 integration against PostgreSQL via Testcontainers) and 22 Python (diagnosis rules,
Jira client, dedupe/resolve flow, incident lifecycle against a real PostgreSQL when `TEST_DATABASE_URL` is set).

## Deployment

**Live, free, no credit card:** Render (app + embedded bot), Neon (Postgres), Grafana Cloud (metrics, dashboard,
alerting). Step-by-step: [docs/deploy-free.md](docs/deploy-free.md).

| Workflow | What it does |
|---|---|
| **CI** (every push / PR) | Java + Python tests, rule validation, config drift check, multi-arch images to GHCR, Render redeploy via deploy hook |
| **Seed database** | Loads mock trades into the hosted Postgres |
| **Configure Grafana Cloud** | Provisions the dashboard, webhook, notification route and alert rules |
| **Incident drill** | Injects a fault into the live app and reports detection, diagnosis and recovery |
| **Deploy to server** | Alternative: the whole Compose stack on any VM over SSH ([AWS](docs/deploy-aws.md), [Oracle](docs/deploy-oracle.md)) |

## Repository layout

```
src/main/java/com/settlewatch/   Spring Boot app (domain, repository, service, web, ops)
src/main/resources/db/migration/ Flyway schema + performance indexes
perf/                            1M-row seeder, EXPLAIN ANALYZE benchmark, pgbench load test, results
sre-bot/                         Python alert-to-incident bot + tests
tools/                           monitoring spec + generator, Grafana setup, incident drill, load generator
monitoring/                      generated Grafana-managed alert rules
docker/                          Prometheus rules, Alertmanager, Grafana provisioning, container entrypoint
docs/                            measured results, performance, lessons learned, runbooks, deployment guides
.github/workflows/               CI and deploy pipelines
```
