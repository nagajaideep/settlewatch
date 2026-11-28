package com.settlewatch.ops;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientResponseException;

/**
 * Public entry point for alert webhooks (Grafana Cloud or Alertmanager). The request is
 * authenticated by {@code TokenAuthFilter}, then relayed to the SRE bot, which runs on a
 * private port in the same container (or as a sidecar).
 */
@RestController
public class AlertWebhookController {

    private static final Logger log = LoggerFactory.getLogger(AlertWebhookController.class);

    private final RestClient bot;

    public AlertWebhookController(RestClient.Builder builder, @Value("${settlewatch.sre-bot.url}") String botUrl) {
        SimpleClientHttpRequestFactory rf = new SimpleClientHttpRequestFactory();
        rf.setConnectTimeout(3_000);
        rf.setReadTimeout(60_000); // diagnosis queries the DB and Prometheus
        this.bot = builder.baseUrl(botUrl).requestFactory(rf).build();
    }

    @PostMapping(path = "/ops/alerts", consumes = MediaType.APPLICATION_JSON_VALUE,
            produces = MediaType.APPLICATION_JSON_VALUE)
    public ResponseEntity<String> relay(@RequestBody String payload) {
        try {
            String body = bot.post().uri("/alerts").contentType(MediaType.APPLICATION_JSON).body(payload)
                    .retrieve().body(String.class);
            log.info("Relayed alert webhook to SRE bot");
            return ResponseEntity.ok().contentType(MediaType.APPLICATION_JSON).body(body);
        } catch (RestClientResponseException e) {
            log.error("SRE bot rejected alert webhook: {} {}", e.getStatusCode(), e.getResponseBodyAsString());
            return ResponseEntity.status(e.getStatusCode()).body(e.getResponseBodyAsString());
        } catch (Exception e) {
            // 503 makes Grafana/Alertmanager retry the notification
            log.error("SRE bot unreachable for alert webhook: {}", e.getMessage());
            return ResponseEntity.status(503).contentType(MediaType.APPLICATION_JSON)
                    .body("{\"error\":\"SRE bot unavailable\"}");
        }
    }
}
