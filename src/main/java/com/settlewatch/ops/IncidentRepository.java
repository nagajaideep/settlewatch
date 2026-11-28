package com.settlewatch.ops;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.stereotype.Repository;

import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.time.Instant;
import java.util.List;
import java.util.Optional;

/** Read side of the incidents the SRE bot writes. */
@Repository
public class IncidentRepository {

    private static final String COLUMNS = """
            id, incident_key, alertname, status, priority, summary, probable_cause, body_markdown, drill,
            jira_key, jira_url, alert_started_at, created_at, resolved_at""";

    private final JdbcTemplate jdbc;

    public IncidentRepository(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    public List<Incident> recent(int limit) {
        return jdbc.query("SELECT " + COLUMNS + " FROM incidents ORDER BY created_at DESC LIMIT ?",
                mapper(false), limit);
    }

    public Optional<Incident> byKey(String key) {
        return jdbc.query("SELECT " + COLUMNS + " FROM incidents WHERE incident_key = ?", mapper(true), key)
                .stream().findFirst();
    }

    public Stats stats() {
        return jdbc.queryForObject("""
                SELECT count(*)                                                     AS total,
                       count(*) FILTER (WHERE status = 'OPEN')                      AS open,
                       count(*) FILTER (WHERE drill)                                AS drills,
                       avg(extract(epoch FROM created_at - alert_started_at))
                           FILTER (WHERE alert_started_at IS NOT NULL)              AS avg_detect_s,
                       avg(extract(epoch FROM resolved_at - created_at))
                           FILTER (WHERE resolved_at IS NOT NULL)                   AS avg_open_s
                FROM incidents""", (rs, i) -> new Stats(rs.getLong("total"), rs.getLong("open"),
                rs.getLong("drills"), nullableDouble(rs, "avg_detect_s"), nullableDouble(rs, "avg_open_s")));
    }

    public record Stats(long total, long open, long drills, Double avgSecondsToTicket, Double avgSecondsOpen) {
    }

    private RowMapper<Incident> mapper(boolean withEvents) {
        return (rs, i) -> new Incident(rs.getString("incident_key"), rs.getString("alertname"),
                rs.getString("status"), rs.getString("priority"), rs.getString("summary"),
                rs.getString("probable_cause"), rs.getString("body_markdown"), rs.getBoolean("drill"),
                rs.getString("jira_key"), rs.getString("jira_url"), instant(rs, "alert_started_at"),
                instant(rs, "created_at"), instant(rs, "resolved_at"),
                withEvents ? events(rs.getLong("id")) : List.of());
    }

    private List<Incident.Event> events(long incidentId) {
        return jdbc.query("SELECT at, message FROM incident_events WHERE incident_id = ? ORDER BY at",
                (rs, i) -> new Incident.Event(instant(rs, "at"), rs.getString("message")), incidentId);
    }

    private static Instant instant(ResultSet rs, String col) throws SQLException {
        Timestamp t = rs.getTimestamp(col);
        return t == null ? null : t.toInstant();
    }

    private static Double nullableDouble(ResultSet rs, String col) throws SQLException {
        double v = rs.getDouble(col);
        return rs.wasNull() ? null : v;
    }
}
