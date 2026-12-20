#!/bin/sh
# One-shot job: apply migrations as the schema owner, then load the synthetic inbox as the app role.
# Idempotent: invoices already loaded are skipped.
set -eu
cd /app/backend
alembic upgrade head  # reads DATABASE_OWNER_URL (alembic/env.py)
p2p-seed
