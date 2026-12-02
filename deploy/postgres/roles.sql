-- Bootstrap login roles for a fresh isolated PostgreSQL (dev / CI).
-- Run as a superuser (e.g. postgres). Passwords here are for CI/dev only — never production.
-- Create the target database separately, then grant connect/create (see scripts/ci_pg_bootstrap.sh).

DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'agentforge_migrator') THEN
    CREATE ROLE agentforge_migrator LOGIN PASSWORD 'agentforge_migrator_ci';
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'agentforge_api') THEN
    CREATE ROLE agentforge_api LOGIN PASSWORD 'agentforge_api_ci';
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'agentforge_driver') THEN
    CREATE ROLE agentforge_driver LOGIN PASSWORD 'agentforge_driver_ci';
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'agentforge_worker') THEN
    CREATE ROLE agentforge_worker LOGIN PASSWORD 'agentforge_worker_ci';
  END IF;
END
$$;
