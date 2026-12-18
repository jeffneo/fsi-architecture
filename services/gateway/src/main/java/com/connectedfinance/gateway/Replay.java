package com.connectedfinance.gateway;

import java.io.IOException;
import java.net.URI;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;
import org.neo4j.driver.Session;
import org.neo4j.driver.exceptions.Neo4jException;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import tools.jackson.databind.json.JsonMapper;

/**
 * POST /demo/replay, local mode only. Applies a fixture's events through the generated sink statements (the same
 * statements the Python replay and the Kafka connector run), one transaction each, classifying outcomes by the problems the
 * statements return (they never throw for data problems); then opens alert candidates through the canonical write tool. Mirrors graph/sink.py apply_events.
 */
@Component
public class Replay {
    static final Pattern RUN = Pattern.compile("^[a-z][a-z0-9-]{2,31}$");
    static final Set<String> FIXTURES = Set.of("stream", "a-reversal");
    static final Set<String> LOCAL_HOSTS = Set.of("localhost", "127.0.0.1", "::1", "neo4j");
    static final String BIND = "WITH $event AS __value\n";

    private final CfProperties props;
    private final Contract contract;
    private final ToolRunner tools;
    private final Scenes scenes;
    private final JsonMapper json = JsonMapper.builder().build();

    public Replay(CfProperties props, Contract contract, ToolRunner tools, Scenes scenes) {
        this.props = props;
        this.contract = contract;
        this.tools = tools;
        this.scenes = scenes;
    }

    void requireLocal() {
        String host = URI.create(props.neo4j().uri()).getHost();
        if (!props.localMode() || host == null || !LOCAL_HOSTS.contains(host)) {
            throw new ApiException(HttpStatus.FORBIDDEN, "local_mode_only",
                    "replay runs only in local mode against a local Neo4j");
        }
    }

    @SuppressWarnings("unchecked")
    List<Map<String, Object>> events(String fixture, String run) throws IOException {
        Path file = "stream".equals(fixture)
                ? Path.of(props.seedDir(), run, "events.jsonl")
                : Path.of(props.fixturesDir(), fixture, "events.jsonl");
        if (!Files.exists(file)) {
            throw new ApiException(HttpStatus.NOT_FOUND, "no_fixture", "no events for fixture " + fixture + " run " + run
                    + " (run `make seed RUN=" + run + "`)");
        }
        List<Map<String, Object>> out = new ArrayList<>();
        for (String line : Files.readAllLines(file)) {
            if (!line.isBlank()) {
                Map<String, Object> ev = new LinkedHashMap<>(json.readValue(line, Map.class));
                if ("stream".equals(fixture) && !run.equals(ev.get("run"))) {
                    throw new ApiException(HttpStatus.CONFLICT, "run_mismatch", "event run differs from " + run);
                }
                ev.put("run", run);
                out.add(ev);
            }
        }
        return out;
    }

    public Map<String, Object> replay(String fixture, String run) throws IOException {
        requireLocal();
        if (fixture == null || !FIXTURES.contains(fixture)) {
            throw new ApiException(HttpStatus.BAD_REQUEST, "bad_fixture", "fixture must be one of " + FIXTURES);
        }
        if (run == null || !RUN.matcher(run).matches()) {
            throw new ApiException(HttpStatus.BAD_REQUEST, "bad_run", "run must match " + RUN.pattern());
        }
        List<Map<String, Object>> queue = events(fixture, run);
        int accepted = 0, duplicate = 0, retried = 0, opened = 0, alreadyOpen = 0;
        List<Map<String, Object>> rejected = new ArrayList<>();
        for (int attempt = 0; attempt < 3 && !queue.isEmpty(); attempt++) {
            List<Map<String, Object>> retry = new ArrayList<>();
            for (var ev : queue) {
                String stmt = contract.sinkStatement((String) ev.get("table"));
                if (stmt == null) {
                    rejected.add(Map.of("code", "CF_INVALID", "error", "no feed table " + ev.get("table")));
                    continue;
                }
                org.neo4j.driver.Record row;
                try (Session s = tools.session()) {
                    row = s.executeWrite(tx -> tx.run(BIND + stmt, Map.of("event", ev)).single(), tools.deadline());
                } catch (Neo4jException e) {
                    // only database constraint violations are a data outcome; anything else is an outage
                    String msg = String.valueOf(e.getMessage());
                    if (!(e.code() + msg).contains("ConstraintValidation")) {
                        throw e;
                    }
                    rejected.add(Map.of("code", "CF_INVALID", "error", msg.length() > 300 ? msg.substring(0, 300) : msg));
                    continue;
                }
                List<String> problems = row.get("problems").asList(v -> v.asString());
                if (!problems.isEmpty()) {
                    if (problems.stream().allMatch(x -> x.startsWith("CF_MISSING_ENDPOINT"))) {
                        retry.add(ev);
                    } else {
                        String code = problems.stream().filter(x -> !x.startsWith("CF_MISSING_ENDPOINT"))
                                .findFirst().orElseThrow().split(" ")[0];
                        String msg = String.join("; ", problems);
                        rejected.add(Map.of("code", code, "error", msg.length() > 300 ? msg.substring(0, 300) : msg));
                    }
                    continue;
                }
                boolean existed = row.get("existed").asBoolean();
                if (attempt > 0) {
                    retried++;
                }
                if (existed) {
                    duplicate++;
                } else {
                    accepted++;
                }
                if ("payments".equals(ev.get("table"))) {
                    Boolean created = raiseAlert((String) ev.get("tenant"), (String) ev.get("id"), (String) ev.get("source"));
                    if (created != null) {
                        if (created) {
                            opened++;
                        } else {
                            alreadyOpen++;
                        }
                    }
                }
            }
            queue = retry;
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("fixture", fixture);
        out.put("run", run);
        out.put("events", accepted + duplicate + rejected.size() + queue.size());
        out.put("accepted", accepted);
        out.put("duplicate", duplicate);
        out.put("rejected", rejected.size());
        out.put("retried", retried);
        out.put("pendingRetry", queue.size());
        out.put("alerts", Map.of("opened", opened, "alreadyOpen", alreadyOpen));
        out.put("rejectedEvents", rejected);
        return out;
    }

    /** Same rule as services/alerts/evaluate.py raise_alert. Null when no candidate applies. */
    @SuppressWarnings("unchecked")
    Boolean raiseAlert(String tenant, String paymentId, String source) {
        Map<String, Object> a = scenes.assess(null, tenant, paymentId, null);
        Map<String, Object> payment = (Map<String, Object>) a.get("payment");
        List<Map<String, Object>> paths = (List<Map<String, Object>>) ((Map<String, Object>) a.get("graph")).get("paths");
        if (paths.isEmpty() || !Boolean.TRUE.equals(payment.get("active"))) {
            return null;
        }
        List<String> cases = paths.stream().map(x -> (String) x.get("case")).distinct().sorted().toList();
        long firstVersion = ((List<Map<String, Object>>) payment.get("history")).stream()
                .mapToLong(h -> ((Number) h.get("version")).longValue()).min().orElseThrow();
        List<Map<String, Object>> res = tools.run(null, "alert_candidate_upsert", Map.of("tenant", tenant,
                "run", a.get("run"), "paymentSource", source, "paymentId", paymentId, "paymentVersion", firstVersion,
                "rule", "device-2hop", "caseIds", cases, "observedAt", a.get("asOf")));
        return res.isEmpty() ? null : (Boolean) res.get(0).get("created");
    }
}
