package com.settlewatch.web;

import com.settlewatch.config.SecurityProperties;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockFilterChain;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;

import static org.assertj.core.api.Assertions.assertThat;

class TokenAuthFilterTest {

    private final TokenAuthFilter filter = new TokenAuthFilter(new SecurityProperties("adm", "met", "hook"));

    private int status(String method, String uri, String header, String value) throws Exception {
        MockHttpServletRequest req = new MockHttpServletRequest(method, uri);
        if (header != null) {
            req.addHeader(header, value);
        }
        MockHttpServletResponse res = new MockHttpServletResponse();
        filter.doFilter(req, res, new MockFilterChain());
        return res.getStatus();
    }

    @Test
    void adminMutationsNeedTheAdminToken() throws Exception {
        assertThat(status("POST", "/api/admin/chaos/reset", null, null)).isEqualTo(401);
        assertThat(status("POST", "/api/admin/chaos/reset", "X-Admin-Token", "nope")).isEqualTo(401);
        assertThat(status("POST", "/api/admin/chaos/reset", "X-Admin-Token", "adm")).isEqualTo(200);
        assertThat(status("GET", "/api/admin/chaos", null, null)).isEqualTo(200); // read-only status stays open
    }

    @Test
    void metricsAndWebhookNeedBearerTokens() throws Exception {
        assertThat(status("GET", "/actuator/prometheus", null, null)).isEqualTo(401);
        assertThat(status("GET", "/actuator/prometheus", "Authorization", "Bearer met")).isEqualTo(200);
        assertThat(status("POST", "/ops/alerts", "Authorization", "Bearer met")).isEqualTo(401);
        assertThat(status("POST", "/ops/alerts", "Authorization", "bearer hook")).isEqualTo(200);
    }

    @Test
    void everythingElseIsUntouched() throws Exception {
        assertThat(status("GET", "/api/trades/X", null, null)).isEqualTo(200);
        assertThat(status("GET", "/actuator/health", null, null)).isEqualTo(200);
    }

    @Test
    void unsetTokensDisableTheChecks() throws Exception {
        TokenAuthFilter open = new TokenAuthFilter(new SecurityProperties("", null, ""));
        MockHttpServletResponse res = new MockHttpServletResponse();
        open.doFilter(new MockHttpServletRequest("POST", "/api/admin/chaos/reset"), res, new MockFilterChain());
        assertThat(res.getStatus()).isEqualTo(200);
    }
}
