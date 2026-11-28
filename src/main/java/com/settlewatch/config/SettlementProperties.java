package com.settlewatch.config;

import jakarta.validation.constraints.DecimalMax;
import jakarta.validation.constraints.DecimalMin;
import jakarta.validation.constraints.Min;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.validation.annotation.Validated;

@Validated
@ConfigurationProperties(prefix = "settlewatch.settlement")
public record SettlementProperties(
        @Min(100) long sweepIntervalMs,
        @Min(1) int batchSize,
        @DecimalMin("0.0") @DecimalMax("1.0") double failureRate,
        @Min(0) int settlementCycleDays,
        @Min(0) long activeWindowMs,
        @Min(100) long idleSweepIntervalMs) {

    /** Defaults for tests and callers that don't care about quiet mode. */
    public static SettlementProperties of(long sweepIntervalMs, int batchSize, double failureRate,
                                          int settlementCycleDays) {
        return new SettlementProperties(sweepIntervalMs, batchSize, failureRate, settlementCycleDays,
                600_000, sweepIntervalMs);
    }
}
