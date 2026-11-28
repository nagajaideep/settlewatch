package com.settlewatch;

import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.actuate.observability.AutoConfigureObservability;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.client.TestRestTemplate;
import org.springframework.boot.testcontainers.service.connection.ServiceConnection;
import org.springframework.http.*;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.testcontainers.containers.PostgreSQLContainer;
import org.testcontainers.junit.jupiter.Container;
import org.testcontainers.junit.jupiter.Testcontainers;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicReference;

import static org.assertj.core.api.Assertions.assertThat;

/** Token protection, the alert webhook relay and the incidents API against a real database. */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties = {
        "settlewatch.settlement.scheduler-enabled=false",
        "logging.file.name=target/it-ops.log",
        "settlewatch.security.admin-token=adm",
        "settlewatch.security.metrics-token=met",
        "settlewatch.security.webhook-token=hook"
})
@Testcontainers(disabledWithoutDocker = true)
@AutoConfigureObservability // tests disable metrics export by default
class OpsEndpointsIT {

    @Container
    @ServiceConnection
    static PostgreSQLContainer<?> postgres = new PostgreSQLContainer<>("postgres:16-alpine");

    static final AtomicReference<String> botReceived = new AtomicReference<>();
    static final HttpServer fakeBot = startFakeBot();

    static HttpServer startFakeBot() {
        try {
            HttpServer s = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
            s.createContext("/alerts", ex -> {
                botReceived.set(new String(ex.getRequestBody().readAllBytes(), StandardCharsets.UTF_8));
                byte[] out = "{\"results\":[{\"action\":\"created\",\"ticket\":\"INC-1\"}]}".getBytes();
                ex.getResponseHeaders().add("Content-Type", "application/json");
                ex.sendResponseHeaders(200, out.length);
                ex.getResponseBody().write(out);
                ex.close();
            });
            s.start();
            return s;
        } catch (IOException e) {
            throw new IllegalStateException(e);
        }
    }

    @DynamicPropertySource
    static void botUrl(DynamicPropertyRegistry r) {
        r.add("settlewatch.sre-bot.url", () -> "http://127.0.0.1:" + fakeBot.getAddress().getPort());
    }

    @AfterAll
    static void stop() {
        fakeBot.stop(0);
    }

    @Autowired
    TestRestTemplate http;
    @Autowired
    JdbcTemplate jdbc;

    private static HttpEntity<String> json(String body, String bearer) {
        HttpHeaders h = new HttpHeaders();
        h.setContentType(MediaType.APPLICATION_JSON);
        if (bearer != null) {
            h.setBearerAuth(bearer);
        }
        return new HttpEntity<>(body, h);
    }

    @Test
    void webhookIsAuthenticatedAndRelayedToTheBot() {
        String payload = "{\"alerts\":[{\"status\":\"firing\",\"labels\":{\"alertname\":\"X\"}}]}";
        assertThat(http.postForEntity("/ops/alerts", json(payload, null), String.class).getStatusCode().value())
                .isEqualTo(401);

        ResponseEntity<String> ok = http.postForEntity("/ops/alerts", json(payload, "hook"), String.class);
        assertThat(ok.getStatusCode()).isEqualTo(HttpStatus.OK);
        assertThat(ok.getBody()).contains("INC-1");
        assertThat(botReceived.get()).isEqualTo(payload);
    }

    @Test
    void metricsNeedTheirToken() {
        assertThat(http.getForEntity("/actuator/prometheus", String.class).getStatusCode().value()).isEqualTo(401);
        HttpHeaders h = new HttpHeaders();
        h.setBearerAuth("met");
        ResponseEntity<String> r = http.exchange("/actuator/prometheus", HttpMethod.GET, new HttpEntity<>(h), String.class);
        assertThat(r.getStatusCode()).isEqualTo(HttpStatus.OK);
        assertThat(r.getBody()).contains("settlewatch_settlements_total");
    }

    @Test
    void chaosNeedsTheAdminToken() {
        assertThat(http.postForEntity("/api/admin/chaos/reset", null, String.class).getStatusCode().value())
                .isEqualTo(401);
        HttpHeaders h = new HttpHeaders();
        h.set("X-Admin-Token", "adm");
        assertThat(http.postForEntity("/api/admin/chaos/reset", new HttpEntity<>(h), String.class).getStatusCode())
                .isEqualTo(HttpStatus.OK);
        assertThat(http.getForEntity("/api/admin/chaos", String.class).getStatusCode()).isEqualTo(HttpStatus.OK);
    }

    @Test
    @SuppressWarnings("unchecked")
    void incidentsWrittenByTheBotAreServedByTheApp() {
        jdbc.update("""
                INSERT INTO incidents (incident_key, dedupe_label, alertname, status, priority, summary,
                                       probable_cause, body_markdown, drill, alert_started_at, created_at, resolved_at)
                VALUES ('INC-900', 'settlewatch-abc', 'HighApiLatency', 'RESOLVED', 'P3', 'p95 high',
                        'Missing index', '# ticket', true, now() - interval '5 min', now() - interval '3 min', now())""");

        List<Map<String, Object>> list = http.getForObject("/ops/incidents", List.class);
        assertThat(list).extracting(m -> m.get("key")).contains("INC-900");

        Map<String, Object> stats = http.getForObject("/ops/incidents/stats", Map.class);
        assertThat(((Number) stats.get("avgSecondsToTicket")).doubleValue()).isBetween(110.0, 130.0);

        assertThat(http.getForEntity("/incidents/INC-900", String.class).getBody()).contains("Missing index");
        assertThat(http.getForEntity("/ops/incidents/NOPE", String.class).getStatusCode()).isEqualTo(HttpStatus.NOT_FOUND);
    }

    @Test
    @SuppressWarnings("unchecked")
    void resetReleasesHeldConnectionsImmediately() throws Exception {
        HttpHeaders h = new HttpHeaders();
        h.set("X-Admin-Token", "adm");
        http.postForEntity("/api/admin/chaos/hog-connections?connections=2&seconds=120", new HttpEntity<>(h), String.class);
        long deadline = System.currentTimeMillis() + 10_000;
        while (((Number) http.getForObject("/api/admin/chaos", Map.class).get("hoggedConnections")).intValue() < 2) {
            assertThat(System.currentTimeMillis()).isLessThan(deadline);
            Thread.sleep(100);
        }
        http.postForEntity("/api/admin/chaos/reset", new HttpEntity<>(h), String.class);
        deadline = System.currentTimeMillis() + 5_000;
        while (((Number) http.getForObject("/api/admin/chaos", Map.class).get("hoggedConnections")).intValue() > 0) {
            assertThat(System.currentTimeMillis()).as("hogs released after reset").isLessThan(deadline);
            Thread.sleep(100);
        }
    }
}
