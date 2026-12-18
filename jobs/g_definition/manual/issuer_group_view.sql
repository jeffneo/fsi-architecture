-- Hand-maintained warehouse view (architecture G manual baseline): an issuer's group is the single top controller reached
-- through links where control is verified. Kept by the warehouse team; edited by hand when the definition changes.
CREATE OR REPLACE VIEW g_semantic.manual_issuer_group AS
WITH RECURSIVE ctl AS (
  SELECT owner_id, owned_id FROM g_semantic.ownership_asof WHERE verified_control
), walk (issuer_id, party_id, depth, path) AS (
  SELECT DISTINCT issuer_id, issuer_id, 0, ARRAY[issuer_id] FROM g_semantic.positions WHERE issuer_id IS NOT NULL
  UNION ALL
  SELECT w.issuer_id, c.owner_id, w.depth + 1, w.path || c.owner_id
  FROM walk w JOIN ctl c ON c.owned_id = w.party_id
  WHERE w.depth < 6 AND NOT c.owner_id = ANY (w.path)
)
SELECT issuer_id, min(party_id) AS group_id
FROM walk w
WHERE NOT EXISTS (SELECT 1 FROM ctl c WHERE c.owned_id = w.party_id)
GROUP BY issuer_id
HAVING count(DISTINCT party_id) = 1
