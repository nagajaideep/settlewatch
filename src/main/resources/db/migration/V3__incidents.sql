-- Incident tickets raised by the SRE bot. Stored in the application database so they survive
-- redeploys on hosts with ephemeral disks, and so the ops console can show them.

CREATE TABLE incidents (
    id               BIGSERIAL PRIMARY KEY,
    incident_key     VARCHAR(32)  NOT NULL UNIQUE,      -- e.g. INC-12
    dedupe_label     VARCHAR(80)  NOT NULL,             -- one open incident per alert fingerprint
    alertname        VARCHAR(80)  NOT NULL,
    status           VARCHAR(10)  NOT NULL CHECK (status IN ('OPEN', 'RESOLVED')),
    priority         VARCHAR(4)   NOT NULL,
    summary          VARCHAR(300) NOT NULL,
    probable_cause   TEXT         NOT NULL,
    body_markdown    TEXT         NOT NULL,
    drill            BOOLEAN      NOT NULL DEFAULT false,
    jira_key         VARCHAR(32),
    jira_url         VARCHAR(300),
    alert_started_at TIMESTAMPTZ,                       -- when the alert condition began
    created_at       TIMESTAMPTZ  NOT NULL DEFAULT now(),
    resolved_at      TIMESTAMPTZ
);

CREATE UNIQUE INDEX uq_incidents_open_label ON incidents (dedupe_label) WHERE status = 'OPEN';
CREATE INDEX idx_incidents_created_at ON incidents (created_at DESC);

CREATE TABLE incident_events (
    id           BIGSERIAL PRIMARY KEY,
    incident_id  BIGINT      NOT NULL REFERENCES incidents (id) ON DELETE CASCADE,
    at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    message      TEXT        NOT NULL
);

CREATE INDEX idx_incident_events_incident ON incident_events (incident_id, at);

-- Query statistics for slow-query diagnosis. Optional: hosts without the extension still migrate.
DO $$
BEGIN
    CREATE EXTENSION IF NOT EXISTS pg_stat_statements;
EXCEPTION WHEN OTHERS THEN
    RAISE NOTICE 'pg_stat_statements not available: %', SQLERRM;
END $$;
