package com.settlewatch.service;

import org.springframework.stereotype.Component;

import java.time.Clock;
import java.util.concurrent.atomic.AtomicLong;

/** Remembers when the system last did real work, so background jobs can back off when it's idle. */
@Component
public class ActivityTracker {

    private final Clock clock;
    private final AtomicLong lastActivityMillis;

    public ActivityTracker(Clock clock) {
        this.clock = clock;
        this.lastActivityMillis = new AtomicLong(clock.millis()); // start active so due trades settle at boot
    }

    public void touch() {
        lastActivityMillis.set(clock.millis());
    }

    public long millisSinceLastActivity() {
        return clock.millis() - lastActivityMillis.get();
    }
}
