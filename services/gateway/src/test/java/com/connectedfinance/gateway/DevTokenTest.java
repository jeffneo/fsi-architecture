package com.connectedfinance.gateway;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

import java.time.Instant;
import java.util.HashMap;
import java.util.Map;
import org.junit.jupiter.api.Test;

class DevTokenTest {
    static final String SECRET = "0123456789abcdef0123456789abcdef0123456789abcdef";
    static final Instant NOW = Instant.parse("2026-06-01T12:00:00Z");

    static Map<String, Object> claims() {
        Map<String, Object> c = new HashMap<>();
        c.put("iss", DevToken.ISSUER);
        c.put("sub", "analyst-1");
        c.put("persona", "fraud_analyst");
        c.put("tenant", "N");
        c.put("purpose", "fraud");
        c.put("exp", NOW.getEpochSecond() + 600);
        return c;
    }

    @Test
    void verifiesAGoodToken() {
        Caller c = DevToken.verify(DevToken.mint(SECRET, claims()), SECRET, NOW);
        assertEquals(new Caller("analyst-1", "fraud_analyst", "N", "fraud"), c);
    }

    @Test
    void rejectsTamperingExpiryWrongIssuerAndMissingClaims() {
        String good = DevToken.mint(SECRET, claims());
        String[] p = good.split("\\.");
        String tampered = p[0] + "." + DevToken.mint(SECRET, Map.of("x", 1)).split("\\.")[1] + "." + p[2];
        assertThrows(DevToken.InvalidToken.class, () -> DevToken.verify(tampered, SECRET, NOW));
        assertThrows(DevToken.InvalidToken.class, () -> DevToken.verify(good, SECRET.replace('0', '1'), NOW));
        assertThrows(DevToken.InvalidToken.class, () -> DevToken.verify(good, SECRET, NOW.plusSeconds(601)));
        var wrongIss = claims();
        wrongIss.put("iss", "someone-else");
        assertThrows(DevToken.InvalidToken.class, () -> DevToken.verify(DevToken.mint(SECRET, wrongIss), SECRET, NOW));
        var noTenant = claims();
        noTenant.remove("tenant");
        assertThrows(DevToken.InvalidToken.class, () -> DevToken.verify(DevToken.mint(SECRET, noTenant), SECRET, NOW));
        assertThrows(DevToken.InvalidToken.class, () -> DevToken.verify(null, SECRET, NOW));
        assertThrows(DevToken.InvalidToken.class, () -> DevToken.verify(good, "short", NOW));
    }
}
