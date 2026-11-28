package com.settlewatch.service;

import com.settlewatch.config.SettlementProperties;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.time.Clock;

/**
 * Drives the settlement engine. Kept separate from {@link SettlementEngine} so the call goes through
 * Spring's transactional proxy.
 * <p>
 * Active mode sweeps every {@code sweep-interval-ms}. After {@code active-window-ms} without bookings or
 * settlements it drops to quiet mode and sweeps every {@code idle-sweep-interval-ms}, so a serverless
 * database can suspend while nobody is using the app.
 */
@Component
@ConditionalOnProperty(name = "settlewatch.settlement.scheduler-enabled", havingValue = "true", matchIfMissing = true)
public class SettlementScheduler {

    private static final Logger log = LoggerFactory.getLogger(SettlementScheduler.class);

    private final SettlementEngine engine;
    private final SettlementMetrics metrics;
    private final ActivityTracker activity;
    private final SettlementProperties props;
    private final Clock clock;
    private long lastSweepMillis = Long.MIN_VALUE / 2;
    private boolean quiet;

    public SettlementScheduler(SettlementEngine engine, SettlementMetrics metrics, ActivityTracker activity,
                               SettlementProperties props, Clock clock) {
        this.engine = engine;
        this.metrics = metrics;
        this.activity = activity;
        this.props = props;
        this.clock = clock;
    }

    @Scheduled(fixedDelayString = "${settlewatch.settlement.sweep-interval-ms}",
            initialDelayString = "${settlewatch.settlement.sweep-interval-ms}")
    public void run() {
        if (!shouldSweep()) {
            return;
        }
        lastSweepMillis = clock.millis();
        try {
            SettlementEngine.SweepResult result = metrics.sweepTimer().record(engine::sweep);
            if (result != null && result.processed() > 0) {
                activity.touch();
            }
        } catch (Exception e) {
            log.error("Settlement sweep failed: {}", e.getMessage(), e);
        }
    }

    boolean shouldSweep() {
        boolean nowQuiet = activity.millisSinceLastActivity() > props.activeWindowMs();
        if (nowQuiet != quiet) {
            quiet = nowQuiet;
            log.info(quiet ? "Settlement engine entering quiet mode (sweep every {} ms)"
                           : "Settlement engine active again (sweep every {} ms)",
                    quiet ? props.idleSweepIntervalMs() : props.sweepIntervalMs());
        }
        long interval = quiet ? props.idleSweepIntervalMs() : props.sweepIntervalMs();
        return clock.millis() - lastSweepMillis >= interval - 50; // tolerate scheduler jitter
    }
}
