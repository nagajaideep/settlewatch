#!/usr/bin/env python3
"""
Configures a Grafana stack (Grafana Cloud free tier, or any Grafana 11+) for SettleWatch, idempotently:
  1. folder "SettleWatch"
  2. the dashboard, bound to your Prometheus data source
  3. a webhook contact point that delivers alerts to the app's /ops/alerts (bearer-token protected)
  4. a notification-policy route sending app=settlewatch alerts to that contact point
  5. the alert rules from tools/monitoring_spec.py as a Grafana-managed rule group

Standard library only. Environment:
  GRAFANA_URL       e.g. https://yourstack.grafana.net
  GRAFANA_TOKEN     service-account token with the Editor or Admin role
  WEBHOOK_URL       e.g. https://settlewatch.onrender.com/ops/alerts
  WEBHOOK_TOKEN     same value as the app's SRE_WEBHOOK_TOKEN
  PROMETHEUS_DATASOURCE_UID   optional; auto-detected otherwise
"""
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_monitoring import build_dashboard, grafana_rules  # noqa: E402

FOLDER_UID = "settlewatch"
CONTACT_UID = "settlewatch-sre-bot"
CONTACT_NAME = "SettleWatch SRE bot"
GROUP = "settlewatch"


def env(name, required=True):
    v = os.environ.get(name, "").strip()
    if required and not v:
        sys.exit(f"Missing environment variable {name}")
    return v


BASE = env("GRAFANA_URL").rstrip("/")
TOKEN = env("GRAFANA_TOKEN")


def api(method, path, body=None, ok=(200, 201, 202, 204), extra_headers=None):
    req = urllib.request.Request(BASE + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None)
    req.add_header("Authorization", f"Bearer {TOKEN}")
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json")
    for k, v in (extra_headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        text = e.read().decode(errors="replace")
        if e.code in ok:
            return e.code, None
        if method == "GET" and e.code == 404:
            return 404, None
        sys.exit(f"{method} {path} failed: HTTP {e.code}: {text[:500]}")


# Rules and contact points created through the API are editable in the UI with this header
EDITABLE = {"X-Disable-Provenance": "true"}


def prometheus_datasource_uid():
    explicit = env("PROMETHEUS_DATASOURCE_UID", required=False)
    if explicit:
        return explicit
    _, sources = api("GET", "/api/datasources")
    proms = [d for d in sources or [] if d.get("type") == "prometheus"]
    if not proms:
        sys.exit("No Prometheus data source found in this Grafana stack")
    # Grafana Cloud's hosted metrics source is named grafanacloud-<stack>-prom
    proms.sort(key=lambda d: (not d["name"].endswith("-prom"), not d.get("isDefault"), d["name"]))
    print(f"  using data source {proms[0]['name']} ({proms[0]['uid']})")
    return proms[0]["uid"]


def ensure_folder():
    status, _ = api("GET", f"/api/folders/{FOLDER_UID}")
    if status == 404:
        api("POST", "/api/folders", {"uid": FOLDER_UID, "title": "SettleWatch"})
        print("  created folder SettleWatch")
    else:
        print("  folder SettleWatch exists")


def upload_dashboard(ds_uid):
    dash = build_dashboard()
    for var in dash["templating"]["list"]:
        if var["name"] == "datasource":
            var["current"] = {"selected": True, "value": ds_uid, "text": ds_uid}
    api("POST", "/api/dashboards/db", {"dashboard": dash, "folderUid": FOLDER_UID, "overwrite": True,
                                       "message": "provisioned by tools/grafana_setup.py"})
    print(f"  dashboard: {BASE}/d/{dash['uid']}")


def ensure_contact_point():
    contact = {"uid": CONTACT_UID, "name": CONTACT_NAME, "type": "webhook", "disableResolveMessage": False,
               "settings": {"url": env("WEBHOOK_URL"), "httpMethod": "POST",
                            "authorization_scheme": "Bearer",
                            "authorization_credentials": env("WEBHOOK_TOKEN")}}
    _, existing = api("GET", "/api/v1/provisioning/contact-points")
    if any(c.get("uid") == CONTACT_UID for c in existing or []):
        api("PUT", f"/api/v1/provisioning/contact-points/{CONTACT_UID}", contact, extra_headers=EDITABLE)
        print("  updated contact point")
    else:
        api("POST", "/api/v1/provisioning/contact-points", contact, extra_headers=EDITABLE)
        print("  created contact point")


def ensure_route():
    _, tree = api("GET", "/api/v1/provisioning/policies")
    route = {"receiver": CONTACT_NAME, "object_matchers": [["app", "=", "settlewatch"]],
             "group_by": ["alertname", "service"], "group_wait": "15s", "group_interval": "2m",
             "repeat_interval": "4h", "continue": False}
    routes = [r for r in tree.get("routes") or [] if r.get("receiver") != CONTACT_NAME]
    tree["routes"] = [route] + routes
    api("PUT", "/api/v1/provisioning/policies", tree, extra_headers=EDITABLE)
    print("  notification route app=settlewatch -> SRE bot")


def upload_rules(ds_uid):
    rules = grafana_rules(ds_uid)
    for r in rules:
        r["folderUID"] = FOLDER_UID
        r["ruleGroup"] = GROUP
    api("PUT", f"/api/v1/provisioning/folder/{FOLDER_UID}/rule-groups/{GROUP}",
        {"title": GROUP, "interval": 60, "rules": rules}, extra_headers=EDITABLE)
    print(f"  {len(rules)} alert rules in group '{GROUP}' (evaluated every 60s)")


if __name__ == "__main__":
    print(f"Configuring {BASE}")
    ds = prometheus_datasource_uid()
    ensure_folder()
    upload_dashboard(ds)
    ensure_contact_point()
    ensure_route()
    upload_rules(ds)
    print("Done.")
