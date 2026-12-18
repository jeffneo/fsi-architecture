package com.connectedfinance.gateway;

import java.math.BigInteger;
import java.util.AbstractMap;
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
 * Architecture C: group exposure for one portfolio from the canonical tools exposure_snapshot and position_group_assignments.
 * Mirrors services/exposure/exposure.py (the golden tests compare both, and the Spark job, with the answer key).
 * One group per position; alternate paths count once; conflicting groups go to review; unresolved value stays in the
 * denominator as unknown weight. Money is exact (BigInteger on minor units); basis points round half up.
 */
@Component
public class Exposure {
    static final int LIMIT_BPS = 4000;
    static final int MAX_POSITIONS = 1000;
    static final List<String> TOOLS = List.of("ontology_versions", "exposure_snapshot", "position_group_assignments");
    static final Set<String> UNRESOLVED = Set.of("conflict", "circular", "truncated", "missing-issuer");
    static final BigInteger TEN_K = BigInteger.valueOf(10000);

    private final ToolRunner tools;

    public Exposure(ToolRunner tools) {
        this.tools = tools;
    }

    static long bps(BigInteger value, BigInteger total) {
        if (total.signum() == 0) {
            return 0;
        }
        BigInteger two = BigInteger.TWO;
        return value.multiply(TEN_K).multiply(two).add(total).divide(total.multiply(two)).longValueExact();
    }

    static boolean breached(BigInteger value, BigInteger total, int limitBps) {
        return total.signum() > 0 && value.multiply(TEN_K).compareTo(total.multiply(BigInteger.valueOf(limitBps))) > 0;
    }

    static BigInteger big(Object v) {
        return BigInteger.valueOf(((Number) v).longValue());
    }

    @SuppressWarnings("unchecked")
    public Map<String, Object> exposure(Caller caller, String portfolioId, String asOf, String snapshotId,
                                        Map<String, Object> definition) {
        Map<String, Object> snap = tools.run(caller, "exposure_snapshot", Map.of("tenant", caller.tenant(),
                "portfolioId", portfolioId, "asOf", asOf, "snapshotId", snapshotId)).get(0);
        if (snap.get("snapshotId") == null) {
            throw new ApiException(HttpStatus.NOT_FOUND, "no_snapshot", (snapshotId.isEmpty()
                    ? "no valued holdings snapshot" : "snapshot " + snapshotId) + " published by " + asOf
                    + " for " + portfolioId);
        }
        List<Map<String, Object>> rows = tools.run(caller, "position_group_assignments", Map.of("tenant",
                caller.tenant(), "portfolioId", portfolioId, "snapshotId", snap.get("snapshotId"), "asOf", asOf,
                "definitionId", definition.get("definitionId"), "limit", MAX_POSITIONS + 1));
        if (rows.size() > MAX_POSITIONS) {
            throw new ApiException(HttpStatus.UNPROCESSABLE_CONTENT, "too_many_positions",
                    "more than " + MAX_POSITIONS + " positions; use the Spark job");
        }
        Set<String> currencies = new TreeSet<>();
        BigInteger total = BigInteger.ZERO;
        for (var r : rows) {
            currencies.add((String) r.get("currency"));
            total = total.add(big(r.get("valueMinor")));
        }
        if (currencies.size() > 1) {
            throw new ApiException(HttpStatus.UNPROCESSABLE_CONTENT, "mixed_currency",
                    "positions in " + currencies + ": no dated FX rate is applied here");
        }
        Map<String, BigInteger> direct = new LinkedHashMap<>();
        Map<String, Map<String, Object>> groups = new LinkedHashMap<>();
        Map<String, Map<String, Object>> disputed = new LinkedHashMap<>();
        List<Map<String, Object>> unknown = new ArrayList<>();
        List<Map<String, Object>> review = new ArrayList<>();
        List<Map<String, Object>> positions = new ArrayList<>();
        Set<String> evidence = new TreeSet<>();
        BigInteger unknownMinor = BigInteger.ZERO;
        BigInteger assigned = BigInteger.ZERO;
        for (var r : rows) {
            BigInteger v = big(r.get("valueMinor"));
            String issuer = (String) r.get("issuerId");
            String status = (String) r.get("status");
            direct.merge(issuer, v, BigInteger::add);
            if (UNRESOLVED.contains(status)) {
                unknownMinor = unknownMinor.add(v);
                unknown.add(Scenes.ordered("positionId", r.get("positionId"), "status", status, "valueMinor",
                        v.longValueExact(), "candidateGroupIds", r.get("candidateGroupIds")));
                if ("conflict".equals(status)) {
                    List<String> candidates = new ArrayList<>((List<String>) r.get("candidateGroupIds"));
                    candidates.sort(Comparator.naturalOrder());
                    review.add(Scenes.ordered("positionId", r.get("positionId"), "issuerId", issuer,
                            "candidateGroupIds", candidates, "reason", "conflicting groups"));
                }
            } else {
                assigned = assigned.add(v);
                var g = groups.computeIfAbsent((String) r.get("groupId"), k -> new LinkedHashMap<>(Map.of(
                        "valueMinor", BigInteger.ZERO, "members", new TreeSet<String>(),
                        "positionIds", new TreeSet<String>())));
                g.put("valueMinor", ((BigInteger) g.get("valueMinor")).add(v));
                for (List<String> path : (List<List<String>>) r.get("groupPaths")) {
                    ((Set<String>) g.get("members")).addAll(path);
                }
                ((Set<String>) g.get("positionIds")).add((String) r.get("positionId"));
            }
            if (r.get("disputedGroupId") != null) {
                var d = disputed.computeIfAbsent((String) r.get("disputedGroupId"), k -> new LinkedHashMap<>(Map.of(
                        "valueMinor", BigInteger.ZERO, "positionIds", new TreeSet<String>(),
                        "hopIds", new TreeSet<String>())));
                d.put("valueMinor", ((BigInteger) d.get("valueMinor")).add(v));
                ((Set<String>) d.get("positionIds")).add((String) r.get("positionId"));
                for (List<String> hops : (List<List<String>>) r.get("disputedHopIds")) {
                    ((Set<String>) d.get("hopIds")).addAll(hops);
                }
            }
            for (String e : (List<String>) r.get("evidenceIds")) {
                evidence.add("doc:" + e);
            }
            Map<String, Object> p = new LinkedHashMap<>();
            for (String k : List.of("positionId", "securityId", "issuerId", "valueMinor", "currency", "status",
                    "groupId", "groupPaths", "groupHopIds", "disputedGroupId", "disputedHopIds", "evidenceIds")) {
                p.put(k, r.get(k));
            }
            positions.add(p);
        }
        final BigInteger t = total;
        List<Map<String, Object>> directOut = new ArrayList<>();
        for (var e : sorted(direct.entrySet().stream().map(x -> (Map.Entry<String, Object>) new AbstractMap.SimpleEntry<String, Object>(
                x.getKey(), x.getValue())).toList())) {
            directOut.add(entry("issuerId", e.getKey(), (BigInteger) e.getValue(), t, Map.of()));
        }
        List<Map<String, Object>> groupOut = new ArrayList<>();
        List<String> breaches = new ArrayList<>();
        for (var e : sortedMaps(groups)) {
            var g = e.getValue();
            BigInteger v = (BigInteger) g.get("valueMinor");
            groupOut.add(entry("groupId", e.getKey(), v, t, Scenes.ordered(
                    "members", new ArrayList<>((Set<String>) g.get("members")),
                    "positionIds", new ArrayList<>((Set<String>) g.get("positionIds")))));
            if (breached(v, t, LIMIT_BPS)) {
                breaches.add(e.getKey());
            }
        }
        breaches.sort(Comparator.naturalOrder());
        List<Map<String, Object>> disputedOut = new ArrayList<>();
        for (var e : sortedMaps(disputed)) {
            var d = e.getValue();
            disputedOut.add(entry("groupId", e.getKey(), (BigInteger) d.get("valueMinor"), t, Scenes.ordered(
                    "positionIds", new ArrayList<>((Set<String>) d.get("positionIds")),
                    "hopIds", new ArrayList<>((Set<String>) d.get("hopIds")))));
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("portfolioId", portfolioId);
        out.put("snapshot", snap);
        out.put("currency", currencies.isEmpty() ? null : currencies.iterator().next());
        out.put("totalMinor", total.longValueExact());
        out.put("limitBps", LIMIT_BPS);
        out.put("direct", directOut);
        out.put("groups", groupOut);
        out.put("disputed", disputedOut);
        out.put("unknown", Scenes.ordered("valueMinor", unknownMinor.longValueExact(), "bps", bps(unknownMinor, total),
                "positions", unknown));
        out.put("review", review);
        out.put("breaches", breaches);
        out.put("positions", positions);
        out.put("reconciliation", Scenes.ordered("positions", rows.size(), "positionsMinor", total.longValueExact(),
                "assignedMinor", assigned.longValueExact(), "unknownMinor", unknownMinor.longValueExact(),
                "balanced", assigned.add(unknownMinor).equals(total)));
        out.put("definition", Definitions.stated(definition));
        out.put("evidenceIds", new ArrayList<>(evidence));
        return out;
    }

    static Map<String, Object> entry(String key, String id, BigInteger v, BigInteger total, Map<String, Object> extra) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put(key, id);
        m.put("valueMinor", v.longValueExact());
        m.put("bps", bps(v, total));
        m.put("breached", breached(v, total, LIMIT_BPS));
        m.putAll(extra);
        return m;
    }

    /** Largest value first, then ID, with the null ID (no issuer) after the named ones. */
    static List<Map.Entry<String, Object>> sorted(List<Map.Entry<String, Object>> in) {
        List<Map.Entry<String, Object>> out = new ArrayList<>(in);
        out.sort(Comparator.<Map.Entry<String, Object>, BigInteger>comparing(e -> (BigInteger) e.getValue())
                .reversed()
                .thenComparing(e -> e.getKey() == null)
                .thenComparing(e -> e.getKey() == null ? "" : e.getKey()));
        return out;
    }

    static List<Map.Entry<String, Map<String, Object>>> sortedMaps(Map<String, Map<String, Object>> in) {
        List<Map.Entry<String, Map<String, Object>>> out = new ArrayList<>(in.entrySet());
        out.sort(Comparator.<Map.Entry<String, Map<String, Object>>, BigInteger>comparing(
                        e -> (BigInteger) e.getValue().get("valueMinor")).reversed()
                .thenComparing(e -> e.getKey() == null ? "" : e.getKey()));
        return out;
    }
}
