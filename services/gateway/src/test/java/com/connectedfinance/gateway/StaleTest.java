package com.connectedfinance.gateway;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.HashMap;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

/** The stale flag in every response: no applied feed, or a feed an operator paused (failure injection from the analyst console). */
class StaleTest {
    static Map<String, Object> watermark(String pausedAt) {
        Map<String, Object> w = new HashMap<>(Map.of("feed", "postgres-b", "position", 3, "pendingEvents", 0));
        w.put("pausedAt", pausedAt);  // the read tool returns null when the feed runs
        return w;
    }

    @Test
    void noWatermarkIsStale() {
        assertTrue(ApiController.stale(List.of()));
    }

    @Test
    void aRunningFeedIsNotStale() {
        assertFalse(ApiController.stale(List.of(watermark(null))));
    }

    @Test
    void aPausedFeedIsStale() {
        assertTrue(ApiController.stale(List.of(watermark(null), watermark("2026-12-18T10:00:00Z"))));
    }
}
