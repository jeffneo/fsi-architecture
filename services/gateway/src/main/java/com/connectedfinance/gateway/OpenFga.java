package com.connectedfinance.gateway;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.regex.Pattern;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import tools.jackson.databind.json.JsonMapper;

/**
 * OpenFGA Check client (T80). OpenFGA owns effective permissions: a candidate path in the graph is shown as access only
 * when a Check against the authorization model ID recorded with the copied tuples allows it. Failures fail closed
 * (503), never open.
 */
@Component
public class OpenFga {
    private static final JsonMapper JSON = JsonMapper.builder().build();
    static final Pattern ULID = Pattern.compile("^[0-9A-HJKMNP-TV-Z]{26}$");

    /** A Check request and its answer, kept with the response as evidence. */
    public record Check(String user, String relation, String object, String at, String storeId, String modelId,
                        boolean allowed) {
        Map<String, Object> asMap() {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("user", user);
            m.put("relation", relation);
            m.put("object", object);
            m.put("at", at);
            m.put("modelId", modelId);
            m.put("allowed", allowed);
            return m;
        }
    }

    private final CfProperties props;
    private final HttpClient http;

    public OpenFga(CfProperties props) {
        this.props = props;
        this.http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(3)).build();
    }

    @SuppressWarnings("unchecked")
    public Check check(String storeId, String modelId, String user, String relation, String object, String at) {
        if (storeId == null || modelId == null || !ULID.matcher(storeId).matches() || !ULID.matcher(modelId).matches()) {
            throw new ApiException(HttpStatus.SERVICE_UNAVAILABLE, "authorization_unavailable",
                    "a candidate path carries no OpenFGA store or model ID; run make seed");
        }
        Map<String, Object> body = Map.of("authorization_model_id", modelId,
                "tuple_key", Map.of("user", user, "relation", relation, "object", object),
                "context", Map.of("at", at));
        HttpResponse<String> res;
        try {
            res = http.send(HttpRequest.newBuilder(URI.create(props.openfga().url() + "/stores/" + storeId + "/check"))
                    .timeout(Duration.ofMillis(props.openfga().timeoutMs()))
                    .header("Content-Type", "application/json")
                    .header("Authorization", "Bearer " + props.openfga().key())
                    .POST(HttpRequest.BodyPublishers.ofString(JSON.writeValueAsString(body))).build(),
                    HttpResponse.BodyHandlers.ofString());
        } catch (IOException e) {
            throw new ApiException(HttpStatus.SERVICE_UNAVAILABLE, "authorization_unavailable",
                    "OpenFGA unreachable: " + e.getClass().getSimpleName());
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new ApiException(HttpStatus.SERVICE_UNAVAILABLE, "authorization_unavailable", "interrupted");
        }
        if (res.statusCode() != 200) {
            throw new ApiException(HttpStatus.SERVICE_UNAVAILABLE, "authorization_unavailable",
                    "OpenFGA Check returned HTTP " + res.statusCode());
        }
        Map<String, Object> out = JSON.readValue(res.body(), LinkedHashMap.class);
        return new Check(user, relation, object, at, storeId, modelId, Boolean.TRUE.equals(out.get("allowed")));
    }
}
