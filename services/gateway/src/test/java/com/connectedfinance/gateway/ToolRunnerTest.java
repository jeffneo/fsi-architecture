package com.connectedfinance.gateway;

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

class ToolRunnerTest {
    static final Map<String, Object> TOOL = Map.of("parameters",
            Map.of("tenant", "STRING", "limit", "INTEGER", "caseIds", "LIST<STRING>"));

    @Test
    void acceptsDeclaredParameters() {
        assertDoesNotThrow(() -> ToolRunner.checkParams("t", TOOL,
                Map.of("tenant", "N", "limit", 10, "caseIds", List.of("K1"))));
    }

    @Test
    void rejectsUndeclaredMissingOrMistypedParameters() {
        assertThrows(IllegalArgumentException.class, () -> ToolRunner.checkParams("t", TOOL,
                Map.of("tenant", "N", "limit", 10)));
        assertThrows(IllegalArgumentException.class, () -> ToolRunner.checkParams("t", TOOL,
                Map.of("tenant", "N", "limit", 10, "caseIds", List.of("K1"), "cypher", "MATCH (n) DETACH DELETE n")));
        assertThrows(IllegalArgumentException.class, () -> ToolRunner.checkParams("t", TOOL,
                Map.of("tenant", "N", "limit", "10", "caseIds", List.of("K1"))));
        assertThrows(IllegalArgumentException.class, () -> ToolRunner.checkParams("t", TOOL,
                Map.of("tenant", "N", "limit", 10, "caseIds", List.of(1))));
    }

    @Test
    void containedSublists() {
        assertTrue(Scenes.contained(List.of("BR", "CO"), List.of("AT", "BR", "CO")));
        assertFalse(Scenes.contained(List.of("AT", "CO"), List.of("AT", "BR", "CO")));
        assertFalse(Scenes.contained(List.of("AT", "BR", "CO"), List.of("AT", "BR", "CO")));
    }
}
