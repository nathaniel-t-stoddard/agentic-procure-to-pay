#!/bin/sh
# Creates the database roles once, as the Postgres superuser. Run by the postgres image on first start
# (docker-entrypoint-initdb.d) and by CI before migrations.
#
#   p2p_owner  owns the schema and runs migrations. Not a superuser.
#   p2p_app    the API's and worker's login: reads and writes workflow tables, can only INSERT and SELECT
#              the audit log (a trigger also refuses UPDATE/DELETE for everyone), cannot change the schema.
set -eu
: "${P2P_DB:=p2p}"
: "${P2P_OWNER_PASSWORD:?set P2P_OWNER_PASSWORD}"
: "${P2P_APP_PASSWORD:?set P2P_APP_PASSWORD}"

psql -v ON_ERROR_STOP=1 --username "${POSTGRES_USER:-postgres}" --dbname "${POSTGRES_DB:-postgres}" \
  -v db="$P2P_DB" -v owner_pw="$P2P_OWNER_PASSWORD" -v app_pw="$P2P_APP_PASSWORD" <<'SQL'
SELECT format('CREATE ROLE p2p_owner LOGIN NOSUPERUSER NOCREATEROLE PASSWORD %L', :'owner_pw')
  WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'p2p_owner') \gexec
SELECT format('CREATE ROLE p2p_app LOGIN NOSUPERUSER NOCREATEROLE PASSWORD %L', :'app_pw')
  WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'p2p_app') \gexec
SELECT format('CREATE DATABASE %I OWNER p2p_owner', :'db')
  WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = :'db') \gexec
\connect :db
REVOKE ALL ON DATABASE :"db" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"db" TO p2p_owner, p2p_app;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
ALTER SCHEMA public OWNER TO p2p_owner;
SQL
