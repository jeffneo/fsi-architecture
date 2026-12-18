package cf.live;

import cdm.event.common.BusinessEvent;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.google.inject.Guice;
import org.finos.cdm.CdmRuntimeModule;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.regnosys.rosetta.common.validation.RosettaTypeValidator;
import com.regnosys.rosetta.common.validation.ValidationReport;
import com.rosetta.model.lib.validation.ValidationResult;
import org.finos.rune.mapper.RuneJsonObjectMapper;

import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.Properties;

/**
 * T54 live check: the real FINOS CDM Java distribution reads CDM JSON lines (one cdm.event.common.BusinessEvent per
 * line, Rune JSON serialisation), validates each event with the CDM's generated type validators, and writes the
 * events back as CDM JSON lines. stdout: a JSON summary with the CDM version read from the jar's own Maven metadata.
 *
 * Usage: CdmRoundTrip <in.jsonl> <out.jsonl>
 */
public final class CdmRoundTrip {
    public static void main(String[] args) throws Exception {
        RuneJsonObjectMapper mapper = new RuneJsonObjectMapper();
        // The validator's factory is injected: the CDM's own Guice runtime module wires the generated validators.
        RosettaTypeValidator validator = Guice.createInjector(new CdmRuntimeModule())
                .getInstance(RosettaTypeValidator.class);
        ObjectMapper plain = new ObjectMapper();
        ObjectNode summary = plain.createObjectNode();
        summary.put("cdmVersion", cdmVersion());
        ArrayNode events = summary.putArray("events");
        List<String> out = new ArrayList<>();
        for (String line : Files.readAllLines(Path.of(args[0]), StandardCharsets.UTF_8)) {
            if (line.isBlank()) {
                continue;
            }
            BusinessEvent ev = mapper.readValue(line, BusinessEvent.class);
            ValidationReport report = validator.runProcessStep(BusinessEvent.class, ev);
            ObjectNode e = events.addObject();
            e.put("intent", ev.getIntent() == null ? null : ev.getIntent().toString());
            e.put("eventQualifier", ev.getEventQualifier());
            e.put("after", ev.getAfter() == null ? 0 : ev.getAfter().size());
            e.put("checks", report.results().size());
            ArrayNode fails = e.putArray("failures");
            for (ValidationResult<?> f : report.validationFailures()) {
                fails.add(f.getName() + ": " + f.getFailureReason().orElse("") + " at " + f.getPath());
            }
            out.add(mapper.writeValueAsString(ev));
        }
        Files.write(Path.of(args[1]), out, StandardCharsets.UTF_8);
        System.out.println(plain.writeValueAsString(summary));
    }

    private static String cdmVersion() throws Exception {
        try (InputStream in = BusinessEvent.class.getResourceAsStream(
                "/META-INF/maven/org.finos.cdm/cdm-java/pom.properties")) {
            if (in == null) {
                return "unknown";
            }
            Properties p = new Properties();
            p.load(in);
            return p.getProperty("version", "unknown");
        }
    }
}
