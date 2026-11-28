package com.settlewatch.ops;

import java.time.Duration;
import java.time.Instant;
import java.util.List;

public record Incident(String key, String alertname, String status, String priority, String summary,
                       String probableCause, String bodyMarkdown, boolean drill, String jiraKey, String jiraUrl,
                       Instant alertStartedAt, Instant createdAt, Instant resolvedAt, List<Event> events) {

    public record Event(Instant at, String message) {
    }

    /** Time from the alert condition starting to the ticket existing (mean time to detect, per incident). */
    public Duration timeToTicket() {
        return alertStartedAt == null ? null : Duration.between(alertStartedAt, createdAt);
    }

    /** Time the incident stayed open. */
    public Duration openFor() {
        return resolvedAt == null ? null : Duration.between(createdAt, resolvedAt);
    }

    public static String human(Duration d) {
        if (d == null) {
            return "-";
        }
        long s = Math.max(0, d.toSeconds());
        return s >= 3600 ? "%dh %02dm".formatted(s / 3600, (s % 3600) / 60)
                : s >= 60 ? "%dm %02ds".formatted(s / 60, s % 60) : s + "s";
    }
}
