-- Local only. The app connects as a non-superuser so Row-Level Security (phase 1) applies to it.
-- Migrations run as the owner role (`doordesk`, from POSTGRES_USER).
CREATE ROLE doordesk_app LOGIN PASSWORD 'doordesk_app' NOSUPERUSER NOBYPASSRLS;
GRANT CONNECT ON DATABASE doordesk TO doordesk_app;
GRANT USAGE ON SCHEMA public TO doordesk_app;
ALTER DEFAULT PRIVILEGES FOR ROLE doordesk IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO doordesk_app;
ALTER DEFAULT PRIVILEGES FOR ROLE doordesk IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO doordesk_app;
