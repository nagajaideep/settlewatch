package com.settlewatch.service;

import com.settlewatch.config.SettlementProperties;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import org.junit.jupiter.api.Test;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneId;
import java.time.ZoneOffset;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.*;

class SettlementSchedulerTest {

    /** Clock the test can move forward. */
    static class MutableClock extends Clock {
        Instant now = Instant.parse("2026-11-28T10:00:00Z");
        void advance(Duration d) { now = now.plus(d); }
        @Override public ZoneId getZone() { return ZoneOffset.UTC; }
        @Override public Clock withZone(ZoneId zone) { return this; }
        @Override public Instant instant() { return now; }
    }

    private final MutableClock clock = new MutableClock();
    private final SettlementEngine engine = mock(SettlementEngine.class);
    private final ActivityTracker activity = new ActivityTracker(clock);
    // active: every 10s; quiet after 10 min idle: every 15 min
    private final SettlementProperties props = new SettlementProperties(10_000, 500, 0.0, 1, 600_000, 900_000);
    private final SettlementScheduler scheduler = new SettlementScheduler(engine,
            new SettlementMetrics(new SimpleMeterRegistry()), activity, props, clock);

    @Test
    void sweepsEveryTickWhileActive() {
        when(engine.sweep()).thenReturn(new SettlementEngine.SweepResult(0, 0, 0));
        scheduler.run();
        clock.advance(Duration.ofSeconds(10));
        scheduler.run();
        verify(engine, times(2)).sweep();
    }

    @Test
    void backsOffInQuietModeAndWakesOnActivity() {
        when(engine.sweep()).thenReturn(new SettlementEngine.SweepResult(0, 0, 0));
        clock.advance(Duration.ofMinutes(11));           // no activity for 11 min: quiet
        scheduler.run();                                  // first quiet sweep runs
        clock.advance(Duration.ofSeconds(10));
        scheduler.run();                                  // skipped: next quiet sweep is 15 min away
        verify(engine, times(1)).sweep();

        activity.touch();                                 // a trade is booked
        clock.advance(Duration.ofSeconds(10));
        scheduler.run();
        verify(engine, times(2)).sweep();
        assertThat(scheduler.shouldSweep()).isFalse();    // just swept
    }

    @Test
    void settlingTradesKeepsTheEngineActive() {
        when(engine.sweep()).thenReturn(new SettlementEngine.SweepResult(5, 5, 0));
        clock.advance(Duration.ofMinutes(11));
        scheduler.run();                                  // processes 5 trades, so it counts as activity
        clock.advance(Duration.ofSeconds(10));
        scheduler.run();
        verify(engine, times(2)).sweep();
    }
}
