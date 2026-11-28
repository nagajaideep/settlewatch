package com.settlewatch.config;

import org.springframework.boot.context.properties.ConfigurationProperties;

/** Optional shared-secret tokens. An empty token leaves that surface open (local development). */
@ConfigurationProperties(prefix = "settlewatch.security")
public record SecurityProperties(String adminToken, String metricsToken, String webhookToken) {

    public static boolean isSet(String token) {
        return token != null && !token.isBlank();
    }
}
