package com.connectedfinance.gateway;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;

/**
 * Architecture A and B answers assembled from canonical tools. Mirrors services/alerts/evaluate.py and
 * services/ownership/control.py; tests/golden/test_gateway.py checks both against the same answer keys.
 */
@Component
public class Scenes {
    static final int MAX_DEVICE_DEGREE = 25;
    static final int LIMIT = 100;
    static final int MAX_PATHS = 200;
    static final String FAR_FUTURE = "9999-12-31T23:59:59Z";
    static final List<String> NETWORK_TOOLS =
            List.of("payment_as_of", "account_prior_cases", "account_device_network", "alert_candidates");
    static final List<String> CONTROL_TOOLS = List.of("ontology_versions", "ownership_paths");

    private final ToolRunner tools;

    public Scenes(ToolRunner tools) {
        this.tools = tools;
    }

    /** Architecture A: direct prior-case lookup beside the two-hop device expansion, as of the decision time. */
    @SuppressWarnings("unchecked")
    public Map<String, Object> network(Caller caller, String paymentId, String asOf) {
        String tenant = caller == null ? null : caller.tenant();
        return assess(caller, tenant, paymentId, asOf);
    }

    @SuppressWarnings("unchecked")
    Map<String, Object> assess(Caller caller, String tenant, String paymentId, String asOf) {
        String probe = asOf == null ? FAR_FUTURE : asOf;
        List<Map<String, Object>> pay = tools.run(caller, "payment_as_of",
                Map.of("tenant", tenant, "paymentId", paymentId, "asOf", probe));
        if (pay.isEmpty()) {
            throw new ApiException(HttpStatus.NOT_FOUND, "not_found", "no payment " + paymentId + " known as of " + probe);
        }
        Map<String, Object> p = pay.get(0);
        List<Map<String, Object>> history = (List<Map<String, Object>>) p.get("history");
        String at = asOf != null ? asOf : history.stream().map(h -> (String) h.get("observedAt"))
                .min(Comparator.naturalOrder()).orElseThrow();
        String payer = (String) p.get("payerId");
        List<Map<String, Object>> direct = tools.run(caller, "account_prior_cases",
                Map.of("tenant", tenant, "accountId", payer, "asOf", at, "limit", LIMIT));
        List<Map<String, Object>> rows = tools.run(caller, "account_device_network", Map.of("tenant", tenant,
                "accountId", payer, "asOf", at, "maxDeviceDegree", MAX_DEVICE_DEGREE, "limit", LIMIT));
        List<Map<String, Object>> paths = new ArrayList<>();
        List<Map<String, Object>> hubs = new ArrayList<>();
        List<Map<String, Object>> future = new ArrayList<>();
        for (var r : rows) {
            if (Boolean.TRUE.equals(r.get("hub"))) {
                hubs.add(ordered("deviceId", r.get("deviceId"), "shared", r.get("shared"), "degree", r.get("degree")));
            } else if (r.get("caseId") != null && Boolean.TRUE.equals(r.get("known"))) {
                paths.add(ordered("account", payer, "device", r.get("deviceId"), "linkedAccount", r.get("linkedAccountId"),
                        "case", r.get("caseId"), "deviceSeenAt", r.get("seenAt"), "linkedSeenAt", r.get("linkedSeenAt"),
                        "caseKnownAt", r.get("caseKnownAt")));
            } else if (r.get("caseId") != null) {
                future.add(ordered("caseId", r.get("caseId"), "via", r.get("deviceId"), "knownAt", r.get("caseKnownAt")));
            }
        }
        List<String> directKnown = new ArrayList<>();
        for (var c : direct) {
            if (Boolean.TRUE.equals(c.get("known"))) {
                directKnown.add((String) c.get("caseId"));
            } else {
                future.add(ordered("caseId", c.get("caseId"), "via", "direct", "knownAt", c.get("knownAt")));
            }
        }
        Comparator<Map<String, Object>> byPath = Comparator.comparing((Map<String, Object> m) -> (String) m.get("device"))
                .thenComparing(m -> (String) m.get("linkedAccount")).thenComparing(m -> (String) m.get("case"));
        paths.sort(byPath);
        hubs.sort(Comparator.comparing(m -> (String) m.get("deviceId")));
        future.sort(Comparator.comparing((Map<String, Object> m) -> (String) m.get("caseId"))
                .thenComparing(m -> (String) m.get("via")));
        Set<String> evidence = new TreeSet<>();
        for (var x : paths) {
            evidence.add("case:" + x.get("case"));
            evidence.add("device:" + x.get("device"));
        }
        for (var h : history) {
            evidence.add("payment:" + p.get("paymentId") + ":v" + h.get("version"));
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("payment", ordered("paymentId", p.get("paymentId"), "version", p.get("version"), "status", p.get("type"),
                "active", p.get("active"), "payerId", payer, "payeeId", p.get("payeeId"), "amountMinor",
                p.get("amountMinor"), "currency", p.get("currency"), "history", history));
        out.put("run", p.get("run"));
        out.put("asOf", at);
        out.put("baseline", ordered("method", "direct prior-case lookup", "directPriorCases", directKnown,
                "flagged", !directKnown.isEmpty()));
        out.put("graph", ordered("method", "two-hop device expansion, hubs excluded before expansion", "paths", paths,
                "flagged", !paths.isEmpty()));
        out.put("exclusions", ordered("hubDevices", hubs, "futureCases", future));
        out.put("evidenceIds", List.copyOf(evidence));
        out.put("limits", ordered("hops", 2, "maxDeviceDegree", MAX_DEVICE_DEGREE, "rows", LIMIT));
        if (caller != null) {
            out.put("alerts", tools.run(caller, "alert_candidates", Map.of("tenant", tenant, "paymentId", paymentId)));
        }
        return out;
    }

    /**
     * Architecture B: ownership paths, cumulative stakes, verified control chains, control chains under the business
     * definition in use (architecture G), disputed links and evidence.
     */
    @SuppressWarnings("unchecked")
    public Map<String, Object> control(Caller caller, String partyId, String asOf, Map<String, Object> definition) {
        List<Map<String, Object>> rows = tools.run(caller, "ownership_paths", Map.of("tenant", caller.tenant(),
                "partyId", partyId, "asOf", asOf, "definitionId", definition.get("definitionId"), "limit", MAX_PATHS));
        List<List<String>> prefixes = new ArrayList<>();
        List<List<String>> controlPrefixes = new ArrayList<>();
        List<Map<String, Object>> indirect = new ArrayList<>();
        Set<List<String>> disputed = new TreeSet<>(Scenes::compareLists);
        Set<List<String>> unverified = new TreeSet<>(Scenes::compareLists);
        Set<String> evidence = new TreeSet<>();
        List<List<String>> circular = new ArrayList<>();
        List<List<String>> truncated = new ArrayList<>();
        for (var r : rows) {
            List<String> chain = (List<String>) r.get("chain");
            List<Map<String, Object>> hops = (List<Map<String, Object>>) r.get("hops");
            boolean isCircular = Boolean.TRUE.equals(r.get("circular"));
            if (isCircular) {
                circular.add(chain);
            }
            if (Boolean.TRUE.equals(r.get("truncated"))) {
                truncated.add(chain);
            }
            if (!isCircular && hops.size() >= 2) {
                indirect.add(ordered("path", chain, "stakeBps", r.get("cumulativeStakeBps")));
            }
            List<String> prefix = (List<String>) r.get("verifiedPrefix");
            if (!isCircular && !prefix.isEmpty() && !prefixes.contains(prefix)) {
                prefixes.add(prefix);
            }
            List<String> cp = (List<String>) r.get("controlPrefix");
            if (!isCircular && !cp.isEmpty() && !controlPrefixes.contains(cp)) {
                controlPrefixes.add(cp);
            }
            for (int i = 0; i < hops.size(); i++) {
                var h = hops.get(i);
                List<String> link = List.of(chain.get(i), chain.get(i + 1));
                evidence.add("assertion:" + h.get("assertionId") + ":v" + h.get("version"));
                for (String k : new String[] {"docId", "supersedesDocId"}) {
                    if (h.get(k) != null) {
                        evidence.add("doc:" + h.get(k));
                    }
                }
                if (!Boolean.TRUE.equals(h.get("verifiedControl"))) {
                    (h.get("supersedesDocId") != null ? disputed : unverified).add(link);
                }
            }
        }
        List<List<String>> maximal = maximal(prefixes);
        List<List<String>> controlPaths = maximal(controlPrefixes);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("partyId", partyId);
        out.put("asOf", asOf);
        out.put("indirectInterest", indirect);
        out.put("verifiedControlPaths", maximal);
        out.put("controlPaths", controlPaths);
        out.put("definition", Definitions.stated(definition));
        out.put("disputedLinks", List.copyOf(disputed));
        out.put("unverifiedLinks", List.copyOf(unverified));
        out.put("flags", ordered("circular", circular, "truncated", truncated));
        out.put("paths", rows);
        out.put("evidenceIds", List.copyOf(evidence));
        out.put("limits", ordered("hops", 6, "paths", MAX_PATHS));
        return out;
    }

    static List<List<String>> maximal(List<List<String>> prefixes) {
        List<List<String>> out = new ArrayList<>();
        for (var p : prefixes) {
            if (prefixes.stream().noneMatch(q -> contained(p, q))) {
                out.add(p);
            }
        }
        out.sort(Scenes::compareLists);
        return out;
    }

    static boolean contained(List<String> p, List<String> q) {
        if (p.size() >= q.size()) {
            return false;
        }
        for (int i = 0; i + p.size() <= q.size(); i++) {
            if (q.subList(i, i + p.size()).equals(p)) {
                return true;
            }
        }
        return false;
    }

    static int compareLists(List<String> a, List<String> b) {
        for (int i = 0; i < Math.min(a.size(), b.size()); i++) {
            int c = a.get(i).compareTo(b.get(i));
            if (c != 0) {
                return c;
            }
        }
        return Integer.compare(a.size(), b.size());
    }

    static Map<String, Object> ordered(Object... kv) {
        Map<String, Object> m = new LinkedHashMap<>();
        for (int i = 0; i < kv.length; i += 2) {
            m.put((String) kv[i], kv[i + 1]);
        }
        return m;
    }
}
