#!/usr/bin/env python3
"""
Incident drill against a running SettleWatch, measuring the whole detection pipeline:

  inject fault -> metrics scraped -> alert rule fires -> webhook -> SRE bot diagnoses -> incident recorded
  remove fault -> alert clears    -> incident resolved

Reports time-to-ticket (fault injected -> incident created), whether the diagnosis named the injected
fault, and time-to-resolve (fault removed -> incident resolved). Standard library only.

  BASE_URL=https://settlewatch.onrender.com ADMIN_TOKEN=... python3 tools/drill.py failure-spike
Scenarios: failure-spike | latency | db-pool
Writes a Markdown report to $GITHUB_STEP_SUMMARY when run in GitHub Actions.
"""
import json
import os
import random
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timezone

BASE = os.environ.get("BASE_URL", "http://localhost:8080").rstrip("/")
ADMIN = os.environ.get("ADMIN_TOKEN", "")
DETECT_TIMEOUT = int(os.environ.get("DETECT_TIMEOUT_S", "900"))
RESOLVE_TIMEOUT = int(os.environ.get("RESOLVE_TIMEOUT_S", "1200"))

SCENARIOS = {
    "failure-spike": {"alert": "SettlementFailureSpike", "expect": "Fault injection is ACTIVE (failureRateOverride",
                      "start": ("/api/admin/chaos/failure-rate", {"rate": "0.5"}), "rate": 1.0},
    "latency": {"alert": "HighApiLatency", "expect": "latency is added to every API call",
                "start": ("/api/admin/chaos/latency", {"ms": "900"}), "rate": 1.0},
    "db-pool": {"alert": "DbConnectionPoolSaturated", "expect": "connection-hog drill",
                "start": ("/api/admin/chaos/hog-connections", {"connections": os.environ.get("HOG_CONNECTIONS", "4"),
                                                               "seconds": "420"}), "rate": 0.5},
}


def call(method, path, body=None, params=None, admin=False, timeout=60):
    url = BASE + path + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    if admin and ADMIN:
        req.add_header("X-Admin-Token", ADMIN)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")
    except Exception as e:  # noqa: BLE001
        return 0, str(e)


import urllib.parse  # noqa: E402


def log(msg):
    print(f"[{datetime.now(timezone.utc).strftime('%H:%M:%S')}] {msg}", flush=True)


class Traffic(threading.Thread):
    """Books trades that settle today plus some reads, so settlement and latency metrics have data."""

    def __init__(self, rate):
        super().__init__(daemon=True)
        self.rate, self.stop, self.sent, self.errors = rate, threading.Event(), 0, 0

    def run(self):
        while not self.stop.is_set():
            t0 = time.time()
            today = date.today().isoformat()
            s, _ = call("POST", "/api/trades", {
                "clientId": f"CL{random.randint(1, 5000):05d}", "isin": f"US{random.randint(1, 2000):09d}0",
                "side": random.choice(["BUY", "SELL"]), "quantity": random.randint(1, 500),
                "price": round(random.uniform(5, 500), 2), "currency": "USD", "counterparty": "BROKER-DRILL",
                "tradeDate": today, "settlementDate": today}, timeout=30)
            if random.random() < 0.5:
                call("GET", f"/api/trades?clientId=CL{random.randint(1, 5000):05d}&status=SETTLED&size=20", timeout=30)
            self.sent += 1
            self.errors += s not in (200, 201)
            self.stop.wait(max(0.0, 1.0 / self.rate - (time.time() - t0)))


def incident_for(alert, since):
    s, items = call("GET", "/ops/incidents?limit=20")
    if s != 200:
        return None
    for i in items:
        created = datetime.fromisoformat(i["createdAt"].replace("Z", "+00:00"))
        if i["alertname"] == alert and created >= since:
            return i
    return None


def wait(predicate, timeout, every=10):
    deadline = time.time() + timeout
    while time.time() < deadline:
        v = predicate()
        if v:
            return v
        time.sleep(every)
    return None


def main():
    name = sys.argv[1] if len(sys.argv) > 1 else "failure-spike"
    sc = SCENARIOS[name]
    log(f"Drill '{name}' against {BASE}")
    s, _ = call("GET", "/actuator/health", timeout=180)  # wakes a sleeping free-tier instance
    if s != 200:
        sys.exit(f"App not healthy: {s}")
    call("POST", "/api/admin/chaos/reset", admin=True)

    traffic = Traffic(sc["rate"])
    traffic.start()
    log("warming up traffic for 60s")
    time.sleep(60)

    path, params = sc["start"]
    injected = datetime.now(timezone.utc)
    s, body = call("POST", path, params=params, admin=True)
    if s != 200:
        traffic.stop.set()
        sys.exit(f"Fault injection failed ({s}): {body}. Is ADMIN_TOKEN right?")
    log(f"fault injected: {path} {params}")

    incident = wait(lambda: incident_for(sc["alert"], injected), DETECT_TIMEOUT)
    detected = datetime.now(timezone.utc)
    call("POST", "/api/admin/chaos/reset", admin=True)
    removed = datetime.now(timezone.utc)
    log("fault removed")
    if not incident:
        traffic.stop.set()
        report(name, sc, None, injected, None, None, False, traffic)
        sys.exit(f"No {sc['alert']} incident within {DETECT_TIMEOUT}s")

    created = datetime.fromisoformat(incident["createdAt"].replace("Z", "+00:00"))
    log(f"incident {incident['key']} raised {int((created - injected).total_seconds())}s after injection")
    diagnosed = sc["expect"] in (incident.get("probableCause") or "")
    log(f"diagnosis named the injected fault: {diagnosed}")

    def resolved():
        s2, i = call("GET", f"/ops/incidents/{incident['key']}")
        return i if s2 == 200 and i.get("status") == "RESOLVED" else None

    final = wait(resolved, RESOLVE_TIMEOUT, every=15)
    traffic.stop.set()
    report(name, sc, incident, injected, removed, final, diagnosed, traffic)
    if not final:
        sys.exit(f"Incident {incident['key']} not resolved within {RESOLVE_TIMEOUT}s")


def report(name, sc, incident, injected, removed, final, diagnosed, traffic):
    def secs(a, b):
        return f"{int((b - a).total_seconds())}s" if a and b else "-"

    created = datetime.fromisoformat(incident["createdAt"].replace("Z", "+00:00")) if incident else None
    resolved_at = datetime.fromisoformat(final["resolvedAt"].replace("Z", "+00:00")) if final else None
    rows = [("Scenario", name), ("Alert", sc["alert"]),
            ("Incident", incident["key"] if incident else "none"),
            ("Priority", incident["priority"] if incident else "-"),
            ("Fault injected → incident raised (time to detect)", secs(injected, created)),
            ("Diagnosis named the injected fault", "yes" if diagnosed else "no"),
            ("Fault removed → incident resolved (time to recover)", secs(removed, resolved_at)),
            ("Drill traffic", f"{traffic.sent} requests, {traffic.errors} errors")]
    md = "\n".join([f"### Incident drill: {name}", "", "| | |", "|---|---|"] + [f"| {k} | {v} |" for k, v in rows])
    print("\n" + md)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as f:
            f.write(md + "\n")


if __name__ == "__main__":
    main()
