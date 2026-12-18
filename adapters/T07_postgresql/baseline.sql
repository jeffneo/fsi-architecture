-- Architecture B incumbent method: recursive SQL over the system of record.
-- Same rules as the graph tool `ownership_paths`: a link's current version as of :as_of is the latest version observed by
-- then; it applies when effective at :as_of. Walks upward from :party at most :max_hops hops, stops at the first repeated
-- party (circular) and flags 6-hop paths whose top still has an owner (truncated). Cumulative stake is rounded half up
-- to whole basis points at each hop.
WITH RECURSIVE
latest AS (
  SELECT DISTINCT ON (tenant, owner_id, owned_id) *
  FROM ownership
  WHERE tenant = %(tenant)s AND observed_at <= %(as_of)s::timestamptz
  ORDER BY tenant, owner_id, owned_id, version DESC
),
live AS (
  SELECT * FROM latest
  WHERE effective_from <= %(as_of)s::timestamptz
    AND (effective_to IS NULL OR effective_to > %(as_of)s::timestamptz)
),
walk AS (
  SELECT l.owner_id AS top,
         ARRAY[btrim(l.owner_id), btrim(l.owned_id)] AS chain,
         jsonb_build_array(jsonb_build_object(
           'assertionId', btrim(l.owner_id) || '-' || btrim(l.owned_id), 'version', l.version,
           'stakeBps', l.stake_bps, 'verifiedControl', l.verified_control, 'docId', l.doc_id,
           'supersedesDocId', l.supersedes_doc_id,
           'observedAt', to_char(l.observed_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"'))) AS hops,
         (10000::bigint * l.stake_bps + 5000) / 10000 AS cumulative_bps,
         1 AS depth,
         false AS circular
  FROM live l
  WHERE l.owned_id = %(party)s
  UNION ALL
  SELECT l.owner_id,
         btrim(l.owner_id) || w.chain,
         jsonb_build_array(jsonb_build_object(
           'assertionId', btrim(l.owner_id) || '-' || btrim(l.owned_id), 'version', l.version,
           'stakeBps', l.stake_bps, 'verifiedControl', l.verified_control, 'docId', l.doc_id,
           'supersedesDocId', l.supersedes_doc_id,
           'observedAt', to_char(l.observed_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"'))) || w.hops,
         (w.cumulative_bps * l.stake_bps + 5000) / 10000,
         w.depth + 1,
         btrim(l.owner_id) = ANY (w.chain)
  FROM walk w
  JOIN live l ON l.owned_id = w.top
  WHERE w.depth < %(max_hops)s AND NOT w.circular
)
SELECT w.chain, w.hops, w.cumulative_bps, w.circular,
       (w.depth = %(max_hops)s AND NOT w.circular
        AND EXISTS (SELECT 1 FROM live up WHERE up.owned_id = w.top)) AS truncated
FROM walk w
ORDER BY array_length(w.chain, 1), w.chain;
