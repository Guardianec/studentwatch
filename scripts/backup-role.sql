-- Dedicated SQL role without group memberships or ownership. No DDL, no writes.
BEGIN;
GRANT USAGE ON SCHEMA public TO postup_backup;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO postup_backup;
-- pg_dump locks even tables excluded from data. Protect the reader like the entire DB.
GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO postup_backup;
ALTER ROLE postup_backup SET default_transaction_read_only = on;
COMMIT;
