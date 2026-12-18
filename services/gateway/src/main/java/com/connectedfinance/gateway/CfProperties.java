package com.connectedfinance.gateway;

import org.springframework.boot.context.properties.ConfigurationProperties;

@ConfigurationProperties("cf")
public record CfProperties(String mode, String run, String contractDir, String seedDir, String fixturesDir,
                           String tokenSecret, long queryTimeoutMs, Neo4j neo4j, Retrieval retrieval) {
    public record Neo4j(String uri, String user, String password, String database) {}

    /** Scene E retrieval service (Python, behind the gateway). */
    public record Retrieval(String url, String secret, long timeoutMs) {}

    public boolean localMode() {
        return "local".equals(mode);
    }
}
