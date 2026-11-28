package com.settlewatch.web;

import com.settlewatch.config.SecurityProperties;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;

/**
 * Shared-secret protection for the three surfaces that must not be open on a public deployment:
 * <ul>
 *   <li>mutating fault-injection calls ({@code POST /api/admin/**}): header {@code X-Admin-Token}</li>
 *   <li>the Prometheus scrape endpoint ({@code /actuator/prometheus}): {@code Authorization: Bearer}</li>
 *   <li>the alert webhook ({@code POST /ops/alerts}): {@code Authorization: Bearer}</li>
 * </ul>
 * Each check is skipped when its token is not configured.
 */
@Component
@Order(Ordered.HIGHEST_PRECEDENCE + 10)
public class TokenAuthFilter extends OncePerRequestFilter {

    private final SecurityProperties tokens;

    public TokenAuthFilter(SecurityProperties tokens) {
        this.tokens = tokens;
    }

    @Override
    protected void doFilterInternal(HttpServletRequest req, HttpServletResponse res, FilterChain chain)
            throws ServletException, IOException {
        String uri = req.getRequestURI();
        boolean mutating = !"GET".equals(req.getMethod()) && !"HEAD".equals(req.getMethod());

        if (uri.startsWith("/api/admin/") && mutating && SecurityProperties.isSet(tokens.adminToken())
                && !matches(tokens.adminToken(), req.getHeader("X-Admin-Token"))) {
            reject(res, "X-Admin-Token header missing or wrong");
            return;
        }
        if (uri.equals("/actuator/prometheus") && SecurityProperties.isSet(tokens.metricsToken())
                && !matches(tokens.metricsToken(), bearer(req))) {
            reject(res, "Bearer token required for metrics");
            return;
        }
        if (uri.startsWith("/ops/alerts") && SecurityProperties.isSet(tokens.webhookToken())
                && !matches(tokens.webhookToken(), bearer(req))) {
            reject(res, "Bearer token required for the alert webhook");
            return;
        }
        chain.doFilter(req, res);
    }

    private static String bearer(HttpServletRequest req) {
        String h = req.getHeader("Authorization");
        return h != null && h.regionMatches(true, 0, "Bearer ", 0, 7) ? h.substring(7).trim() : null;
    }

    /** Constant-time comparison so the token can't be guessed byte by byte from response timing. */
    private static boolean matches(String expected, String given) {
        return given != null && MessageDigest.isEqual(expected.getBytes(StandardCharsets.UTF_8),
                given.getBytes(StandardCharsets.UTF_8));
    }

    private static void reject(HttpServletResponse res, String detail) throws IOException {
        res.setStatus(HttpStatus.UNAUTHORIZED.value());
        res.setContentType(MediaType.APPLICATION_PROBLEM_JSON_VALUE);
        res.getWriter().write("{\"status\":401,\"title\":\"Unauthorized\",\"detail\":\"" + detail + "\"}");
    }
}
