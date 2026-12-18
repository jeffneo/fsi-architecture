package com.connectedfinance.gateway;

import org.springframework.boot.context.properties.ConfigurationProperties;

@ConfigurationProperties("cf")
public record CfProperties(String mode, String run, String contractDir, String seedDir, String fixturesDir,
                           String tokenSecret, long queryTimeoutMs, Neo4j neo4j) {
    public record Neo4j(String uri, String user, String password, String database) {}

    public boolean localMode() {
        return "local".equals(mode);
    }
}
