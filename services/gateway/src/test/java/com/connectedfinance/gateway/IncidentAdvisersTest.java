package com.connectedfinance.gateway;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.time.Instant;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

/** Architecture F adviser classification against a stub OpenFGA that applies the fixture's grant windows. */
class IncidentAdvisersTest {
    static final String STORE = "01MA3H5452PRKY03HPHWVFPC5C";
    static final String MODEL = "01MA3H5457RPF33B3AH960D8KF";
    static final String WINDOW_FROM = "2026-06-01T06:00:00Z";
    static final String WINDOW_TO = "2026-06-02T09:00:00Z";
    static final String AS_OF = "2026-06-02T12:00:00Z";

    static Map<String, Object> cand(String user, String relation, String via, String from, String until) {
        Map<String, Object> m = new HashMap<>();
        m.put("principalId", user);
        m.put("portfolioId", "FUND2");
        m.put("relation", relation);
        m.put("viaTeam", via);
        m.put("tupleIds", List.of("t-" + user));
        m.put("validFrom", from);
        m.put("validUntil", until);
        m.put("storeId", STORE);
        m.put("modelId", MODEL);
        m.put("delegatedBy", null);
        return m;
    }

    /** Grants as OpenFGA holds them: user -> [from, until). U4 has none. */
    static final Map<String, String[]> GRANTS = Map.of(
            "user:U1", new String[] {"2026-01-01T00:00:00Z", null},
            "user:U2", new String[] {"2026-03-01T00:00:00Z", null},
            "user:U3", new String[] {"2026-01-01T00:00:00Z", "2026-06-01T08:00:00Z"});

    final List<String> calls = new ArrayList<>();

    OpenFga.Check stub(String store, String model, String user, String rel, String obj, String at) {
        calls.add(user + "@" + at);
        String[] g = GRANTS.get(user);
        Instant t = Instant.parse(at);
        boolean ok = g != null && !t.isBefore(Instant.parse(g[0])) && (g[1] == null || t.isBefore(Instant.parse(g[1])));
        return new OpenFga.Check(user, rel, obj, at, store, model, ok);
    }

    @SuppressWarnings("unchecked")
    static List<String> ids(Map<String, Object> out, String group) {
        return ((List<Map<String, Object>>) out.get(group)).stream().map(a -> (String) a.get("principalId")).toList();
    }

    @Test
    void fixtureAdvisersSplitIntoCurrentAndWindowOnly() {
        var out = Incident.advisers(List.of(cand("U1", "adviser", "T1", "2026-01-01T00:00:00Z", null),
                cand("U2", "delegate", null, "2026-03-01T00:00:00Z", null),
                cand("U3", "adviser", null, "2026-01-01T00:00:00Z", "2026-06-01T08:00:00Z")),
                AS_OF, WINDOW_FROM, WINDOW_TO, this::stub);
        assertEquals(List.of("U1", "U2"), ids(out, "authorized"));
        assertEquals(List.of("U3"), ids(out, "exposureWindowOnly"));
        assertEquals(0, out.get("denied"));
        assertTrue(calls.contains("user:U3@2026-06-01T06:00:00Z"), calls.toString());
    }

    @Test
    void aGraphPathOpenFgaDeniesIsNeverShown() {
        // U4 has a stale copied tuple in the graph, but OpenFGA holds no grant: denied at both instants, not shown
        var out = Incident.advisers(List.of(cand("U4", "adviser", null, "2026-01-01T00:00:00Z", null)),
                AS_OF, WINDOW_FROM, WINDOW_TO, this::stub);
        assertEquals(List.of(), ids(out, "authorized"));
        assertEquals(List.of(), ids(out, "exposureWindowOnly"));
        assertEquals(1, out.get("denied"));
    }

    @Test
    void aGrantThatEndedBeforeTheWindowIsNotCheckedInIt() {
        var out = Incident.advisers(List.of(cand("U3", "adviser", null, "2026-01-01T00:00:00Z",
                "2026-05-01T00:00:00Z")), AS_OF, WINDOW_FROM, WINDOW_TO, this::stub);
        assertEquals(1, out.get("denied"));
        assertFalse(calls.stream().anyMatch(c -> c.endsWith(WINDOW_FROM)), calls.toString());
    }
}
