# Free deployment, every feature live (no credit card)

| Piece | Service (free plan) | What runs there |
|---|---|---|
| App + SRE bot | **Render** web service (512 MB, 0.1 CPU) | Spring Boot app; the Python SRE bot runs in the same container (`EMBEDDED_SRE_BOT=true`) |
| Database | **Neon** Postgres (1 GB, no expiry) | trades, incidents |
| Monitoring | **Grafana Cloud** (10k series, 14-day retention) | hosted Prometheus scraping the app every minute, the dashboard, 6 alert rules, webhook to the bot |
| CI/CD and drills | **GitHub Actions** | tests, images, deploy hook, Grafana setup, seed data, incident drills |
| Tickets (optional) | **Jira Cloud** free | incidents mirrored as Jira issues |

```
Grafana Cloud ──scrape /actuator/prometheus every 60s (bearer token)──► Render: SettleWatch app ──► Neon Postgres
      │ alert rule fires                                                   │ /ops/alerts (bearer token)
      └──────────────── webhook ───────────────────────────────────────────► embedded SRE bot ──► incident (Neon) ──► /incidents page
                                                                                                  └──► Jira (optional)
```

Why it fits the free limits (measured in a local rehearsal with the same limits, see [metrics.md](metrics.md)):
- **One Render service** stays within the 750 free hours a month; the bot is embedded rather than a second
  service that would sleep. App and bot together use about 290 MB of the 512 MB.
- **Grafana Cloud's scrape every minute keeps Render awake,** so no uptime pinger is needed.
- **Neon compute is used only when there is work.** The settlement engine drops to one sweep every 15 minutes
  after 10 idle minutes, the pool keeps no idle connections, and health checks don't touch the database.
- **About 350 active series**, roughly 3.5% of Grafana Cloud's free quota.

Already done if you followed the earlier guide: Neon project, Render service from
`ghcr.io/nagajaideep/settlewatch:latest`, `DB_URL`/`DB_USER`/`DB_PASSWORD`/`DB_POOL_SIZE`/`JAVA_OPTS`, seed data.

---

## 1. Make three random tokens

They protect the fault-injection endpoints, the metrics endpoint and the alert webhook. Any 32+ random
characters work. On Windows PowerShell, run this three times:

```powershell
-join ((48..57) + (97..122) | Get-Random -Count 32 | ForEach-Object {[char]$_})
```

Write them down as `ADMIN_TOKEN`, `METRICS_TOKEN` and `SRE_WEBHOOK_TOKEN`.

## 2. Create a Grafana Cloud stack (5 min)

1. Sign up at <https://grafana.com/auth/sign-up/create-user> (free, no card), choose a stack name such as
   `settlewatch` and a region close to Render's (e.g. Singapore). Your Grafana URL becomes
   `https://settlewatch.grafana.net`.
2. In the Grafana Cloud portal (<https://grafana.com/orgs>), open your stack → **Prometheus → Details**.
   Note the **URL** (like `https://prometheus-prod-XX-prod-ap-southeast-1.grafana.net`) and the
   **Username / Instance ID** (a number).
3. On the same page, **Generate now** a password/token with *metrics:read*. Copy it.

## 3. Add the new environment variables on Render

Render → your service → **Environment** → add:

| Key | Value |
|---|---|
| `EMBEDDED_SRE_BOT` | `true` |
| `ADMIN_TOKEN` | token from step 1 |
| `METRICS_TOKEN` | token from step 1 |
| `SRE_WEBHOOK_TOKEN` | token from step 1 |
| `PROMETHEUS_URL` | the Prometheus URL from step 2 **plus `/api/prom`** |
| `PROMETHEUS_USER` | the instance ID from step 2 |
| `PROMETHEUS_PASSWORD` | the token from step 2 |
| `APP_PUBLIC_URL` | `https://settlewatch.onrender.com` |
| `GRAFANA_URL` | `https://<your-stack>.grafana.net` |

Then **Settings → Health Check Path** → change it to `/actuator/health/liveness`. Liveness doesn't query the
database, so Neon can sleep. Click **Save, rebuild, and deploy** and wait about 2 minutes.

Check: `https://settlewatch.onrender.com/incidents` loads (empty), and
`https://settlewatch.onrender.com/actuator/prometheus` now answers **401**, because it's protected.

## 4. Point Grafana Cloud at the app (3 min)

In your Grafana (`https://<stack>.grafana.net`): **Connections → Add new connection → Metrics Endpoint**
→ **Add new scrape job**:

| Field | Value |
|---|---|
| Scrape job name | `settlewatch` |
| Scrape job URL | `https://settlewatch.onrender.com/actuator/prometheus` |
| Scrape interval | Every minute |
| Type of authentication | Bearer |
| Bearer token | your `METRICS_TOKEN` |

**Test connection → Save scrape job → Install.** Within a couple of minutes,
**Explore → Prometheus** shows `settlewatch_settlements_total`.

## 5. Give GitHub access to Grafana (3 min)

1. Grafana → **Administration → Users and access → Service accounts → Add service account**: name
   `settlewatch-setup`, role **Admin** → **Add service account token** → copy it.
2. GitHub repo → **Settings → Secrets and variables → Actions**:
   - **Secrets** tab, **New repository secret** for each:
     `GRAFANA_URL` (`https://<stack>.grafana.net`), `GRAFANA_TOKEN` (the service-account token),
     `SRE_WEBHOOK_TOKEN`, `ADMIN_TOKEN` (same values as on Render).
   - **Variables** tab, **New repository variable**: `APP_URL` = `https://settlewatch.onrender.com`.
3. **Actions → Configure Grafana Cloud → Run workflow.** This creates the folder, dashboard, webhook,
   notification route and 6 alert rules. Re-run it whenever the alert spec changes.

Open `https://<stack>.grafana.net/d/settlewatch-main`, the live dashboard.

## 6. Run an incident drill

**Actions → Incident drill → Run workflow → `failure-spike`.** In about 5–10 minutes the run summary shows
how long detection took, whether the bot's diagnosis named the injected fault, and the recovery time.
The incident appears at `https://settlewatch.onrender.com/incidents` and the dashboard turns red.
Try `latency` and `db-pool` too.

## 7. Optional: real Jira tickets

1. Create a free Jira site at <https://www.atlassian.com/software/jira/free> with a project whose key is
   e.g. `OPS`.
2. Make an API token at <https://id.atlassian.com/manage-profile/security/api-tokens>.
3. Add to Render: `JIRA_BASE_URL` (`https://<site>.atlassian.net`), `JIRA_EMAIL`, `JIRA_API_TOKEN`,
   `JIRA_PROJECT_KEY` (`OPS`). New incidents are then mirrored to Jira and linked from the incident page.

## Optional: automatic redeploy

Render → Settings → **Deploy Hook** → copy → GitHub secret `RENDER_DEPLOY_HOOK_URL`. Every push to `main`
is then tested, built, pushed to GHCR and redeployed.

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| Grafana "Test connection" fails with 401 | Bearer token in Grafana ≠ `METRICS_TOKEN` on Render |
| Drill says "Fault injection failed (401)" | GitHub `ADMIN_TOKEN` ≠ Render `ADMIN_TOKEN` |
| Alert fires in Grafana but no incident appears | Grafana → Alerting → Contact points → *SettleWatch SRE bot* → Test. A 401 means `SRE_WEBHOOK_TOKEN` differs; check Render logs for "SRE bot" lines |
| Incident has "Prometheus query failed" under data gaps | `PROMETHEUS_URL` must end in `/api/prom`; user is the numeric instance ID |
| Render restarts during heavy drills | Memory limit hit: keep `JAVA_OPTS` as given and `DB_POOL_SIZE=5` |
