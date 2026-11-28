# Measured results

Every number here was measured, not estimated. Each section says how, so it can be reproduced.

## Test bed: a rehearsal of the free deployment

The production setup (Render + Neon + Grafana Cloud) was rehearsed locally with the same constraints:

| Production | Rehearsal |
|---|---|
| Render free web service: 512 MB RAM, 0.1 CPU | Docker container `--memory 512m --cpus 0.1`, same image, `EMBEDDED_SRE_BOT=true`, same `JAVA_OPTS` and pool size (5) |
| Neon Postgres | PostgreSQL 16 with **500,000 trades** (`perf/seed_trades.sql`) |
| Grafana Cloud Metrics Endpoint scrape | Prometheus scraping `/actuator/prometheus` **every 60 s with a bearer token** |
| Grafana Cloud alerting | Grafana 12.1 with Grafana-managed rules, contact point and route created by **the same `tools/grafana_setup.py`** that configures Grafana Cloud |

## End-to-end incident drills

`tools/drill.py` (also the **Incident drill** GitHub Actions workflow) generates traffic, injects a fault,
waits for an incident to appear through the whole pipeline, removes the fault and waits for resolution:

```
fault → metrics (60 s scrape) → Grafana rule (60 s eval + "for") → webhook → app /ops/alerts
      → embedded SRE bot diagnoses → incident in Postgres → resolved when the alert clears
```

| Scenario | Alert | Priority | Fault → incident | Diagnosis named the fault | Fault removed → resolved | Failed requests |
|---|---|---|---:|---|---:|---:|
| Settlement fail rate forced to 50% | SettlementFailureSpike | P1 | **255 s** | ✅ | 592 s | 0 / 920 |
| +900 ms on every API call | HighApiLatency | P3 | **228 s** | ✅ | 358 s | 0 / 582 |
| 4 of 5 DB connections held | DbConnectionPoolSaturated | P1 | **164 s** | ✅ | 113 s | 0 / 175 |

- **Mean time to detect: 216 s (about 3.6 min)**, from the fault starting to a diagnosed, prioritised ticket.
  Most of that is deliberate. A 60 s scrape plus 60 s rule evaluation, then a 1–2 minute `for:` window so
  a blip doesn't page anyone.
- **Alert firing → ticket: 18–26 s** (Grafana's 15 s group wait plus the bot's diagnosis queries).
- **Diagnosis accuracy: 3 of 3** drills named the injected fault as the probable cause, and marked the ticket `[DRILL]`.
- Recovery time is bounded by each rule's window. The failure-spike rule looks at 10 minutes of history,
  so it clears about 10 minutes after the fault stops. That's by design, to avoid flapping.
- The first pool drill took 355 s to recover, because "reset" didn't release connections that were
  already held. Fixed: reset now cancels them with `pg_cancel_backend`, giving 113 s, and an integration test asserts it.

**A real incident during testing:** after a redeploy, the cold JVM on 0.1 CPU pushed API p95 past
500 ms. The monitoring raised **INC-4** on its own (not a drill), and the bot found the database healthy
(no slow statements, indexes present, no pool wait) and pointed at the application tier. That was correct:
JIT warm-up after a restart.

## Resource footprint on the free tier

| Metric | Value | Free-tier limit |
|---|---:|---:|
| Container memory under load (app + bot) | **~280 MiB** | 512 MiB |
| Startup to healthy at 0.1 CPU | **117 s** | Render allows minutes |
| Active metric series after exercising every endpoint and drill | **~1,065** | 10,000 (Grafana Cloud) |
| Database transactions/min from the app while idle, **before** quiet mode | **~13** | Neon compute only suspends with zero activity |
| App database queries while idle, **with** quiet mode (3-minute sample, pg_stat_statements) | **0**, plus one sweep per 15 min | |
| Render instance-hours for one always-on service | ~744 / month | 750 |

## API latency on 0.1 CPU

Warm JVM, 2 requests/s open-loop for 240 s (480 requests), mixed workload against 500k trades:

| Endpoint | p50 | p95 | Errors |
|---|---:|---:|---:|
| GET client blotter | 9 ms | 104 ms | 0 |
| GET client positions | 8 ms | 103 ms | 0 |
| POST book trade | 10 ms | 100 ms | 0 |
| GET settlement summary | 52 ms | 295 ms | 0 |
| **All** | **9 ms** | **103 ms** | **0** |

The summary is slower because it counts every row by status. See
[lessons-learned #5](lessons-learned.md#5-the-monitoring-found-a-slow-query-i-had-missed).
Expect run-to-run variance on a tenth of a CPU, and a cold JVM right after a deploy is several times slower.

## SQL tuning (1,000,000 trades)

From [performance.md](performance.md), `EXPLAIN (ANALYZE, BUFFERS)`, median of 5 runs:

| Query | Before | After |
|---|---:|---:|
| Five hot queries | 38–52 ms | **0.2–0.9 ms** (48–220×) |
| Client blotter under 16 concurrent clients (pgbench) | 523 ms, 31 q/s | **1.2 ms, 12,937 q/s** |

## Engineering hygiene

| | |
|---|---|
| Automated tests | **57**: 29 Java unit, 6 Java integration (Testcontainers PostgreSQL), 22 Python (including incident lifecycle against real PostgreSQL) |
| CI checks per push | build + all tests, promtool rule validation, amtool config check, generated-config drift check, multi-arch image build |
| Alert rules | 6, generated from one spec into both Prometheus and Grafana formats |
