import os
import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Config:
    prometheus_url: str = "http://localhost:9090"
    prometheus_user: str = ""                       # Grafana Cloud: the Prometheus instance ID
    prometheus_password: str = field(default="", repr=False)  # Grafana Cloud: access-policy token
    app_url: str = "http://localhost:8080"
    app_public_url: str = ""                        # used for links to incidents in tickets
    database_url: str = field(default="", repr=False)
    db_jdbc_url: str = ""                           # fallback: reuse the app's DB_URL/DB_USER/DB_PASSWORD
    db_user: str = ""
    db_password: str = field(default="", repr=False)
    app_log_file: str = "../logs/settlewatch.log"
    grafana_url: str = "http://localhost:3000"
    runbook_base_url: str = "https://github.com/nagajaideep/settlewatch/blob/main/"
    incident_store: str = "postgres"                # postgres | files
    jira_base_url: str = ""
    jira_email: str = ""
    jira_api_token: str = field(default="", repr=False)
    jira_project_key: str = "OPS"
    jira_issue_type: str = "Task"
    tickets_dir: str = "tickets"

    @property
    def jira_enabled(self) -> bool:
        return bool(self.jira_base_url and self.jira_email and self.jira_api_token)

    @property
    def prometheus_auth(self):
        return (self.prometheus_user, self.prometheus_password) if self.prometheus_user else None

    @property
    def database_conninfo(self) -> str:
        """libpq connection string, from DATABASE_URL or derived from the app's JDBC settings."""
        if self.database_url:
            return self.database_url
        if self.db_jdbc_url:
            return jdbc_to_conninfo(self.db_jdbc_url, self.db_user, self.db_password)
        return "postgresql://settlewatch:settlewatch@localhost:5432/settlewatch"

    @classmethod
    def from_env(cls) -> "Config":
        d = cls()
        get = lambda name, default: os.environ.get(name) or default  # noqa: E731 - empty string means unset
        return cls(
            prometheus_url=get("PROMETHEUS_URL", d.prometheus_url).rstrip("/"),
            prometheus_user=get("PROMETHEUS_USER", ""),
            prometheus_password=get("PROMETHEUS_PASSWORD", ""),
            app_url=get("APP_URL", d.app_url).rstrip("/"),
            app_public_url=get("APP_PUBLIC_URL", "").rstrip("/"),
            database_url=get("DATABASE_URL", ""),
            db_jdbc_url=get("DB_URL", ""),
            db_user=get("DB_USER", ""),
            db_password=get("DB_PASSWORD", ""),
            app_log_file=get("APP_LOG_FILE", d.app_log_file),
            grafana_url=get("GRAFANA_URL", d.grafana_url).rstrip("/"),
            runbook_base_url=get("RUNBOOK_BASE_URL", d.runbook_base_url),
            incident_store=get("INCIDENT_STORE", d.incident_store),
            jira_base_url=get("JIRA_BASE_URL", "").rstrip("/"),
            jira_email=get("JIRA_EMAIL", ""),
            jira_api_token=get("JIRA_API_TOKEN", ""),
            jira_project_key=get("JIRA_PROJECT_KEY", d.jira_project_key),
            jira_issue_type=get("JIRA_ISSUE_TYPE", d.jira_issue_type),
            tickets_dir=get("TICKETS_DIR", "/data/tickets" if os.path.isdir("/data") else d.tickets_dir),
        )


def jdbc_to_conninfo(jdbc_url: str, user: str, password: str) -> str:
    """jdbc:postgresql://host[:port]/db?sslmode=require -> libpq key/value conninfo (handles special chars)."""
    from psycopg.conninfo import make_conninfo

    m = re.match(r"^jdbc:postgresql://([^/:?]+)(?::(\d+))?/([^?]+)(?:\?(.*))?$", jdbc_url)
    if not m:
        raise ValueError(f"Unrecognised JDBC URL: {jdbc_url!r}")
    host, port, dbname, query = m.groups()
    params = dict(p.split("=", 1) for p in (query or "").split("&") if "=" in p)
    kwargs = {"host": host, "port": port or "5432", "dbname": dbname, "user": user, "password": password}
    if "sslmode" in params:
        kwargs["sslmode"] = params["sslmode"]
    return make_conninfo(**{k: v for k, v in kwargs.items() if v})
