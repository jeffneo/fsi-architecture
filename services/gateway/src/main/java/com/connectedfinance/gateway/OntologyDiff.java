package com.connectedfinance.gateway;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.TreeSet;
import org.springframework.stereotype.Component;

/**
 * Architecture G: GET /ontology/diff. Two business definitions of control, compared as of one date.
 *
 * <ul>
 *   <li>changes: the concepts, constraints, canonical queries and Ossie metrics that differ, each with both values,
 *       from the definitions' Ossie documents as the T82 bridge describes them (graph/generated/definitions.json);</li>
 *   <li>dependents: the canonical tools that read the definition (they take a definitionId parameter) and, per architecture,
 *       whether any tool the architecture runs is one of them;</li>
 *   <li>results: every architecture that reads the definition answers its probe question (definitions.json probes) under
 *       both definitions, recomputed now from the graph, with both values and whether it moved. An architecture that reads no
 *       definition is reported as such, not recomputed: no input it has can change;</li>
 *   <li>exclusions: every lossy conversion the bridge reported for either definition.</li>
 * </ul>
 */
@Component
public class OntologyDiff {
    static final List<String> SECTIONS = List.of("concepts", "constraints", "canonicalQueries", "metrics");
    static final List<String> TOOLS = union(Scenes.CONTROL_TOOLS, Exposure.TOOLS, Research.GRAPH_TOOLS);

    private final Definitions definitions;
    private final Contract contract;
    private final Scenes scenes;
    private final Exposure exposure;
    private final Research research;

    public OntologyDiff(Definitions definitions, Contract contract, Scenes scenes, Exposure exposure,
                        Research research) {
        this.definitions = definitions;
        this.contract = contract;
        this.scenes = scenes;
        this.exposure = exposure;
        this.research = research;
    }

    static List<String> union(List<String>... lists) {
        Set<String> out = new LinkedHashSet<>();
        for (var l : lists) {
            out.addAll(l);
        }
        return List.copyOf(out);
    }

    static Map<String, List<String>> sceneTools() {
        Map<String, List<String>> m = new LinkedHashMap<>();
        m.put("A", Scenes.NETWORK_TOOLS);
        m.put("B", Scenes.CONTROL_TOOLS);
        m.put("C", Exposure.TOOLS);
        m.put("D", ApiController.MODEL_TOOLS);
        m.put("E", Research.GRAPH_TOOLS);
        m.put("F", Incident.TOOLS);
        return m;
    }

    /** Canonical tools whose query reads the business definition: they declare a definitionId parameter. */
    @SuppressWarnings("unchecked")
    List<String> readingTools() {
        List<String> out = new ArrayList<>();
        for (String id : contract.toolIds()) {
            if (((Map<String, Object>) contract.tool(id).get("parameters")).containsKey("definitionId")) {
                out.add(id);
            }
        }
        return out;
    }

    /** Entries that differ between two sections, by name, with both values (null when absent). */
    @SuppressWarnings("unchecked")
    static List<Map<String, Object>> changed(Object a, Object b) {
        Map<String, Object> x = a == null ? Map.of() : (Map<String, Object>) a;
        Map<String, Object> y = b == null ? Map.of() : (Map<String, Object>) b;
        Set<String> names = new TreeSet<>(x.keySet());
        names.addAll(y.keySet());
        List<Map<String, Object>> out = new ArrayList<>();
        for (String n : names) {
            if (!Objects.equals(x.get(n), y.get(n))) {
                out.add(Scenes.ordered("name", n, "change",
                        !x.containsKey(n) ? "added" : !y.containsKey(n) ? "removed" : "changed",
                        "from", x.get(n), "to", y.get(n)));
            }
        }
        return out;
    }

    @SuppressWarnings("unchecked")
    public Map<String, Object> diff(Caller caller, String from, String to, String asOf) {
        Map<String, Object> dFrom = definitions.resolve(caller, asOf, from);
        Map<String, Object> dTo = definitions.resolve(caller, asOf, to);
        Map<String, Object> gFrom = definitions.generated(from);
        Map<String, Object> gTo = definitions.generated(to);

        Map<String, Object> changes = new LinkedHashMap<>();
        for (String s : SECTIONS) {
            changes.put(s, changed(gFrom.get(s), gTo.get(s)));
        }
        List<String> reading = readingTools();
        List<Map<String, Object>> results = new ArrayList<>();
        List<String> moved = new ArrayList<>();
        List<String> unmoved = new ArrayList<>();
        Map<String, Object> probes = definitions.probes();
        for (var e : sceneTools().entrySet()) {
            String scene = e.getKey();
            List<String> uses = e.getValue().stream().filter(reading::contains).toList();
            Map<String, Object> r = Scenes.ordered("scene", scene, "readsDefinition", !uses.isEmpty(),
                    "toolsReadingDefinition", uses);
            if (uses.isEmpty()) {
                r.put("moved", false);
                r.put("note", "no tool this architecture runs takes a definition, so no definition change can move it");
                unmoved.add(scene);
            } else {
                Map<String, Object> probe = (Map<String, Object>) probes.get(scene);
                Map<String, Object> a = probe(caller, scene, probe, asOf, dFrom);
                Map<String, Object> b = probe(caller, scene, probe, asOf, dTo);
                // moved compares the computed values only: E's answer text always names its definition
                boolean m = !Objects.equals(a.get("result"), b.get("result"));
                r.put("probe", probe);
                r.put("from", a);
                r.put("to", b);
                r.put("moved", m);
                (m ? moved : unmoved).add(scene);
            }
            results.add(r);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("from", withDocs(dFrom, gFrom));
        out.put("to", withDocs(dTo, gTo));
        out.put("ossie", definitions.pin());
        out.put("changes", changes);
        out.put("dependents", Scenes.ordered("canonicalTools", reading, "scenes", sceneTools()));
        out.put("results", results);
        out.put("moved", moved);
        out.put("unmoved", unmoved);
        out.put("evidenceIds", List.of("definition:" + from + ":" + dFrom.get("contentHash"),
                "definition:" + to + ":" + dTo.get("contentHash")));
        out.put("exclusions", Scenes.ordered("lossyConversions",
                Scenes.ordered(from, gFrom.get("exclusions"), to, gTo.get("exclusions"))));
        return out;
    }

    static Map<String, Object> withDocs(Map<String, Object> d, Map<String, Object> g) {
        Map<String, Object> out = Definitions.stated(d);
        out.put("approvedBy", d.get("approvedBy"));
        out.put("proposedBy", d.get("proposedBy"));
        out.put("controlExpression", d.get("controlExpression"));
        out.put("documents", g.get("documents"));
        return out;
    }

    /**
     * One architecture's probe answer under one definition: result holds the values the architecture's answer depends on (compared
     * for moved); stated holds what the answer says about itself (definition, answer text), shown but not compared.
     */
    @SuppressWarnings("unchecked")
    Map<String, Object> probe(Caller caller, String scene, Map<String, Object> probe, String asOf, Map<String, Object> d) {
        try {
            switch (scene) {
                case "B" -> {
                    Map<String, Object> b = scenes.control(caller, (String) probe.get("partyId"), asOf, d);
                    return Scenes.ordered("result", Scenes.ordered("controlPaths", b.get("controlPaths")),
                            "stated", Scenes.ordered("definitionId", definitionId(b)));
                }
                case "C" -> {
                    Map<String, Object> c = exposure.exposure(caller, (String) probe.get("portfolioId"), asOf, "", d);
                    List<Map<String, Object>> groups = new ArrayList<>();
                    for (var g : (List<Map<String, Object>>) c.get("groups")) {
                        groups.add(Scenes.ordered("groupId", g.get("groupId"), "valueMinor", g.get("valueMinor"),
                                "bps", g.get("bps"), "breached", g.get("breached")));
                    }
                    List<Map<String, Object>> disputed = new ArrayList<>();
                    for (var g : (List<Map<String, Object>>) c.get("disputed")) {
                        disputed.add(Scenes.ordered("groupId", g.get("groupId"), "bps", g.get("bps")));
                    }
                    return Scenes.ordered("result", Scenes.ordered("groups", groups, "disputed", disputed,
                            "breaches", c.get("breaches")), "stated", Scenes.ordered("definitionId", definitionId(c)));
                }
                case "E" -> {
                    Map<String, Object> e = research.ask(caller, (String) probe.get("question"), asOf, "graph",
                            (String) d.get("definitionId"));
                    List<Map<String, Object>> calc = new ArrayList<>();
                    for (var c : (List<Map<String, Object>>) e.getOrDefault("calculation", List.of())) {
                        calc.add(Scenes.ordered("groupId", c.get("groupId"), "groupBps", c.get("groupBps"),
                                "disputedBps", c.get("disputedBps"), "breached", c.get("breached")));
                    }
                    List<Map<String, Object>> paths = new ArrayList<>();
                    for (var x : (List<Map<String, Object>>) e.getOrDefault("paths", List.of())) {
                        paths.add(Scenes.ordered("chain", x.get("chain"), "controls", x.get("controls")));
                    }
                    return Scenes.ordered("result", Scenes.ordered("abstained", e.get("abstained"),
                            "calculation", calc, "paths", paths),
                            "stated", Scenes.ordered("definitionId", definitionId(e), "answer", e.get("answer")));
                }
                default -> throw new IllegalStateException("no probe for architecture " + scene);
            }
        } catch (ApiException ex) {
            return Scenes.ordered("result", Scenes.ordered("error", ex.code()), "stated",
                    Scenes.ordered("message", ex.getMessage()));
        }
    }

    @SuppressWarnings("unchecked")
    static Object definitionId(Map<String, Object> body) {
        Map<String, Object> d = (Map<String, Object>) body.get("definition");
        return d == null ? null : d.get("definitionId");
    }
}
