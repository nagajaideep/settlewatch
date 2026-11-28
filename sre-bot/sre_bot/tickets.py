"""
Ticket rendering and delivery. Two backends share one interface:
  JiraTicketer   - Jira Cloud REST API v3 (works on the free plan)
  DryRunTicketer - writes Markdown files, used when no Jira credentials are configured
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import requests

from .config import Config
from .diagnosis import Diagnosis, now_iso

log = logging.getLogger(__name__)


@dataclass
class Ticket:
    key: str
    url: str


class Ticketer(Protocol):
    def find_open(self, label: str) -> Ticket | None: ...
    def create(self, summary: str, diagnosis: Diagnosis, alert: dict, labels: list[str]) -> Ticket: ...
    def comment(self, ticket: Ticket, text: str) -> None: ...
    def resolve(self, ticket: Ticket, text: str) -> None: ...


def incident_label(alert: dict) -> str:
    fp = alert.get("fingerprint") or re.sub(r"\W", "", json.dumps(alert.get("labels", {}), sort_keys=True))[:16]
    return f"settlewatch-{fp[:16]}"


def ticket_summary(d: Diagnosis) -> str:
    drill = "[DRILL] " if d.fault_injection_active else ""
    return f"{drill}[{d.priority}] {d.alertname}: {d.title}"[:250]


def _fields(d: Diagnosis, alert: dict, cfg: Config) -> list[tuple[str, str]]:
    labels = alert.get("labels", {})
    runbook = alert.get("annotations", {}).get("runbook", "docs/runbooks.md")
    return [
        ("Priority (ITIL)", f"{d.priority} (impact {d.impact}, urgency {d.urgency})"),
        ("Service", labels.get("service", "settlewatch")),
        ("Category", "Incident / " + labels.get("service", "application")),
        ("Detected", alert.get("startsAt", now_iso())),
        ("Detection source", detection_source(alert)),
        ("Runbook", cfg.runbook_base_url + runbook),
        ("Dashboard", f"{cfg.grafana_url}/d/settlewatch-main"),
    ]


def detection_source(alert: dict) -> str:
    """Grafana-managed alerts carry a grafana_folder label and a /alerting/ generator URL."""
    if "grafana_folder" in alert.get("labels", {}) or "/alerting/" in alert.get("generatorURL", ""):
        return "Grafana alert rule → webhook → SettleWatch SRE bot"
    return "Prometheus alert → Alertmanager → SettleWatch SRE bot"


def _cell(v: Any) -> str:
    return str(v).replace("|", "\\|").replace("\n", " ")


def render_markdown(d: Diagnosis, alert: dict, cfg: Config) -> str:
    out = [f"# {ticket_summary(d)}", ""]
    out += [f"- **{k}:** {v}" for k, v in _fields(d, alert, cfg)]
    desc = alert.get("annotations", {}).get("description")
    if desc:
        out += ["", f"> {desc}"]
    out += ["", "## Probable cause", d.probable_cause or "Unknown", "", "## Evidence"]
    out += [f"- {e}" for e in d.evidence] or ["- none collected"]
    out += ["", "## Recommended actions"] + [f"{i}. {a}" for i, a in enumerate(d.actions, 1)]
    for title, rows in d.tables.items():
        out += ["", f"## {title}"]
        if not rows:
            out.append("_none_")
            continue
        cols = list(rows[0].keys())
        out += ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
        out += ["| " + " | ".join(_cell(r.get(c)) for c in cols) + " |" for r in rows]
    out += ["", "## Recent WARN/ERROR log lines", "```"] + (d.logs[-10:] or ["(none)"]) + ["```"]
    if d.gaps:
        out += ["", "## Data gaps"] + [f"- {g}" for g in d.gaps]
    out += ["", f"_Raised automatically by SettleWatch SRE bot at {now_iso()}._"]
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- Atlassian Document Format

def _text(t: str, bold=False) -> dict:
    node = {"type": "text", "text": t}
    if bold:
        node["marks"] = [{"type": "strong"}]
    return node


def _para(*parts) -> dict:
    return {"type": "paragraph", "content": [p if isinstance(p, dict) else _text(p) for p in parts if p]}


def _heading(t: str) -> dict:
    return {"type": "heading", "attrs": {"level": 3}, "content": [_text(t)]}


def _list(items: list[str], ordered=False) -> dict:
    return {"type": "orderedList" if ordered else "bulletList",
            "content": [{"type": "listItem", "content": [_para(i)]} for i in items]}


def _code(lines: list[str]) -> dict:
    return {"type": "codeBlock", "attrs": {}, "content": [_text("\n".join(lines) or "(none)")]}


def _table(rows: list[dict]) -> dict:
    cols = list(rows[0].keys())
    header = {"type": "tableRow", "content": [
        {"type": "tableHeader", "content": [_para(c)]} for c in cols]}
    body = [{"type": "tableRow", "content": [
        {"type": "tableCell", "content": [_para(str(r.get(c, "")) or "-")]} for c in cols]} for r in rows]
    return {"type": "table", "content": [header] + body}


def render_adf(d: Diagnosis, alert: dict, cfg: Config) -> dict:
    content = [_list([f"{k}: {v}" for k, v in _fields(d, alert, cfg)])]
    desc = alert.get("annotations", {}).get("description")
    if desc:
        content.append(_para(desc))
    content += [_heading("Probable cause"), _para(d.probable_cause or "Unknown"),
                _heading("Evidence"), _list(d.evidence or ["none collected"]),
                _heading("Recommended actions"), _list(d.actions or ["Investigate"], ordered=True)]
    for title, rows in d.tables.items():
        content.append(_heading(title))
        content.append(_table(rows) if rows else _para("none"))
    content += [_heading("Recent WARN/ERROR log lines"), _code(d.logs[-10:])]
    if d.gaps:
        content += [_heading("Data gaps"), _list(d.gaps)]
    content.append(_para(_text(f"Raised automatically by SettleWatch SRE bot at {now_iso()}.")))
    return {"type": "doc", "version": 1, "content": content}


# ---------------------------------------------------------------- backends

class JiraTicketer:
    def __init__(self, cfg: Config, session: requests.Session | None = None):
        self.cfg = cfg
        self.http = session or requests.Session()
        self.http.auth = (cfg.jira_email, cfg.jira_api_token)
        self.http.headers.update({"Accept": "application/json", "Content-Type": "application/json"})

    def _url(self, path: str) -> str:
        return f"{self.cfg.jira_base_url}/rest/api/3/{path}"

    def _browse(self, key: str) -> str:
        return f"{self.cfg.jira_base_url}/browse/{key}"

    def find_open(self, label: str) -> Ticket | None:
        jql = (f'project = "{self.cfg.jira_project_key}" AND labels = "{label}" '
               f'AND statusCategory != Done ORDER BY created DESC')
        r = self.http.get(self._url("search/jql"), params={"jql": jql, "maxResults": 1, "fields": "key"},
                          timeout=10)
        r.raise_for_status()
        issues = r.json().get("issues", [])
        return Ticket(issues[0]["key"], self._browse(issues[0]["key"])) if issues else None

    def create(self, summary: str, diagnosis: Diagnosis, alert: dict, labels: list[str]) -> Ticket:
        payload = {"fields": {
            "project": {"key": self.cfg.jira_project_key},
            "issuetype": {"name": self.cfg.jira_issue_type},
            "summary": summary,
            "labels": labels,
            "description": render_adf(diagnosis, alert, self.cfg),
        }}
        r = self.http.post(self._url("issue"), data=json.dumps(payload), timeout=15)
        if r.status_code >= 400:
            raise RuntimeError(f"Jira create failed ({r.status_code}): {r.text[:500]}")
        key = r.json()["key"]
        log.info("Created Jira issue %s", key)
        return Ticket(key, self._browse(key))

    def comment(self, ticket: Ticket, text: str) -> None:
        body = {"body": {"type": "doc", "version": 1, "content": [_para(text)]}}
        r = self.http.post(self._url(f"issue/{ticket.key}/comment"), data=json.dumps(body), timeout=10)
        r.raise_for_status()

    def resolve(self, ticket: Ticket, text: str) -> None:
        # Workflow transitions differ between Jira projects, so record the recovery and leave closing to a human.
        self.comment(ticket, text)


class DryRunTicketer:
    """Writes tickets as Markdown so the whole flow works without a Jira account."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.dir = Path(cfg.tickets_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.index_file = self.dir / "index.json"

    def _index(self) -> dict:
        try:
            return json.loads(self.index_file.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            return {"next": 1, "open": {}}

    def _save(self, idx: dict) -> None:
        self.index_file.write_text(json.dumps(idx, indent=2))

    def find_open(self, label: str) -> Ticket | None:
        key = self._index()["open"].get(label)
        return Ticket(key, str(self.dir / f"{key}.md")) if key else None

    def create(self, summary: str, diagnosis: Diagnosis, alert: dict, labels: list[str]) -> Ticket:
        idx = self._index()
        key = f"{self.cfg.jira_project_key}-{idx['next']}"
        idx["next"] += 1
        for label in labels:
            if label.startswith("settlewatch-"):
                idx["open"][label] = key
        self._save(idx)
        path = self.dir / f"{key}.md"
        path.write_text(f"<!-- labels: {', '.join(labels)} -->\n" + render_markdown(diagnosis, alert, self.cfg))
        log.info("DRY RUN: wrote ticket %s", path)
        return Ticket(key, str(path))

    def comment(self, ticket: Ticket, text: str) -> None:
        with open(self.dir / f"{ticket.key}.md", "a") as f:
            f.write(f"\n---\n**Comment ({now_iso()}):** {text}\n")

    def resolve(self, ticket: Ticket, text: str) -> None:
        self.comment(ticket, text)
        idx = self._index()
        idx["open"] = {k: v for k, v in idx["open"].items() if v != ticket.key}
        self._save(idx)


class PostgresTicketer:
    """
    Stores incidents in the application database (tables from Flyway migration V3), so they survive
    redeploys on hosts with ephemeral disks and appear on the app's Incidents page. When Jira is
    configured, each incident is mirrored to a Jira issue and the Jira key is stored alongside.
    """

    def __init__(self, cfg: Config, jira: JiraTicketer | None = None, connect=None):
        self.cfg = cfg
        self.jira = jira
        if connect is None:
            import psycopg
            connect = lambda: psycopg.connect(cfg.database_conninfo, connect_timeout=10)  # noqa: E731
        self._connect = connect

    def _url(self, key: str) -> str:
        return f"{self.cfg.app_public_url}/incidents/{key}" if self.cfg.app_public_url else key

    def find_open(self, label: str) -> Ticket | None:
        with self._connect() as conn:
            row = conn.execute("SELECT incident_key FROM incidents WHERE dedupe_label = %s AND status = 'OPEN'",
                               (label,)).fetchone()
        return Ticket(row[0], self._url(row[0])) if row else None

    def create(self, summary: str, diagnosis: Diagnosis, alert: dict, labels: list[str]) -> Ticket:
        label = next((l for l in labels if l.startswith("settlewatch-")), labels[-1])
        body = render_markdown(diagnosis, alert, self.cfg)
        started = alert.get("startsAt")
        with self._connect() as conn:
            incident_id = conn.execute("SELECT nextval('incidents_id_seq')").fetchone()[0]
            key = f"INC-{incident_id}"
            conn.execute("""
                INSERT INTO incidents (id, incident_key, dedupe_label, alertname, status, priority, summary,
                                       probable_cause, body_markdown, drill, alert_started_at)
                VALUES (%s, %s, %s, %s, 'OPEN', %s, %s, %s, %s, %s, %s::timestamptz)""",
                (incident_id, key, label, diagnosis.alertname, diagnosis.priority, summary[:300],
                 diagnosis.probable_cause or "Unknown", body, diagnosis.fault_injection_active,
                 _timestamp_or_none(started)))
        log.info("Recorded incident %s", key)
        if self.jira:
            try:
                jt = self.jira.create(f"{key} {summary}"[:250], diagnosis, alert, labels)
                with self._connect() as conn:
                    conn.execute("UPDATE incidents SET jira_key = %s, jira_url = %s WHERE id = %s",
                                 (jt.key, jt.url, incident_id))
                self._event(incident_id, f"Mirrored to Jira as {jt.key}")
            except Exception as e:  # noqa: BLE001 - Jira being down must not lose the incident
                log.exception("Jira mirror failed for %s", key)
                self._event(incident_id, f"Jira sync failed: {e}"[:500])
        return Ticket(key, self._url(key))

    def comment(self, ticket: Ticket, text: str) -> None:
        self._event_by_key(ticket.key, text)
        self._mirror(ticket, lambda jt: self.jira.comment(jt, text))

    def resolve(self, ticket: Ticket, text: str) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE incidents SET status = 'RESOLVED', resolved_at = now() "
                         "WHERE incident_key = %s AND status = 'OPEN'", (ticket.key,))
        self._event_by_key(ticket.key, text)
        self._mirror(ticket, lambda jt: self.jira.resolve(jt, text))

    def _mirror(self, ticket: Ticket, action) -> None:
        if not self.jira:
            return
        with self._connect() as conn:
            row = conn.execute("SELECT jira_key, jira_url FROM incidents WHERE incident_key = %s",
                               (ticket.key,)).fetchone()
        if row and row[0]:
            try:
                action(Ticket(row[0], row[1]))
            except Exception:  # noqa: BLE001
                log.exception("Jira mirror update failed for %s", ticket.key)

    def _event(self, incident_id: int, message: str) -> None:
        with self._connect() as conn:
            conn.execute("INSERT INTO incident_events (incident_id, message) VALUES (%s, %s)",
                         (incident_id, message))

    def _event_by_key(self, key: str, message: str) -> None:
        with self._connect() as conn:
            conn.execute("INSERT INTO incident_events (incident_id, message) "
                         "SELECT id, %s FROM incidents WHERE incident_key = %s", (message, key))


def _timestamp_or_none(value: str | None) -> str | None:
    """Alertmanager and Grafana send RFC 3339 times; Postgres accepts at most microseconds."""
    if not value or value.startswith("0001-01-01"):
        return None
    m = re.match(r"^(.*?\.\d{1,6})\d*(Z|[+-]\d\d:\d\d)$", value)
    return m.group(1) + m.group(2) if m else value


def make_ticketer(cfg: Config) -> Ticketer:
    jira = JiraTicketer(cfg) if cfg.jira_enabled else None
    if cfg.incident_store == "postgres":
        return PostgresTicketer(cfg, jira=jira)
    return jira or DryRunTicketer(cfg)
