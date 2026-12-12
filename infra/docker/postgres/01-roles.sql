-- Local/CI only (RDS roles are created by Terraform in phase 8). Runs as the bootstrap superuser.
--   migrator   owns the schema and all tables; runs Alembic.
--   app_user   the API and workers. Subject to Row-Level Security (NOBYPASSRLS).
--   admin_user admin console only. BYPASSRLS; every use is written to audit_log.
CREATE ROLE migrator LOGIN PASSWORD 'migrator' NOSUPERUSER NOBYPASSRLS;
CREATE ROLE app_user LOGIN PASSWORD 'app_user' NOSUPERUSER NOBYPASSRLS;
CREATE ROLE admin_user LOGIN PASSWORD 'admin_user' NOSUPERUSER BYPASSRLS;
ALTER DATABASE doordesk OWNER TO migrator;
\connect doordesk
ALTER SCHEMA public OWNER TO migrator;
GRANT USAGE ON SCHEMA public TO app_user, admin_user;
