package com.connectedfinance.gateway;

import java.math.BigInteger;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;

/**
 * Architecture F: the business impact of a price correction. The valuation delta comes from the deterministic job
 * (jobs/f_impact/valuation.py), recorded in the graph; nothing is recomputed here. The graph traces where it lands
 * (portfolios, client accounts), the lineage downstream of the price's dataset (pipelines, datasets, reports, owners)
 * and candidate entitlement paths to the affected portfolios. Every candidate is confirmed with an OpenFGA Check:
 * at asOf (currently authorized) and at the first instant of the exposure window its path was in force (could see
 * the bad figures). A candidate OpenFGA denies at both is not shown, only counted.
 */
@Component
public class Incident {
    static final List<String> TOOLS = List.of("price_versions", "valuation_deltas", "lineage_downstream",
            "reports_downstream", "entitlement_candidates");
    static final int MAX_ROWS = 1000;

    /** Runs one Check; the gateway's is OpenFGA, tests pass a stub. */
    @FunctionalInterface
    interface Checker {
        OpenFga.Check check(String storeId, String modelId, String user, String relation, String object, String at);
    }

    private final ToolRunner tools;
    private final OpenFga fga;

    public Incident(ToolRunner tools, OpenFga fga) {
        this.tools = tools;
        this.fga = fga;
    }

    static BigInteger big(Object v) {
        return BigInteger.valueOf(((Number) v).longValue());
    }

    @SuppressWarnings("unchecked")
    public Map<String, Object> impact(Caller caller, String priceId, String asOf) {
        String t = caller.tenant();
        List<Map<String, Object>> versions = tools.run(caller, "price_versions",
                Map.of("tenant", t, "priceId", priceId, "asOf", asOf));
        if (versions.isEmpty()) {
            throw new ApiException(HttpStatus.NOT_FOUND, "no_price", "no version of " + priceId + " known by " + asOf);
        }
        Map<String, Object> good = versions.get(versions.size() - 1);
        if (good.get("supersedesVersion") == null) {
            throw new ApiException(HttpStatus.NOT_FOUND, "no_correction",
                    "no correction of " + priceId + " known by " + asOf);
        }
        Map<String, Object> bad = versions.stream()
                .filter(v -> v.get("version").equals(good.get("supersedesVersion"))).findFirst()
                .orElseThrow(() -> new ApiException(HttpStatus.NOT_FOUND, "no_correction",
                        "superseded version not visible by " + asOf));
        String incidentId = priceId + ":v" + bad.get("version") + "-v" + good.get("version");
        List<Map<String, Object>> deltas = tools.run(caller, "valuation_deltas",
                Map.of("tenant", t, "incidentId", incidentId));
        if (deltas.isEmpty()) {
            throw new ApiException(HttpStatus.CONFLICT, "not_computed", "no valuation delta recorded for "
                    + incidentId + "; run python -m jobs.f_impact.valuation (make seed runs it)");
        }
        Map<String, Object> window = new LinkedHashMap<>();
        window.put("from", bad.get("observedAt"));
        window.put("to", good.get("observedAt"));

        // valuation: as recorded by the job
        List<Map<String, Object>> byPortfolio = new ArrayList<>();
        List<Map<String, Object>> byClient = new ArrayList<>();
        Map<String, BigInteger> clientSum = new TreeMap<>();
        BigInteger total = BigInteger.ZERO;
        int notLanded = 0;
        Set<String> currencies = new LinkedHashSet<>();
        List<String> evidence = new ArrayList<>(List.of("price:" + priceId + ":v" + bad.get("version"),
                "price:" + priceId + ":v" + good.get("version")));
        for (var d : deltas) {
            currencies.add((String) d.get("currency"));
            if (!Boolean.TRUE.equals(d.get("landed"))) {
                notLanded++;
            }
            evidence.add("valuationDelta:" + d.get("deltaId"));
            Map<String, Object> row = new LinkedHashMap<>();
            if ("Portfolio".equals(d.get("targetType"))) {
                row.put("portfolioId", d.get("targetId"));
                row.put("units", d.get("units"));
                row.put("deltaMinor", d.get("deltaMinor"));
                byPortfolio.add(row);
                total = total.add(big(d.get("deltaMinor")));
            } else {
                row.put("clientAccountId", d.get("targetId"));
                row.put("portfolioId", d.get("portfolioId"));
                row.put("shareBps", d.get("shareBps"));
                row.put("deltaMinor", d.get("deltaMinor"));
                byClient.add(row);
                clientSum.merge((String) d.get("portfolioId"), big(d.get("deltaMinor")), BigInteger::add);
            }
        }
        if (currencies.size() != 1) {
            throw new ApiException(HttpStatus.UNPROCESSABLE_CONTENT, "mixed_currency",
                    "deltas in " + currencies + ": no dated FX rate is applied here");
        }
        List<Map<String, Object>> reconciliation = new ArrayList<>();
        for (var p : byPortfolio) {
            BigInteger pd = big(p.get("deltaMinor"));
            BigInteger cs = clientSum.getOrDefault((String) p.get("portfolioId"), BigInteger.ZERO);
            Map<String, Object> r = new LinkedHashMap<>();
            r.put("portfolioId", p.get("portfolioId"));
            r.put("portfolioDeltaMinor", pd.longValueExact());
            r.put("allocatedToClientsMinor", cs.longValueExact());
            r.put("unallocatedMinor", pd.subtract(cs).longValueExact());
            reconciliation.add(r);
        }

        // lineage: downstream of the price's dataset, as of asOf
        String dataset = (String) bad.get("datasetId");
        List<Map<String, Object>> datasets = dataset == null ? List.of() : tools.run(caller, "lineage_downstream",
                Map.of("tenant", t, "datasetId", dataset, "asOf", asOf));
        List<String> datasetIds = datasets.stream().map(d -> (String) d.get("datasetId")).toList();
        List<Map<String, Object>> reports = datasetIds.isEmpty() ? List.of() : tools.run(caller, "reports_downstream",
                Map.of("tenant", t, "datasetIds", datasetIds, "asOf", asOf));
        Set<String> pipelines = new LinkedHashSet<>();
        List<String> path = new ArrayList<>();
        for (var d : datasets) {
            evidence.add("dataset:" + d.get("datasetId"));
            for (var p : (List<List<String>>) d.get("paths")) {
                for (int i = 1; i < p.size(); i += 2) {
                    pipelines.add(p.get(i));
                }
                if (p.size() > path.size()) {
                    path = p;
                }
            }
        }
        pipelines.forEach(p -> evidence.add("pipeline:" + p));
        Map<String, Object> owners = new LinkedHashMap<>();
        datasets.forEach(d -> owners.put((String) d.get("datasetId"), d.get("ownerTeamId")));
        Set<String> affectedTargets = new LinkedHashSet<>();
        byPortfolio.forEach(p -> affectedTargets.add((String) p.get("portfolioId")));
        byClient.forEach(c -> affectedTargets.add((String) c.get("clientAccountId")));
        List<Map<String, Object>> reportRows = new ArrayList<>();
        for (var r : reports) {
            owners.put((String) r.get("reportId"), r.get("ownerTeamId"));
            evidence.add("report:" + r.get("reportId"));
            List<String> covers = new ArrayList<>((List<String>) r.get("portfolios"));
            covers.addAll((List<String>) r.get("clientAccounts"));
            Map<String, Object> row = new LinkedHashMap<>(r);
            row.put("affectedCoverage", covers.stream().filter(affectedTargets::contains).toList());
            reportRows.add(row);
        }

        // entitlements: graph candidates, each confirmed by OpenFGA
        List<String> portfolioIds = byPortfolio.stream().map(p -> (String) p.get("portfolioId")).toList();
        List<Map<String, Object>> candidates = tools.run(caller, "entitlement_candidates",
                Map.of("tenant", t, "portfolioIds", portfolioIds));
        if (candidates.size() > MAX_ROWS) {
            throw new ApiException(HttpStatus.UNPROCESSABLE_CONTENT, "too_many_candidates",
                    "more than " + MAX_ROWS + " candidate paths");
        }
        Map<String, Object> advisers = advisers(candidates, asOf, (String) window.get("from"),
                (String) window.get("to"), fga::check);
        for (var g : List.of("authorized", "exposureWindowOnly")) {
            for (var a : (List<Map<String, Object>>) advisers.get(g)) {
                for (var v : (List<Map<String, Object>>) a.get("paths")) {
                    for (var tid : (List<String>) v.get("tupleIds")) {
                        evidence.add("fgaTuple:" + tid);
                    }
                }
            }
        }

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("incidentId", incidentId);
        out.put("priceId", priceId);
        out.put("securityId", bad.get("securityId"));
        out.put("snapshotId", deltas.get(0).get("snapshotId"));
        out.put("versions", versions.stream().map(v -> {
            Map<String, Object> m = new LinkedHashMap<>();
            for (var k : List.of("version", "priceMinor", "priceScale", "currency", "observedAt", "supersedesVersion",
                    "sourceCatalog")) {
                m.put(k, v.get(k));
            }
            return m;
        }).toList());
        out.put("exposureWindow", window);
        out.put("currency", currencies.iterator().next());
        out.put("overstatementMinor", total.longValueExact());
        out.put("byPortfolio", byPortfolio);
        out.put("byClientAccount", byClient);
        out.put("reconciliation", reconciliation);
        out.put("calculation", Scenes.ordered("method", deltas.get(0).get("method"), "computedAt",
                deltas.get(0).get("computedAt"), "where", "jobs/f_impact/valuation.py, recorded; not recomputed"));
        out.put("lineage", Scenes.ordered("sourceDataset", dataset == null ? "" : dataset, "path", path,
                "pipelines", List.copyOf(pipelines), "datasets", datasets));
        out.put("reports", reportRows);
        out.put("owners", owners);
        out.put("advisers", Scenes.ordered("authorized", advisers.get("authorized"),
                "exposureWindowOnly", advisers.get("exposureWindowOnly")));
        out.put("checks", advisers.get("checks"));
        out.put("evidenceIds", evidence.stream().distinct().toList());
        out.put("exclusions", Scenes.ordered("candidatesDeniedByOpenFGA", advisers.get("denied"),
                "deltasNotLanded", notLanded));
        return out;
    }

    /**
     * Confirm candidate paths. A principal is authorized when OpenFGA allows viewer on an affected portfolio at asOf;
     * otherwise it is in the exposure window only when OpenFGA allows it at the first instant of the window its path
     * was in force. Anyone OpenFGA denies at both is dropped and counted in denied.
     */
    @SuppressWarnings("unchecked")
    static Map<String, Object> advisers(List<Map<String, Object>> candidates, String asOf, String windowFrom,
                                        String windowTo, Checker checker) {
        Map<String, List<Map<String, Object>>> byPrincipal = new TreeMap<>();
        for (var c : candidates) {
            byPrincipal.computeIfAbsent((String) c.get("principalId"), k -> new ArrayList<>()).add(c);
        }
        List<Map<String, Object>> authorized = new ArrayList<>();
        List<Map<String, Object>> windowOnly = new ArrayList<>();
        List<Map<String, Object>> checks = new ArrayList<>();
        int denied = 0;
        Instant from = Instant.parse(windowFrom);
        Instant to = Instant.parse(windowTo);
        for (var e : byPrincipal.entrySet()) {
            String user = "user:" + e.getKey();
            Set<String> nowObjects = new LinkedHashSet<>();
            Set<String> windowObjects = new LinkedHashSet<>();
            List<Map<String, Object>> paths = new ArrayList<>();
            Map<String, Boolean> nowCache = new TreeMap<>();
            for (var c : e.getValue()) {
                String obj = "portfolio:" + c.get("portfolioId");
                String store = (String) c.get("storeId");
                String model = (String) c.get("modelId");
                Boolean nowOk = nowCache.get(obj);
                if (nowOk == null) {
                    OpenFga.Check ck = checker.check(store, model, user, "viewer", obj, asOf);
                    checks.add(ck.asMap());
                    nowOk = ck.allowed();
                    nowCache.put(obj, nowOk);
                }
                Instant start = c.get("validFrom") == null ? from : Instant.parse((String) c.get("validFrom"));
                Instant first = start.isAfter(from) ? start : from;
                Instant until = c.get("validUntil") == null ? null : Instant.parse((String) c.get("validUntil"));
                boolean overlaps = first.isBefore(to) && (until == null || first.isBefore(until));
                boolean windowOk = false;
                if (overlaps) {
                    OpenFga.Check ck = checker.check(store, model, user, "viewer", obj, first.toString());
                    checks.add(ck.asMap());
                    windowOk = ck.allowed();
                }
                if (nowOk) {
                    nowObjects.add((String) c.get("portfolioId"));
                }
                if (windowOk) {
                    windowObjects.add((String) c.get("portfolioId"));
                }
                if (nowOk || windowOk) {
                    Map<String, Object> p = new LinkedHashMap<>();
                    p.put("portfolioId", c.get("portfolioId"));
                    p.put("relation", c.get("relation"));
                    p.put("viaTeam", c.get("viaTeam"));
                    p.put("delegatedBy", c.get("delegatedBy"));
                    p.put("tupleIds", c.get("tupleIds"));
                    p.put("validFrom", c.get("validFrom"));
                    p.put("validUntil", c.get("validUntil"));
                    p.put("allowedAtAsOf", nowOk);
                    p.put("allowedInWindowAt", windowOk ? first.toString() : null);
                    paths.add(p);
                }
            }
            Map<String, Object> a = new LinkedHashMap<>();
            a.put("principalId", e.getKey());
            if (!nowObjects.isEmpty()) {
                a.put("portfolios", List.copyOf(nowObjects));
                a.put("notify", true);
                a.put("paths", paths);
                authorized.add(a);
            } else if (!windowObjects.isEmpty()) {
                a.put("portfolios", List.copyOf(windowObjects));
                a.put("notify", false);
                a.put("reason", "could see the affected figures while the incorrect price was live; no access now, "
                        + "so nothing new is sent");
                a.put("paths", paths);
                windowOnly.add(a);
            } else {
                denied++;
            }
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("authorized", authorized);
        out.put("exposureWindowOnly", windowOnly);
        out.put("checks", checks);
        out.put("denied", denied);
        return out;
    }
}
