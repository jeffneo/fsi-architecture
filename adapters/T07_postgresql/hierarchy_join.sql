-- Architecture C incumbent method: the customer's best hierarchy join, one level deep.
-- A data warehouse typically carries one parent column per issuer: the current majority owner. For each owned party in
-- :tenant, the current version of each ownership link as of :as_of (latest version observed by then, effective then)
-- with the largest stake above 5000 bps is the parent; ties take the smaller owner ID. Issuers without such a link are
-- their own parent. Verified control is not consulted: that is what the graph adds.
WITH latest AS (
  SELECT DISTINCT ON (tenant, owner_id, owned_id) *
  FROM ownership
  WHERE tenant = %(tenant)s AND observed_at <= %(as_of)s::timestamptz
  ORDER BY tenant, owner_id, owned_id, version DESC
),
live AS (
  SELECT * FROM latest
  WHERE effective_from <= %(as_of)s::timestamptz
    AND (effective_to IS NULL OR effective_to > %(as_of)s::timestamptz)
    AND stake_bps > 5000
)
SELECT DISTINCT ON (btrim(owned_id)) btrim(owned_id) AS issuer_id, btrim(owner_id) AS parent_id, stake_bps
FROM live
ORDER BY btrim(owned_id), stake_bps DESC, btrim(owner_id)
