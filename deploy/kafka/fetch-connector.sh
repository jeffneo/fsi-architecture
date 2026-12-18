#!/bin/sh
# Downloads the Neo4j Connector for Kafka from the official GitHub release and verifies the published SHA-256.
set -eu
V="${NEO4J_KAFKA_CONNECTOR_VERSION:-6.1.0}"
D="$(dirname "$0")/plugins/neo4j-kafka-connector-$V"
J="neo4j-kafka-connect-neo4j-$V.jar"
U="https://github.com/neo4j/neo4j-kafka-connector/releases/download/$V"
if [ -f "$D/$J" ]; then echo "connector $V present"; exit 0; fi
mkdir -p "$D"
curl -fsSL -o "$D/$J" "$U/$J"
want="$(curl -fsSL "$U/$J.sha256" | awk '{print $1}')"
got="$(shasum -a 256 "$D/$J" | awk '{print $1}')"
if [ "$want" != "$got" ]; then rm -f "$D/$J"; echo "checksum mismatch for $J" >&2; exit 1; fi
echo "connector $V verified sha256 $got"
