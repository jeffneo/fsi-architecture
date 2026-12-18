package com.connectedfinance.gateway;

import java.io.IOException;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.regex.Pattern;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestAttribute;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import tools.jackson.databind.json.JsonMapper;

/**
 * README endpoints built in Phases 1 to 5. Every response carries the stable fields: requestId, snapshotId, ontologyId,
 * ontologyVersion, asOf, sourceWatermarks, evidenceIds, exclusions, stale. No endpoint accepts Cypher.
 */
@RestController
public class ApiController {
    static final Pattern AS_OF = Pattern.compile("^\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}Z$");
    static final Pattern ID = Pattern.compile("^[A-Za-z0-9_-]{1,64}$");
    static final List<String> MODEL_TOOLS = List.of("model_run_latest");
    private static final JsonMapper JSON = JsonMapper.builder().build();

    static final int MAX_QUESTION = 500;
    private final Scenes scenes;
    private final Exposure exposure;
    private final Research research;
    private final Incident incident;
    private final Replay replay;
    private final ToolRunner tools;
    private final Contract contract;
    private final CfProperties props;
    private final Definitions definitions;
    private final OntologyDiff diff;

    public ApiController(Scenes scenes, Exposure exposure, Research research, Incident incident, Replay replay,
                         ToolRunner tools, Contract contract, CfProperties props, Definitions definitions,
                         OntologyDiff diff) {
        this.definitions = definitions;
        this.diff = diff;
        this.scenes = scenes;
        this.exposure = exposure;
        this.research = research;
        this.incident = incident;
        this.replay = replay;
        this.tools = tools;
        this.contract = contract;
        this.props = props;
    }

    @GetMapping("/cases/{paymentId}/network")
    public Map<String, Object> network(@RequestAttribute(Caller.ATTRIBUTE) Caller caller,
                                       @PathVariable String paymentId,
                                       @RequestParam(required = false) String asOf) {
        id(paymentId);
        if (asOf != null) {
            asOf(asOf);
        }
        tools.authorize(caller, Scenes.NETWORK_TOOLS);
        Map<String, Object> body = scenes.network(caller, paymentId, asOf);
        @SuppressWarnings("unchecked")
        Map<String, Object> exclusions = (Map<String, Object>) body.remove("exclusions");
        return envelope((String) body.remove("run"), (String) body.get("asOf"), body, exclusions);
    }

    @GetMapping("/parties/{partyId}/control")
    public Map<String, Object> control(@RequestAttribute(Caller.ATTRIBUTE) Caller caller,
                                       @PathVariable String partyId,
                                       @RequestParam String asOf,
                                       @RequestParam(required = false) String definition) {
        id(partyId);
        asOf(asOf);
        Definitions.check(definition);
        tools.authorize(caller, Scenes.CONTROL_TOOLS);
        Map<String, Object> body = scenes.control(caller, partyId, asOf,
                definitions.resolve(caller, asOf, definition));
        @SuppressWarnings("unchecked")
        Map<String, Object> flags = (Map<String, Object>) body.get("flags");
        return envelope(props.run(), asOf, body, Map.of("circularPaths", flags.get("circular"),
                "truncatedPaths", flags.get("truncated")));
    }

    @GetMapping("/portfolios/{portfolioId}/exposure")
    public Map<String, Object> exposure(@RequestAttribute(Caller.ATTRIBUTE) Caller caller,
                                        @PathVariable String portfolioId,
                                        @RequestParam String asOf,
                                        @RequestParam(required = false, defaultValue = "") String snapshot,
                                        @RequestParam(required = false) String definition) {
        id(portfolioId);
        asOf(asOf);
        if (!snapshot.isEmpty()) {
            id(snapshot);
        }
        Definitions.check(definition);
        tools.authorize(caller, Exposure.TOOLS);
        Map<String, Object> body = exposure.exposure(caller, portfolioId, asOf, snapshot,
                definitions.resolve(caller, asOf, definition));
        @SuppressWarnings("unchecked")
        Map<String, Object> snap = (Map<String, Object>) body.get("snapshot");
        @SuppressWarnings("unchecked")
        Map<String, Object> unknown = (Map<String, Object>) body.get("unknown");
        Map<String, Object> out = envelope(props.run(), asOf, body, Map.of("unresolvedPositions",
                unknown.get("positions"), "conflictsForReview", body.get("review")));
        out.put("stale", Boolean.TRUE.equals(out.get("stale")) || Boolean.TRUE.equals(snap.get("stale")));
        return out;
    }

    /**
     * Architecture D: the recorded model comparison (jobs/d_lift/run.py). Split dates, review budget, measured metrics with
     * paired day-level intervals, model versions and P7's explanation, exactly as the run recorded them; the gateway
     * computes nothing here. modelRun names a run; empty means the latest in the caller's tenant.
     */
    @GetMapping("/models/compare")
    public Map<String, Object> compare(@RequestAttribute(Caller.ATTRIBUTE) Caller caller,
                                       @RequestParam(required = false, defaultValue = "") String modelRun) {
        if (!modelRun.isEmpty()) {
            id(modelRun);
        }
        tools.authorize(caller, MODEL_TOOLS);
        List<Map<String, Object>> rows = tools.run(caller, "model_run_latest",
                Map.of("tenant", caller.tenant(), "modelRunId", modelRun));
        if (rows.isEmpty()) {
            throw new ApiException(HttpStatus.NOT_FOUND, "no_model_run",
                    "no model comparison recorded; run make models");
        }
        Map<String, Object> row = rows.get(0);
        @SuppressWarnings("unchecked")
        Map<String, Object> body = JSON.readValue((String) row.get("report"), LinkedHashMap.class);
        body.put("evidenceIds", List.of("modelRun:" + row.get("modelRunId")));
        String dataRun = (String) row.get("dataRun");
        Map<String, Object> out = envelope(dataRun, (String) row.get("createdAt"), body, Map.of());
        out.put("stale", false);  // a recorded comparison: its own dates (splits, createdAt) say how old it is
        return out;
    }

    /**
     * Architecture E: answer a research question with evidence. Body: question, asOf, and retrieval (graph, the default:
     * passages plus authorized ownership paths plus the deterministic C calculation; or text: passages alone, the
     * baseline), and optionally definition (architecture G: a loaded business definition such as cf-control@2; unasked, the
     * approved one; the answer states which one it used). Tenant, persona and document scopes come from the token;
     * the body cannot widen them.
     */
    @PostMapping("/research/ask")
    public Map<String, Object> ask(@RequestAttribute(Caller.ATTRIBUTE) Caller caller,
                                   @RequestBody Map<String, Object> req) {
        if (!(req.get("question") instanceof String question) || question.isBlank()
                || question.length() > MAX_QUESTION || question.chars().anyMatch(ch -> ch < 0x20 && ch != ' ')) {
            throw new ApiException(HttpStatus.BAD_REQUEST, "bad_question",
                    "question must be 1 to " + MAX_QUESTION + " characters of plain text");
        }
        if (!(req.get("asOf") instanceof String asOf)) {
            throw new ApiException(HttpStatus.BAD_REQUEST, "bad_as_of", "asOf is required");
        }
        asOf(asOf);
        Object r = req.getOrDefault("retrieval", "graph");
        if (!"graph".equals(r) && !"text".equals(r)) {
            throw new ApiException(HttpStatus.BAD_REQUEST, "bad_retrieval", "retrieval must be graph or text");
        }
        for (String k : req.keySet()) {
            if (!List.of("question", "asOf", "retrieval", "definition").contains(k)) {
                throw new ApiException(HttpStatus.BAD_REQUEST, "unknown_field", "unknown field " + k);
            }
        }
        Object def = req.get("definition");
        if (def != null && !(def instanceof String)) {
            throw new ApiException(HttpStatus.BAD_REQUEST, "bad_definition", "definition must look like cf-control@1");
        }
        Definitions.check((String) def);
        tools.authorize(caller, Research.toolsFor((String) r));
        if ("graph".equals(r)) {  // refused here, before the retrieval service sees the question, if not loaded
            definitions.resolve(caller, asOf, (String) def);
        }
        Map<String, Object> body = research.ask(caller, question, asOf, (String) r, (String) def);
        @SuppressWarnings("unchecked")
        Map<String, Object> excl = (Map<String, Object>) body.remove("renderExclusions");
        return envelope(props.run(), asOf, body, excl);
    }

    /**
     * Architecture F: the business impact of a price correction, as of asOf. Valuation delta by portfolio and client account
     * (recorded by the deterministic job), affected lineage, reports and owners, and advisers confirmed by OpenFGA
     * Check. Persona data_platform.
     */
    @GetMapping("/incidents/{priceId}/impact")
    public Map<String, Object> impact(@RequestAttribute(Caller.ATTRIBUTE) Caller caller,
                                      @PathVariable String priceId,
                                      @RequestParam String asOf) {
        id(priceId);
        asOf(asOf);
        tools.authorize(caller, Incident.TOOLS);
        Map<String, Object> body = incident.impact(caller, priceId, asOf);
        @SuppressWarnings("unchecked")
        Map<String, Object> excl = (Map<String, Object>) body.remove("exclusions");
        return envelope(props.run(), asOf, body, excl);
    }

    /**
     * Architecture G: what changes between two business definitions of control, and which architectures' answers move as of asOf.
     * Concepts, constraints, canonical queries and Ossie metrics come from the definitions' Ossie documents (through
     * the T82 bridge); results are recomputed under both definitions for every architecture whose tools read the definition.
     * Persona portfolio_risk.
     */
    @GetMapping("/ontology/diff")
    public Map<String, Object> ontologyDiff(@RequestAttribute(Caller.ATTRIBUTE) Caller caller,
                                            @RequestParam String from,
                                            @RequestParam String to,
                                            @RequestParam String asOf) {
        Definitions.check(from);
        Definitions.check(to);
        asOf(asOf);
        tools.authorize(caller, OntologyDiff.TOOLS);
        Map<String, Object> body = diff.diff(caller, from, to, asOf);
        @SuppressWarnings("unchecked")
        Map<String, Object> excl = (Map<String, Object>) body.remove("exclusions");
        return envelope(props.run(), asOf, body, excl);
    }

    @PostMapping("/demo/replay")
    public Map<String, Object> replay(@RequestAttribute(Caller.ATTRIBUTE) Caller caller,
                                      @RequestBody Map<String, String> req) throws IOException {
        Map<String, Object> body = replay.replay(req.get("fixture"), req.get("run"));
        return envelope(req.get("run"), null, body, Map.of());
    }

    @GetMapping("/health")
    public Map<String, Object> health() {
        return Map.of("status", "ok", "ontologyVersion", contract.ontologyVersion(), "mode", props.mode());
    }

    Map<String, Object> envelope(String run, String asOf, Map<String, Object> body, Map<String, Object> exclusions) {
        List<Map<String, Object>> watermarks = tools.run(null, "source_watermarks", Map.of("run", run));
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("requestId", UUID.randomUUID().toString());
        out.put("snapshotId", run);
        out.put("ontologyId", contract.ontologyId());
        out.put("ontologyVersion", contract.ontologyVersion());
        out.put("asOf", asOf);
        out.put("sourceWatermarks", watermarks);
        out.put("stale", stale(watermarks));
        out.put("evidenceIds", body.getOrDefault("evidenceIds", List.of()));
        out.put("exclusions", exclusions);
        body.remove("evidenceIds");
        out.putAll(body);
        return out;
    }

    /** Stale when no feed has been applied for the run, or while any feed is paused (pausedAt set). */
    static boolean stale(List<Map<String, Object>> watermarks) {
        return watermarks.isEmpty() || watermarks.stream().anyMatch(w -> w.get("pausedAt") != null);
    }

    static void asOf(String v) {
        if (!AS_OF.matcher(v).matches()) {
            throw new ApiException(HttpStatus.BAD_REQUEST, "bad_as_of", "asOf must be UTC like 2026-06-01T12:00:00Z");
        }
    }

    static void id(String v) {
        if (!ID.matcher(v).matches()) {
            throw new ApiException(HttpStatus.BAD_REQUEST, "bad_id", "identifier must match " + ID.pattern());
        }
    }
}
