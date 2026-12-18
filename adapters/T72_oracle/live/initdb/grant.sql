-- Run once by the gvenzl image at first start, as SYS in the CDB root: switch to the PDB where APP_USER lives and let
-- the extract user read the SCN it snapshots at.
ALTER SESSION SET CONTAINER = FREEPDB1;
GRANT EXECUTE ON SYS.DBMS_FLASHBACK TO t72;
