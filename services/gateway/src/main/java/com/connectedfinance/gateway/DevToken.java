package com.connectedfinance.gateway;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Instant;
import java.util.Base64;
import java.util.Map;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import tools.jackson.databind.json.JsonMapper;

/**
 * DEV STUB, NOT AN IDENTITY PROVIDER. A locally signed token standing in for Keycloak (docs/adr/004) until architecture F.
 * Format: cfdev.&lt;base64url(json claims)&gt;.&lt;base64url(HMAC-SHA256(secret, "cfdev." + claims))&gt;.
 * Claims: iss = cf-dev-token-stub, sub, persona, tenant, purpose, exp (epoch seconds). Mint with `make token`.
 */
public final class DevToken {
    public static final String ISSUER = "cf-dev-token-stub";
    private static final JsonMapper JSON = JsonMapper.builder().build();

    private DevToken() {}

    public static final class InvalidToken extends RuntimeException {
        public InvalidToken(String message) {
            super(message);
        }
    }

    public static Caller verify(String token, String secret, Instant now) {
        if (secret == null || secret.length() < 32) {
            throw new InvalidToken("gateway has no dev token secret configured");
        }
        if (token == null) {
            throw new InvalidToken("missing bearer token");
        }
        String[] parts = token.split("\\.");
        if (parts.length != 3 || !"cfdev".equals(parts[0])) {
            throw new InvalidToken("malformed token");
        }
        byte[] expected = sign(secret, parts[0] + "." + parts[1]);
        byte[] given;
        try {
            given = Base64.getUrlDecoder().decode(parts[2]);
        } catch (IllegalArgumentException e) {
            throw new InvalidToken("malformed signature");
        }
        if (!MessageDigest.isEqual(expected, given)) {
            throw new InvalidToken("bad signature");
        }
        Map<?, ?> claims;
        try {
            claims = JSON.readValue(new String(Base64.getUrlDecoder().decode(parts[1]), StandardCharsets.UTF_8), Map.class);
        } catch (RuntimeException e) {
            throw new InvalidToken("malformed claims");
        }
        if (!ISSUER.equals(claims.get("iss"))) {
            throw new InvalidToken("wrong issuer");
        }
        Object exp = claims.get("exp");
        if (!(exp instanceof Number n) || n.longValue() <= now.getEpochSecond()) {
            throw new InvalidToken("expired token");
        }
        for (String k : new String[] {"sub", "persona", "tenant", "purpose"}) {
            if (!(claims.get(k) instanceof String s) || s.isBlank()) {
                throw new InvalidToken("missing claim " + k);
            }
        }
        return new Caller((String) claims.get("sub"), (String) claims.get("persona"), (String) claims.get("tenant"),
                (String) claims.get("purpose"));
    }

    static byte[] sign(String secret, String data) {
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(secret.getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
            return mac.doFinal(data.getBytes(StandardCharsets.UTF_8));
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }

    /** Test helper: the same format `make token` produces. */
    static String mint(String secret, Map<String, Object> claims) {
        String body = Base64.getUrlEncoder().withoutPadding()
                .encodeToString(JSON.writeValueAsString(claims).getBytes(StandardCharsets.UTF_8));
        String head = "cfdev." + body;
        return head + "." + Base64.getUrlEncoder().withoutPadding().encodeToString(sign(secret, head));
    }
}
