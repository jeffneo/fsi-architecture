package com.connectedfinance.gateway;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;
import org.junit.jupiter.api.Test;
import tools.jackson.databind.json.JsonMapper;

/** The second filter must hold even when the retrieval service misbehaves: feed it a deliberately leaking answer. */
class ResearchRenderTest {
    static final Instant JUNE1 = Instant.parse("2026-06-01T12:00:00Z");
    static final Map<String, Map<String, Object>> DOCS = Map.of(
            "F1", Map.of("docId", "F1", "scope", "research", "observedAt", "2026-01-01T00:00:00Z"),
            "F3", Map.of("docId", "F3", "scope", "fraud", "observedAt", "2026-05-30T00:00:00Z"),
            "F8", Map.of("docId", "F8", "scope", "research", "observedAt", "2026-06-15T00:00:00Z"));
    static final Map<String, List<String>> REDACTIONS = Map.of(
            "Account", List.of("\\b(?:[A-Z0-9]+-)?A\\d+\\b"),
            "Case", List.of("\\b(?:[A-Z0-9]+-)?K\\d+\\b", "\\b\\d+\\s+(?:fraud\\s+|confirmed\\s+)*cases?\\b"));
    static final Set<String> RESEARCH_LABELS = Set.of("Party", "Document", "Chunk");

    static Map<String, Object> span(String doc) {
        return Map.of("type", "span", "docId", doc, "chunkId", doc + "#p1.1", "quote", "q", "contentHash", "A1");
    }

    static Map<String, Object> body(String doc, String text) {
        return Map.of("answer", text, "abstained", false,
                "claims", List.of(Map.of("id", "c1", "text", text, "support", List.of(span(doc)))),
                "citations", List.of(Map.of("docId", doc, "page", 1)),
                "retrieved", List.of(Map.of("docId", doc, "chunkId", doc + "#p1.1")),
                "toolsCalled", List.of("chunk_search"));
    }

    static List<Pattern> patterns() {
        return Research.redactionPatterns(REDACTIONS, RESEARCH_LABELS);
    }

    @Test
    void cleanAnswerPassesUnchanged() {
        Map<String, Object> out = Research.render(body("F1", "Atlas Holdings controls 80% of Bridge Group."), DOCS,
                Set.of("research"), JUNE1, patterns());
        assertEquals(false, out.get("abstained"));
        assertEquals(Map.of("renderFilteredDocuments", 0, "renderFilteredRetrieved", 0, "withheldClaims", 0,
                "redactions", 0), out.get("renderExclusions"));
    }

    @Test
    void answerResting_onAFraudScopeDocumentIsWithdrawnWhole() {
        Map<String, Object> out = Research.render(body("F3", "Case K1 was confirmed on 30 May."), DOCS,
                Set.of("research"), JUNE1, patterns());
        assertEquals(true, out.get("abstained"));
        assertEquals("render_filtered", out.get("abstentionReason"));
        assertEquals(List.of(), out.get("claims"));
        assertEquals(List.of(), out.get("citations"));
        assertEquals(List.of(), out.get("retrieved"));
        String json = JsonMapper.builder().build().writeValueAsString(out);
        assertFalse(json.contains("K1") || json.contains("30 May") || json.contains("F3"), json);
    }

    @Test
    void documentPublishedAfterAsOfIsNotShown() {
        Map<String, Object> out = Research.render(body("F8", "Atlas Holdings agreed to sell."), DOCS,
                Set.of("research"), JUNE1, patterns());
        assertEquals("render_filtered", out.get("abstentionReason"));
    }

    @Test
    void deniedIdentifiersAreRedactedEverywhereButHashesAndToolNames() {
        Map<String, Object> out = Research.render(body("F1", "Account A2 had 3 confirmed cases including K1."), DOCS,
                Set.of("research"), JUNE1, patterns());
        String answer = (String) out.get("answer");
        assertEquals("Account [redacted] had [redacted] including [redacted].", answer);
        @SuppressWarnings("unchecked")
        Map<String, Object> excl = (Map<String, Object>) out.get("renderExclusions");
        assertTrue((int) excl.get("redactions") >= 6);  // answer and claim text
        @SuppressWarnings("unchecked")
        List<Map<String, Object>> claims = (List<Map<String, Object>>) out.get("claims");
        @SuppressWarnings("unchecked")
        Map<String, Object> s = ((List<Map<String, Object>>) claims.get(0).get("support")).get(0);
        assertEquals("A1", s.get("contentHash"));  // hashes are not identifiers
    }

    @Test
    void personaThatMayReadALabelSeesItsIdentifiers() {
        List<Pattern> fraud = Research.redactionPatterns(REDACTIONS, Set.of("Account", "Case", "Document", "Chunk"));
        Map<String, Object> out = Research.render(body("F3", "Case K1 was confirmed on 30 May."), DOCS,
                Set.of("fraud"), JUNE1, fraud);
        assertEquals("Case K1 was confirmed on 30 May.", out.get("answer"));
    }
}
