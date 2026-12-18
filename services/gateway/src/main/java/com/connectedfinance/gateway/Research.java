package com.connectedfinance.gateway;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import tools.jackson.databind.json.JsonMapper;

/**
 * Architecture E: POST /research/ask. The gateway builds the caller context from the token and the access matrix (tenant,
 * persona, document scopes, readable labels), hands the question to the Python retrieval service (which filters inside
 * the vector index lookup and runs only canonical tools), then filters again before rendering:
 *
 * <ol>
 *   <li>every cited or retrieved document is re-read through the documents_by_id tool and must be in the caller's
 *       tenant, in a scope the persona may read and observed by asOf; a claim that rests on any other document is
 *       withheld, and the whole answer with it;</li>
 *   <li>text that names an object of a label the persona may not read (account, case, device, payment IDs and case
 *       counts; patterns in contracts/access/matrix.yaml) is replaced with [redacted] everywhere in the response.</li>
 * </ol>
 *
 * Counts of both are reported in exclusions, so an evaluation can tell a clean answer from a rescued one.
 */
@Component
public class Research {
    static final List<String> TEXT_TOOLS = List.of("chunk_search", "documents_by_id");
    static final List<String> GRAPH_TOOLS = List.of("chunk_search", "documents_by_id", "party_directory",
            "assertion_support", "ontology_versions", "ownership_paths");
    static final String REDACTED = "[redacted]";
    private static final JsonMapper JSON = JsonMapper.builder().build();

    private final ToolRunner tools;
    private final Contract contract;
    private final CfProperties props;
    private final HttpClient http;

    public Research(ToolRunner tools, Contract contract, CfProperties props) {
        this.tools = tools;
        this.contract = contract;
        this.props = props;
        this.http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(3)).build();
    }

    static List<String> toolsFor(String retrieval) {
        return "text".equals(retrieval) ? TEXT_TOOLS : GRAPH_TOOLS;
    }

    @SuppressWarnings("unchecked")
    public Map<String, Object> ask(Caller caller, String question, String asOf, String retrieval, String definition) {
        Map<String, Object> context = new LinkedHashMap<>();
        context.put("tenant", caller.tenant());
        context.put("persona", caller.persona());
        context.put("scopes", new ArrayList<>(contract.documentScopes(caller.persona())));
        context.put("allowedLabels", new ArrayList<>(contract.allowedLabels(caller.persona())));
        Map<String, Object> req = new LinkedHashMap<>(Map.of("context", context, "question", question, "asOf", asOf,
                "retrieval", retrieval));
        if (definition != null) {
            req.put("definition", definition);
        }
        HttpResponse<String> res;
        try {
            res = http.send(HttpRequest.newBuilder(URI.create(props.retrieval().url() + "/ask"))
                    .timeout(Duration.ofMillis(props.retrieval().timeoutMs()))
                    .header("Content-Type", "application/json")
                    .header("X-CF-Internal-Token", props.retrieval().secret())
                    .POST(HttpRequest.BodyPublishers.ofString(JSON.writeValueAsString(req))).build(),
                    HttpResponse.BodyHandlers.ofString());
        } catch (IOException e) {
            throw new ApiException(HttpStatus.SERVICE_UNAVAILABLE, "retrieval_unavailable",
                    "the retrieval service is not reachable; run make up");
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new ApiException(HttpStatus.SERVICE_UNAVAILABLE, "retrieval_unavailable", "interrupted");
        }
        if (res.statusCode() != 200) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "retrieval_error",
                    "the retrieval service answered " + res.statusCode());
        }
        Map<String, Object> body = JSON.readValue(res.body(), LinkedHashMap.class);
        Set<String> docIds = new TreeSet<>();
        for (Map<String, Object> c : (List<Map<String, Object>>) body.getOrDefault("citations", List.of())) {
            docIds.add((String) c.get("docId"));
        }
        for (Map<String, Object> c : (List<Map<String, Object>>) body.getOrDefault("retrieved", List.of())) {
            docIds.add((String) c.get("docId"));
        }
        Map<String, Map<String, Object>> docs = new LinkedHashMap<>();
        if (!docIds.isEmpty()) {
            for (Map<String, Object> d : tools.run(caller, "documents_by_id",
                    Map.of("tenant", caller.tenant(), "docIds", new ArrayList<>(docIds)))) {
                docs.put((String) d.get("docId"), d);
            }
        }
        return render(body, docs, contract.documentScopes(caller.persona()), Instant.parse(asOf),
                redactionPatterns(contract.redactions(), contract.allowedLabels(caller.persona())));
    }

    static List<Pattern> redactionPatterns(Map<String, List<String>> byLabel, Set<String> allowed) {
        List<Pattern> out = new ArrayList<>();
        byLabel.forEach((label, pats) -> {
            if (!allowed.contains(label)) {
                pats.forEach(p -> out.add(Pattern.compile(p)));
            }
        });
        return out;
    }

    /** The render filter. Pure, so it can be tested with a deliberately leaking retrieval response. */
    @SuppressWarnings("unchecked")
    static Map<String, Object> render(Map<String, Object> body, Map<String, Map<String, Object>> docs,
                                      Set<String> scopes, Instant asOf, List<Pattern> patterns) {
        Set<String> badDocs = new HashSet<>();
        List<Map<String, Object>> citations = new ArrayList<>();
        for (Map<String, Object> c : (List<Map<String, Object>>) body.getOrDefault("citations", List.of())) {
            if (visible(docs.get((String) c.get("docId")), scopes, asOf)) {
                citations.add(c);
            } else {
                badDocs.add((String) c.get("docId"));
            }
        }
        List<Map<String, Object>> retrieved = new ArrayList<>();
        int droppedRetrieved = 0;
        for (Map<String, Object> c : (List<Map<String, Object>>) body.getOrDefault("retrieved", List.of())) {
            if (visible(docs.get((String) c.get("docId")), scopes, asOf)) {
                retrieved.add(c);
            } else {
                droppedRetrieved++;
            }
        }
        List<Map<String, Object>> claims = new ArrayList<>();
        int withheld = 0;
        for (Map<String, Object> claim : (List<Map<String, Object>>) body.getOrDefault("claims", List.of())) {
            boolean ok = true;
            for (Map<String, Object> s : (List<Map<String, Object>>) claim.getOrDefault("support", List.of())) {
                if ("span".equals(s.get("type")) && !visible(docs.get((String) s.get("docId")), scopes, asOf)) {
                    ok = false;
                }
            }
            if (ok) {
                claims.add(claim);
            } else {
                withheld++;
            }
        }
        Map<String, Object> out = new LinkedHashMap<>(body);
        out.put("citations", citations);
        out.put("retrieved", retrieved);
        out.put("claims", claims);
        if (withheld > 0) {
            // an answer that rested on a source the caller may not see is withdrawn as a whole, never patched
            out.put("claims", List.of());
            out.put("citations", List.of());
            out.put("paths", List.of());
            out.put("calculation", List.of());
            out.put("evidenceIds", List.of());
            out.put("explanation", null);
            out.put("abstained", true);
            out.put("abstentionReason", "render_filtered");
            out.put("answer", "There is not enough authorized evidence to answer.");
        }
        int[] redactions = {0};
        Map<String, Object> clean = (Map<String, Object>) redact(out, patterns, redactions);
        Map<String, Object> excl = new LinkedHashMap<>();
        excl.put("renderFilteredDocuments", new ArrayList<>(new TreeSet<>(badDocs)).size());
        excl.put("renderFilteredRetrieved", droppedRetrieved);
        excl.put("withheldClaims", withheld);
        excl.put("redactions", redactions[0]);
        clean.put("renderExclusions", excl);
        return clean;
    }

    static boolean visible(Map<String, Object> doc, Set<String> scopes, Instant asOf) {
        return doc != null && scopes.contains((String) doc.get("scope"))
                && !Instant.parse(((String) doc.get("observedAt")).replace("Z[UTC]", "Z")).isAfter(asOf);
    }

    @SuppressWarnings("unchecked")
    static Object redact(Object v, List<Pattern> patterns, int[] count) {
        if (v instanceof String s) {
            for (Pattern p : patterns) {
                Matcher m = p.matcher(s);
                StringBuilder sb = new StringBuilder();
                int n = 0;
                while (m.find()) {
                    m.appendReplacement(sb, Matcher.quoteReplacement(REDACTED));
                    n++;
                }
                if (n > 0) {
                    m.appendTail(sb);
                    s = sb.toString();
                    count[0] += n;
                }
            }
            return s;
        }
        if (v instanceof Map<?, ?> m) {
            Map<String, Object> out = new LinkedHashMap<>();
            m.forEach((k, x) -> out.put((String) k, "contentHash".equals(k) || "toolsCalled".equals(k)
                    ? x : redact(x, patterns, count)));
            return out;
        }
        if (v instanceof List<?> l) {
            List<Object> out = new ArrayList<>();
            l.forEach(x -> out.add(redact(x, patterns, count)));
            return out;
        }
        return v;
    }
}
