"""
Single source of truth for SettleWatch alerting. tools/build_monitoring.py turns this into:
  - docker/prometheus/alerts.yml           (local stack: Prometheus + Alertmanager)
  - monitoring/grafana-alert-rules.json    (Grafana Cloud / any Grafana: Grafana-managed alert rules)
Every expression is written so it returns a series only while the condition is breached; the
Grafana rule then fires when that result is > 0, matching Prometheus semantics exactly.
"""

API = 'uri=~"/api/.*", uri!~"/api/admin.*"'

ALERTS = [
    {
        "name": "SettlementFailureSpike",
        "uid": "sw-settlement-failure-spike",
        "expr": ('(sum(increase(settlewatch_settlements_total{outcome="failed"}[10m]))'
                 ' / clamp_min(sum(increase(settlewatch_settlements_total[10m])), 1)) > 0.10'
                 ' and sum(increase(settlewatch_settlements_total[10m])) > 20'),
        "for": "2m",
        "severity": "critical",
        "service": "settlement-engine",
        "summary": "Settlement fail rate above 10% over the last 10 minutes",
        "description": "{value} of settlement attempts failed in the last 10m (baseline ~3%).",
        "value_format": "percent",
    },
    {
        "name": "HighApiLatency",
        "uid": "sw-high-api-latency",
        "expr": ("histogram_quantile(0.95, sum by (le) "
                 f"(rate(http_server_requests_seconds_bucket{{{API}}}[5m]))) > 0.5"),
        "for": "2m",
        "severity": "warning",
        "service": "trade-api",
        "summary": "Trade API p95 latency above 500ms",
        "description": "p95 latency is {value} over the last 5 minutes.",
        "value_format": "duration",
    },
    {
        "name": "DbConnectionPoolSaturated",
        "uid": "sw-db-pool-saturated",
        "expr": ("max(hikaricp_connections_active / hikaricp_connections_max) >= 0.8"
                 " or max(hikaricp_connections_pending) > 0"),
        "for": "1m",
        "severity": "critical",
        "service": "database",
        "summary": "Database connection pool is nearly exhausted",
        "description": "Pool utilisation or waiting threads indicate saturation (value {value}).",
        "value_format": "number",
    },
    {
        "name": "SettlementBacklogGrowing",
        "uid": "sw-settlement-backlog",
        "expr": "max(settlewatch_settlement_due_backlog) > 5000",
        "for": "10m",
        "severity": "warning",
        "service": "settlement-engine",
        "summary": "More than 5000 due trades are waiting to settle",
        "description": "Backlog is {value} trades; the settlement engine is not keeping up.",
        "value_format": "number",
    },
    {
        "name": "ApiErrorRateHigh",
        "uid": "sw-api-error-rate",
        "expr": (f'sum(rate(http_server_requests_seconds_count{{{API}, status=~"5.."}}[5m]))'
                 f' / clamp_min(sum(rate(http_server_requests_seconds_count{{{API}}}[5m])), 0.001) > 0.05'),
        "for": "2m",
        "severity": "critical",
        "service": "trade-api",
        "summary": "More than 5% of API requests are failing with 5xx",
        "description": "{value} of API requests returned 5xx over 5 minutes.",
        "value_format": "percent",
    },
    {
        "name": "SettleWatchDown",
        "uid": "sw-app-down",
        # Works with any scraper (local Prometheus or Grafana Cloud) because it uses the app's own metric
        "expr": 'absent_over_time(process_uptime_seconds{application="settlewatch"}[3m])',
        "for": "1m",
        "severity": "critical",
        "service": "trade-api",
        "summary": "SettleWatch has stopped reporting metrics",
        "description": "No samples from the application for 3 minutes: it is down, hung or unreachable.",
        "value_format": None,
    },
]
