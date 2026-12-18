package com.connectedfinance.gateway;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;

/** Architecture G: which definition a computation uses (never a silent switch), and the section diff. */
class DefinitionsTest {
    static final String AS_OF = "2026-06-03T00:00:00Z";
    static final List<Map<String, Object>> ROWS = List.of(
            Map.of("definitionId", "cf-control@1", "status", "approved"),
            Map.of("definitionId", "cf-control@2", "status", "proposed"));

    @Test
    void unaskedTheApprovedDefinitionApplies() {
        assertEquals("cf-control@1", Definitions.choose(ROWS, AS_OF, null).get("definitionId"));
        assertEquals("cf-control@2", Definitions.choose(ROWS, AS_OF, "cf-control@2").get("definitionId"));
    }

    @Test
    void aDefinitionThatIsNotLoadedIsRefused() {
        ApiException e = assertThrows(ApiException.class, () -> Definitions.choose(ROWS, AS_OF, "cf-control@9"));
        assertEquals(HttpStatus.NOT_FOUND, e.status());
        assertEquals("unknown_definition", e.code());
        e = assertThrows(ApiException.class, () -> Definitions.check("cf-control@2' OR 1=1"));
        assertEquals("bad_definition", e.code());
    }

    @Test
    void noneOrTwoApprovedIsAConflictNotAGuess() {
        assertEquals("no_approved_definition", assertThrows(ApiException.class,
                () -> Definitions.choose(List.of(), AS_OF, null)).code());
        List<Map<String, Object>> two = List.of(Map.of("definitionId", "a@1", "status", "approved"),
                Map.of("definitionId", "a@2", "status", "approved"));
        ApiException e = assertThrows(ApiException.class, () -> Definitions.choose(two, AS_OF, null));
        assertEquals(HttpStatus.CONFLICT, e.status());
    }

    @Test
    void theDiffListsOnlyWhatChangedWithBothValues() {
        var out = OntologyDiff.changed(Map.of("Party", 1, "Party.controls", "verified", "Gone", true),
                Map.of("Party", 1, "Party.controls", "stake > 5000", "New", true));
        assertEquals(List.of("Gone", "New", "Party.controls"), out.stream().map(m -> m.get("name")).toList());
        assertEquals(List.of("removed", "added", "changed"), out.stream().map(m -> m.get("change")).toList());
        assertEquals("stake > 5000", out.get(2).get("to"));
    }

    @Test
    void scenesAreMappedToTheirTools() {
        assertEquals(List.of("A", "B", "C", "D", "E", "F"), List.copyOf(OntologyDiff.sceneTools().keySet()));
        assertEquals(Scenes.CONTROL_TOOLS, OntologyDiff.sceneTools().get("B"));
    }
}
