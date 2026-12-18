package com.connectedfinance.gateway;

import jakarta.annotation.PreDestroy;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;
import org.neo4j.driver.AuthTokens;
import org.neo4j.driver.Driver;
import org.neo4j.driver.GraphDatabase;
import org.neo4j.driver.Session;
import org.neo4j.driver.SessionConfig;
import org.neo4j.driver.TransactionConfig;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;

/**
 * Runs canonical tools only. Each call is checked against the tool's declared parameters and against the caller's
 * persona: every label the tool touches must be allowed (contracts/access/matrix.yaml), so intermediary nodes, counts
 * and derived answers are covered, not only endpoints. Every transaction carries a deadline.
 */
@Component
public class ToolRunner {
    /** Platform metadata tools the gateway calls for response fields, not on behalf of a persona. */
    static final Set<String> METADATA_TOOLS = Set.of("source_watermarks");

    private final Contract contract;
    private final CfProperties props;
    private final Driver driver;

    public ToolRunner(Contract contract, CfProperties props) {
        this.contract = contract;
        this.props = props;
        this.driver = GraphDatabase.driver(props.neo4j().uri(),
                AuthTokens.basic(props.neo4j().user(), props.neo4j().password()));
    }

    @PreDestroy
    void close() {
        driver.close();
    }

    Driver driver() {
        return driver;
    }

    Session session() {
        return driver.session(SessionConfig.forDatabase(props.neo4j().database()));
    }

    TransactionConfig deadline() {
        return TransactionConfig.builder().withTimeout(Duration.ofMillis(props.queryTimeoutMs())).build();
    }

    /** Labels a set of tools touches, for the authorization check and for documentation in responses. */
    @SuppressWarnings("unchecked")
    public Set<String> labels(List<String> toolIds) {
        Set<String> out = new TreeSet<>();
        for (String id : toolIds) {
            out.addAll((List<String>) contract.tool(id).get("labels"));
        }
        return out;
    }

    /** Refuses the whole request up front when any tool it needs touches a label the persona may not read. */
    public void authorize(Caller caller, List<String> toolIds) {
        Set<String> allowed = contract.allowedLabels(caller.persona());
        Set<String> needed = labels(toolIds);
        needed.removeAll(allowed);
        if (!needed.isEmpty()) {
            throw new ApiException(HttpStatus.FORBIDDEN, "label_denied",
                    "persona " + caller.persona() + " may not read " + needed);
        }
    }

    public List<Map<String, Object>> run(Caller caller, String toolId, Map<String, Object> params) {
        if (caller != null && !METADATA_TOOLS.contains(toolId)) {
            authorize(caller, List.of(toolId));
        }
        Map<String, Object> tool = contract.tool(toolId);
        checkParams(toolId, tool, params);
        String query = (String) tool.get("query");
        try (Session s = session()) {
            if ("CANONICAL_WRITE_QUERY".equals(tool.get("type"))) {
                return s.executeWrite(tx -> tx.run(query, params).list(r -> r.asMap()), deadline());
            }
            return s.executeRead(tx -> tx.run(query, params).list(r -> r.asMap()), deadline());
        }
    }

    @SuppressWarnings("unchecked")
    static void checkParams(String toolId, Map<String, Object> tool, Map<String, Object> params) {
        Map<String, String> declared = (Map<String, String>) tool.get("parameters");
        if (!declared.keySet().equals(params.keySet())) {
            throw new IllegalArgumentException("tool " + toolId + ": parameters " + new TreeSet<>(params.keySet())
                    + " != declared " + new TreeSet<>(declared.keySet()));
        }
        for (var e : declared.entrySet()) {
            if (!typeOk(params.get(e.getKey()), e.getValue())) {
                throw new IllegalArgumentException("tool " + toolId + ": parameter " + e.getKey() + " must be "
                        + e.getValue());
            }
        }
    }

    static boolean typeOk(Object v, String type) {
        if (type.startsWith("LIST<")) {
            String inner = type.substring(5, type.length() - 1);
            return v instanceof List<?> l && l.stream().allMatch(x -> typeOk(x, inner));
        }
        return switch (type) {
            case "STRING" -> v instanceof String;
            case "INTEGER" -> v instanceof Integer || v instanceof Long;
            case "FLOAT" -> v instanceof Number;
            case "BOOLEAN" -> v instanceof Boolean;
            default -> false;
        };
    }
}
