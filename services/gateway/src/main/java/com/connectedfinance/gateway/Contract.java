package com.connectedfinance.gateway;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;
import org.springframework.stereotype.Component;
import tools.jackson.databind.json.JsonMapper;

/**
 * The generated contract (graph/generated): canonical tools with their declared parameters and the labels they touch,
 * the access matrix personas, and the sink statements. Produced from the ontology by `make contracts`.
 */
@Component
public class Contract {
    private final Map<String, Object> tools;
    private final Map<String, Object> sink;

    @SuppressWarnings("unchecked")
    public Contract(CfProperties props) throws IOException {
        JsonMapper json = JsonMapper.builder().build();
        Path dir = Path.of(props.contractDir());
        this.tools = json.readValue(Files.readString(dir.resolve("tools.json")), Map.class);
        this.sink = json.readValue(Files.readString(dir.resolve("sink.json")), Map.class);
    }

    public String ontologyId() {
        return (String) tools.get("ontologyId");
    }

    public String ontologyVersion() {
        return (String) tools.get("ontologyVersion");
    }

    @SuppressWarnings("unchecked")
    public Set<String> toolIds() {
        return new TreeSet<>(((Map<String, Object>) tools.get("tools")).keySet());
    }

    @SuppressWarnings("unchecked")
    public Map<String, Object> tool(String id) {
        Map<String, Object> t = (Map<String, Object>) ((Map<String, Object>) tools.get("tools")).get(id);
        if (t == null) {
            throw new IllegalArgumentException("unknown tool " + id);
        }
        return t;
    }

    @SuppressWarnings("unchecked")
    public Set<String> allowedLabels(String persona) {
        Map<String, Object> p = (Map<String, Object>) ((Map<String, Object>) tools.get("personas")).get(persona);
        return p == null ? Set.of() : new TreeSet<>((List<String>) p.get("allow"));
    }

    @SuppressWarnings("unchecked")
    public Set<String> documentScopes(String persona) {
        Map<String, Object> p = (Map<String, Object>) ((Map<String, Object>) tools.get("personas")).get(persona);
        return p == null ? Set.of() : new TreeSet<>((List<String>) p.getOrDefault("documentScopes", List.of()));
    }

    /** Redaction patterns per label (contracts/access/matrix.yaml): applied for every label the persona may not read. */
    @SuppressWarnings("unchecked")
    public Map<String, List<String>> redactions() {
        return (Map<String, List<String>>) tools.getOrDefault("redactions", Map.of());
    }

    @SuppressWarnings("unchecked")
    public String personaPurpose(String persona) {
        Map<String, Object> p = (Map<String, Object>) ((Map<String, Object>) tools.get("personas")).get(persona);
        return p == null ? null : (String) p.get("purpose");
    }

    @SuppressWarnings("unchecked")
    public String sinkStatement(String table) {
        Map<String, Object> t = (Map<String, Object>) ((Map<String, Object>) sink.get("tables")).get(table);
        return t == null ? null : (String) t.get("statement");
    }
}
