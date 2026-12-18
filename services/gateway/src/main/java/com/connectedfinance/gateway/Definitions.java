package com.connectedfinance.gateway;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.regex.Pattern;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import tools.jackson.databind.json.JsonMapper;

/**
 * Architecture G: which business definition of control a computation uses. Mirrors services/definitions.py.
 *
 * <p>A caller may name a loaded definition (cf-control@2). Unasked, the one approved definition known at asOf applies.
 * Never a silent switch: a named definition that is not loaded is refused (404), no approved definition (or more than
 * one) is a conflict (409), and every dependent response states the definition it used. The definitions loaded in
 * the graph must be the ones the Ossie documents describe (graph/generated/definitions.json, written by the T82
 * bridge): a content hash that differs is refused as definition_out_of_step rather than answered.
 */
@Component
public class Definitions {
    static final Pattern ID = Pattern.compile("^[A-Za-z0-9_-]{1,48}@[0-9]{1,6}$");
    static final List<String> TOOLS = List.of("ontology_versions");
    static final List<String> STATED = List.of("definitionId", "ontologyId", "version", "status", "summary",
            "controlRule", "thresholdBps", "contentHash");

    private final ToolRunner tools;
    private final Map<String, Object> doc;

    @SuppressWarnings("unchecked")
    public Definitions(ToolRunner tools, CfProperties props) throws IOException {
        this.tools = tools;
        Path file = Path.of(props.contractDir()).resolve("definitions.json");
        this.doc = JsonMapper.builder().build().readValue(Files.readString(file), LinkedHashMap.class);
    }

    public String ontologyId() {
        return (String) doc.get("ontologyId");
    }

    @SuppressWarnings("unchecked")
    public Map<String, Object> probes() {
        return (Map<String, Object>) doc.get("probes");
    }

    @SuppressWarnings("unchecked")
    public Map<String, Object> pin() {
        return (Map<String, Object>) doc.get("pin");
    }

    /** The bridge's description of a definition (concepts, constraints, canonical queries, metrics, exclusions). */
    @SuppressWarnings("unchecked")
    public Map<String, Object> generated(String definitionId) {
        for (Object v : ((Map<String, Object>) doc.get("versions")).values()) {
            Map<String, Object> m = (Map<String, Object>) v;
            if (definitionId.equals(m.get("definitionId"))) {
                return m;
            }
        }
        return null;
    }

    static void check(String requested) {
        if (requested != null && !ID.matcher(requested).matches()) {
            throw new ApiException(HttpStatus.BAD_REQUEST, "bad_definition", "definition must look like cf-control@1");
        }
    }

    public List<Map<String, Object>> available(Caller caller, String asOf) {
        return tools.run(caller, "ontology_versions", Map.of("tenant", caller.tenant(), "ontologyId", ontologyId(),
                "asOf", asOf));
    }

    /** The definition to compute with: the one named, else the single approved one as of asOf. */
    public Map<String, Object> resolve(Caller caller, String asOf, String requested) {
        check(requested);
        List<Map<String, Object>> rows = available(caller, asOf);
        Map<String, Object> d = choose(rows, asOf, requested);
        Map<String, Object> g = generated((String) d.get("definitionId"));
        if (g == null || !g.get("contentHash").equals(d.get("contentHash"))) {
            throw new ApiException(HttpStatus.CONFLICT, "definition_out_of_step", "definition "
                    + d.get("definitionId") + " loaded in the graph differs from its Ossie documents; run make seed");
        }
        return d;
    }

    static Map<String, Object> choose(List<Map<String, Object>> rows, String asOf, String requested) {
        if (requested != null) {
            for (var r : rows) {
                if (requested.equals(r.get("definitionId"))) {
                    return r;
                }
            }
            List<Object> loaded = rows.stream().map(r -> r.get("definitionId")).toList();
            throw new ApiException(HttpStatus.NOT_FOUND, "unknown_definition",
                    "definition " + requested + " is not loaded as of " + asOf + "; loaded: " + loaded);
        }
        List<Map<String, Object>> approved = new ArrayList<>();
        for (var r : rows) {
            if ("approved".equals(r.get("status"))) {
                approved.add(r);
            }
        }
        if (approved.size() != 1) {
            throw new ApiException(HttpStatus.CONFLICT, "no_approved_definition",
                    approved.size() + " approved definitions as of " + asOf + "; name one");
        }
        return approved.get(0);
    }

    /** The definition as every dependent response states it. */
    static Map<String, Object> stated(Map<String, Object> d) {
        Map<String, Object> out = new LinkedHashMap<>();
        for (String k : STATED) {
            out.put(k, d.get(k));
        }
        return out;
    }
}
