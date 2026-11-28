"""
Runs against a real PostgreSQL when TEST_DATABASE_URL is set (CI provides one); skipped otherwise.
Creates the same tables as the app's Flyway migration V3.
"""
import os
from pathlib import Path

import pytest

from sre_bot.app import create_app
from sre_bot.collectors import Result
from sre_bot.config import Config, jdbc_to_conninfo
from sre_bot.tickets import PostgresTicketer, _timestamp_or_none

DB = os.environ.get("TEST_DATABASE_URL")
MIGRATION = Path(__file__).resolve().parents[2] / "src/main/resources/db/migration/V3__incidents.sql"


def test_jdbc_url_conversion_handles_special_characters():
    info = jdbc_to_conninfo("jdbc:postgresql://ep-x.aws.neon.tech/neondb?sslmode=require", "owner", "p@ss w'rd")
    assert "host=ep-x.aws.neon.tech" in info and "dbname=neondb" in info and "sslmode=require" in info
    assert "p@ss w\\'rd" in info  # quoted, not broken


def test_rfc3339_nanoseconds_trimmed_for_postgres():
    assert _timestamp_or_none("2026-11-23T13:33:15.418123456Z") == "2026-11-23T13:33:15.418123Z"
    assert _timestamp_or_none("2026-11-23T13:33:15Z") == "2026-11-23T13:33:15Z"
    assert _timestamp_or_none("0001-01-01T00:00:00Z") is None


class StubCollector:
    def __getattr__(self, name):
        return lambda *a, **k: Result(error="offline")

    def chaos_status(self):
        return Result({"failureRateOverride": 0.5, "apiLatencyMs": 0, "hoggedConnections": 0})

    def failure_breakdown(self, minutes):
        return Result({"minutes": minutes, "settled": 10, "sample": [],
                       "by_reason": [{"key": "SSI_MISMATCH", "n": 30}], "by_counterparty": [], "by_isin": []})


@pytest.fixture
def db():
    if not DB:
        pytest.skip("TEST_DATABASE_URL not set")
    import psycopg
    with psycopg.connect(DB, autocommit=True) as conn:
        conn.execute("DROP TABLE IF EXISTS incident_events, incidents CASCADE")
        conn.execute(MIGRATION.read_text())
    yield DB


def test_incident_lifecycle_in_postgres(db):
    cfg = Config(database_url=db, app_public_url="https://demo.example")
    app = create_app(cfg, collector=StubCollector(), ticketer=PostgresTicketer(cfg)).test_client()
    alert = {"status": "firing", "fingerprint": "fp1", "startsAt": "2026-11-28T10:00:00.123456789Z",
             "labels": {"alertname": "SettlementFailureSpike", "severity": "critical"},
             "annotations": {"summary": "fail rate high"}}

    created = app.post("/alerts", json={"alerts": [alert]}).get_json()["results"][0]
    assert created["action"] == "created" and created["ticket"].startswith("INC-")
    assert created["url"] == f"https://demo.example/incidents/{created['ticket']}"
    assert app.post("/alerts", json={"alerts": [alert]}).get_json()["results"][0]["action"] == "commented-still-firing"

    resolved = dict(alert, status="resolved", endsAt="2026-11-28T10:20:00Z")
    assert app.post("/alerts", json={"alerts": [resolved]}).get_json()["results"][0]["action"] == "commented-resolved"

    import psycopg
    with psycopg.connect(db) as conn:
        status, drill, started, n_events = conn.execute("""
            SELECT status, drill, alert_started_at, (SELECT count(*) FROM incident_events e WHERE e.incident_id = i.id)
            FROM incidents i WHERE incident_key = %s""", (created["ticket"],)).fetchone()
    assert status == "RESOLVED" and drill is True and n_events == 2
    assert started.isoformat().startswith("2026-11-28T10:00:00.123456")

    # the alert firing again opens a fresh incident
    again = app.post("/alerts", json={"alerts": [alert]}).get_json()["results"][0]
    assert again["action"] == "created" and again["ticket"] != created["ticket"]
