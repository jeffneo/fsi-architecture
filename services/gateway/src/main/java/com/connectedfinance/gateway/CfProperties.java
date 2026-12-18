package com.connectedfinance.gateway;

import org.springframework.boot.context.properties.ConfigurationProperties;

@ConfigurationProperties("cf")
public record CfProperties(String mode, String run, String contractDir, String seedDir, String fixturesDir,
                           String tokenSecret, long queryTimeoutMs, Neo4j neo4j, Retrieval retrieval,
                           OpenFgaSettings openfga) {
    public record Neo4j(String uri, String user, String password, String database) {}

    /** Architecture E retrieval service (Python, behind the gateway). */
    public record Retrieval(String url, String secret, long timeoutMs) {}

    /** Architecture F OpenFGA (T80): Check requests confirm every candidate entitlement path. */
    public record OpenFgaSettings(String url, String key, long timeoutMs) {}

    public boolean localMode() {
        return "local".equals(mode);
    }
}
