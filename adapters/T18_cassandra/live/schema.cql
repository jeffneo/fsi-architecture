-- T18 source tables: account-device observations by partition (account, day bucket) with explicit expiry, and the
-- extract job's partition plan (expected rows per partition), written by the observation writer.
CREATE KEYSPACE IF NOT EXISTS cf WITH replication = {'class': 'SimpleStrategy', 'replication_factor': 1};
CREATE TABLE IF NOT EXISTS cf.device_obs (
  account text, bucket date, device text, seen_at timestamp, expires_at timestamp, shared boolean,
  PRIMARY KEY ((account, bucket), device, seen_at));
CREATE TABLE IF NOT EXISTS cf.obs_extract (
  job text, account text, bucket date, as_of timestamp, expected_rows int,
  PRIMARY KEY (job, account, bucket));
