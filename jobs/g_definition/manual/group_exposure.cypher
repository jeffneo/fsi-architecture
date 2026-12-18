// Hand-maintained Cypher (architecture G manual baseline): group exposure of one portfolio snapshot, control as verified
// control on every hop. Kept by the graph team outside the ontology; edited by hand when the definition changes.
MATCH (:Snapshot {tenant: $tenant, id: $snapshotId})<-[:IN_SNAPSHOT]-(pos:Position)<-[:HAS]-(:Portfolio {tenant: $tenant, id: $portfolioId})
WHERE pos.marketValueMinor IS NOT NULL
OPTIONAL MATCH (pos)-[:IN]->(:Security {tenant: $tenant})-[:ISSUED_BY]->(iss:Party {tenant: $tenant})
CALL (iss) {
  OPTIONAL MATCH (iss) ((:Party)<-[:OWNED]-(a:OwnershipAssertion)-[:OWNER]->(:Party)
    WHERE a.verifiedControl AND a.tenant = $tenant AND a.observedAt <= datetime($asOf)
      AND a.effectiveFrom <= datetime($asOf) AND (a.effectiveTo IS NULL OR a.effectiveTo > datetime($asOf))
      AND NOT EXISTS { (n:OwnershipAssertion)-[:SUPERSEDES]->(a) WHERE n.observedAt <= datetime($asOf) }){0,6} (top:Party)
  WITH DISTINCT top
  WHERE top IS NOT NULL AND NOT EXISTS {
    MATCH (top)<-[:OWNED]-(u:OwnershipAssertion)
    WHERE u.verifiedControl AND u.observedAt <= datetime($asOf) AND u.effectiveFrom <= datetime($asOf)
      AND (u.effectiveTo IS NULL OR u.effectiveTo > datetime($asOf))
      AND NOT EXISTS { (m:OwnershipAssertion)-[:SUPERSEDES]->(u) WHERE m.observedAt <= datetime($asOf) } }
  RETURN collect(top.id) AS tops
}
WITH pos, CASE WHEN size(tops) = 1 THEN tops[0] END AS groupId
RETURN groupId, sum(pos.marketValueMinor) AS valueMinor
ORDER BY valueMinor DESC, groupId
