-- Two roles: `vap` owns the schema and runs migrations (and the few
-- cross-tenant "system" operations); `vap_app` is what the API, voice runtime
-- and worker use for tenant work. Tables are owned by `vap`, so row-level
-- security policies apply to `vap_app`.
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'vap_app') THEN
    CREATE ROLE vap_app LOGIN PASSWORD 'vap_app';
  END IF;
END $$;

CREATE DATABASE vap_test OWNER vap;
GRANT CONNECT ON DATABASE vap TO vap_app;
GRANT CONNECT ON DATABASE vap_test TO vap_app;

\connect vap
CREATE EXTENSION IF NOT EXISTS citext;
\connect vap_test
CREATE EXTENSION IF NOT EXISTS citext;
