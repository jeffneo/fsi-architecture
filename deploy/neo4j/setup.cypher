// Enterprise Studio prerequisites. Run against the `system` database.
// See: https://neo4j.com/docs/enterprise-studio/current/prerequisites/
// $toolsPassword is passed by the neo4j-init service from deploy/.env.

// 1. Dedicated service account for the tool asset database.
CREATE USER tools_service IF NOT EXISTS
  SET PASSWORD $toolsPassword
  SET PASSWORD CHANGE NOT REQUIRED;

// Note: if deploy/.env is regenerated, run `make clean-volumes` or ALTER the
// password by hand; Neo4j rejects setting the same password again.

// `architect` covers the token and constraint privileges Studio needs to
// create and manage the tool asset schema on startup.
GRANT ROLE architect TO tools_service;

// 2. The tool asset database must exist before Studio starts.
CREATE DATABASE `tools-storage` IF NOT EXISTS WAIT;

// 3. Privileges so Bloom (SHOW INDEXES/CONSTRAINTS) and asset sharing
//    (SHOW ROLE/USER) work for ordinary readers.
GRANT SHOW CONSTRAINTS ON DATABASES * TO reader;
GRANT SHOW INDEXES ON DATABASES * TO reader;
GRANT SHOW ROLE ON DBMS TO reader;
GRANT SHOW USER ON DBMS TO reader;
