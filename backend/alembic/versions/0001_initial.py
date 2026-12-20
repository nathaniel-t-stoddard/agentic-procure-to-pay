"""Initial schema: documents, invoices, durable jobs, outbox, agent runs, decisions, approvals, audit log.

Revision ID: 0001
"""

from __future__ import annotations

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

SCHEMA = """
CREATE TABLE documents (
    id            uuid PRIMARY KEY,
    sha256        text NOT NULL UNIQUE,
    filename      text NOT NULL,
    media_type    text NOT NULL DEFAULT 'application/pdf',
    size_bytes    integer NOT NULL,
    has_text      boolean NOT NULL,
    content       bytea NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE invoices (
    id                text PRIMARY KEY,
    document_id       uuid NOT NULL REFERENCES documents(id),
    source            text NOT NULL DEFAULT 'inbox',
    status            text NOT NULL,
    vendor_id         text,
    vendor_name       text,
    invoice_number    text,
    invoice_date      date,
    due_date          date,
    total             numeric(14, 2),
    currency          text NOT NULL DEFAULT 'USD',
    po_number         text,
    extraction        jsonb,
    extraction_method text,
    confidence        real,
    match             jsonb,
    exceptions        text[] NOT NULL DEFAULT '{}',
    flags             text[] NOT NULL DEFAULT '{}',
    resolution        text,
    hold_reason       text,
    straight_through  boolean NOT NULL DEFAULT false,
    erp_document      text,
    received_on       date NOT NULL DEFAULT current_date,  -- the business date on the mailroom stamp
    received_at       timestamptz NOT NULL DEFAULT clock_timestamp(),  -- when the system took it in
    decided_at        timestamptz,
    posted_at         timestamptz,
    version           integer NOT NULL DEFAULT 1,
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT invoices_status_check CHECK (status IN (
        'received', 'extracting', 'needs_entry', 'matching', 'exception', 'pending_approval',
        'approved', 'posting', 'posted', 'on_hold', 'rejected', 'failed'))
);
CREATE INDEX invoices_status_idx ON invoices (status, received_at);
CREATE INDEX invoices_vendor_idx ON invoices (vendor_id, invoice_date);

-- Durable work queue. Workers claim with FOR UPDATE SKIP LOCKED and hold a lease; an expired lease is
-- reclaimed, so a crashed worker's job runs again. idempotency_key makes enqueueing the same step twice a no-op.
CREATE TABLE jobs (
    id               bigserial PRIMARY KEY,
    kind             text NOT NULL,
    invoice_id       text REFERENCES invoices(id),
    payload          jsonb NOT NULL DEFAULT '{}',
    status           text NOT NULL DEFAULT 'queued'
                     CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'dead')),
    attempts         integer NOT NULL DEFAULT 0,
    max_attempts     integer NOT NULL DEFAULT 5,
    run_after        timestamptz NOT NULL DEFAULT now(),
    locked_by        text,
    locked_until     timestamptz,
    last_error       text,
    idempotency_key  text NOT NULL UNIQUE,
    created_at       timestamptz NOT NULL DEFAULT now(),
    started_at       timestamptz,
    finished_at      timestamptz
);
CREATE INDEX jobs_ready_idx ON jobs (run_after) WHERE status = 'queued';
CREATE INDEX jobs_lease_idx ON jobs (locked_until) WHERE status = 'running';
CREATE INDEX jobs_invoice_idx ON jobs (invoice_id);

-- Transactional outbox: written in the same transaction as the state change it announces, delivered
-- afterwards (email, chat webhook) at least once, with the row id as the receiver's deduplication key.
CREATE TABLE outbox (
    id            bigserial PRIMARY KEY,
    topic         text NOT NULL CHECK (topic IN ('email', 'slack')),
    invoice_id    text REFERENCES invoices(id),
    payload       jsonb NOT NULL,
    status        text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'sent', 'dead')),
    attempts      integer NOT NULL DEFAULT 0,
    available_at  timestamptz NOT NULL DEFAULT now(),
    last_error    text,
    created_at    timestamptz NOT NULL DEFAULT now(),
    sent_at       timestamptz
);
CREATE INDEX outbox_pending_idx ON outbox (available_at) WHERE status = 'pending';

CREATE TABLE agent_runs (
    id            bigserial PRIMARY KEY,
    invoice_id    text NOT NULL REFERENCES invoices(id),
    mode          text NOT NULL,
    status        text NOT NULL,
    resolution    text,
    proposal      jsonb,
    trace         jsonb NOT NULL DEFAULT '[]',
    guard         jsonb,
    usage         jsonb,
    started_at    timestamptz NOT NULL DEFAULT now(),
    finished_at   timestamptz
);
CREATE INDEX agent_runs_invoice_idx ON agent_runs (invoice_id, id DESC);

-- Approval steps: payment approvals by amount, the cost-center sign-off for non-PO spend, and the two
-- signatures a remittance change needs.
CREATE TABLE approvals (
    id            bigserial PRIMARY KEY,
    invoice_id    text NOT NULL REFERENCES invoices(id),
    kind          text NOT NULL CHECK (kind IN ('payment', 'coding', 'bank_change', 'price_change')),
    step          integer NOT NULL,
    required_role text NOT NULL,
    status        text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected', 'cancelled')),
    decided_by    text,
    decided_at    timestamptz,
    comment       text,
    created_at    timestamptz NOT NULL DEFAULT now(),
    UNIQUE (invoice_id, kind, step)
);
CREATE INDEX approvals_pending_idx ON approvals (required_role) WHERE status = 'pending';

-- Responses to state-changing API calls, so a client retry with the same Idempotency-Key gets the
-- original answer instead of acting twice.
CREATE TABLE api_idempotency (
    key           text PRIMARY KEY,
    actor         text NOT NULL,
    request_hash  text NOT NULL,
    response      jsonb NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now()
);

-- Append-only, hash-chained audit log. Each row's hash covers the previous row's hash, so editing or
-- deleting history breaks the chain (GET /api/audit/verify). The app role can insert and read, nothing else,
-- and a trigger refuses UPDATE and DELETE even for the owner.
CREATE TABLE audit_log (
    id          bigserial PRIMARY KEY,
    at          timestamptz NOT NULL DEFAULT now(),
    actor       text NOT NULL,
    action      text NOT NULL,
    invoice_id  text,
    details     jsonb NOT NULL DEFAULT '{}',
    prev_hash   text NOT NULL,
    hash        text NOT NULL
);
CREATE INDEX audit_invoice_idx ON audit_log (invoice_id, id);

CREATE FUNCTION audit_log_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_log is append-only';
END $$;
CREATE TRIGGER audit_log_no_update BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION audit_log_immutable();
CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION audit_log_immutable();

-- Serialize audit appends so the chain has one order.
CREATE FUNCTION audit_append(p_actor text, p_action text, p_invoice text, p_details jsonb)
RETURNS bigint LANGUAGE plpgsql AS $$
DECLARE
    prev text;
    new_id bigint;
    ts timestamptz := clock_timestamp();
BEGIN
    PERFORM pg_advisory_xact_lock(4242);
    SELECT hash INTO prev FROM audit_log ORDER BY id DESC LIMIT 1;
    prev := coalesce(prev, 'genesis');
    INSERT INTO audit_log (at, actor, action, invoice_id, details, prev_hash, hash)
    VALUES (ts, p_actor, p_action, p_invoice, p_details, prev,
            encode(sha256(convert_to(prev || '|' || p_actor || '|' || p_action || '|' || coalesce(p_invoice, '')
                   || '|' || p_details::text || '|' || to_char(ts AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US'),
                   'UTF8')), 'hex'))
    RETURNING id INTO new_id;
    RETURN new_id;
END $$;
"""

GRANTS = """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'p2p_app') THEN
        GRANT USAGE ON SCHEMA public TO p2p_app;
        GRANT SELECT, INSERT, UPDATE ON documents, invoices, jobs, outbox, agent_runs, approvals, api_idempotency
            TO p2p_app;
        GRANT DELETE ON api_idempotency TO p2p_app;
        GRANT SELECT, INSERT ON audit_log TO p2p_app;
        GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO p2p_app;
        GRANT EXECUTE ON FUNCTION audit_append(text, text, text, jsonb) TO p2p_app;
    END IF;
END $$;
"""


def split_sql(script: str) -> list[str]:
    """Split on semicolons outside dollar-quoted bodies and comments (asyncpg runs one statement at a time)."""
    statements, buf, in_dollar, i = [], [], False, 0
    while i < len(script):
        if script.startswith("$$", i):
            in_dollar = not in_dollar
            buf.append("$$")
            i += 2
            continue
        ch = script[i]
        if not in_dollar and script.startswith("--", i):
            end = script.find("\n", i)
            i = len(script) if end == -1 else end
            continue
        if ch == ";" and not in_dollar:
            stmt = "".join(buf).strip()
            if stmt:
                statements.append(stmt)
            buf = []
        else:
            buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        statements.append(tail)
    return statements


def upgrade() -> None:
    for statement in [*split_sql(SCHEMA), GRANTS]:
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS audit_log_no_update ON audit_log")
    op.execute("DROP TRIGGER IF EXISTS audit_log_no_truncate ON audit_log")
    for table in ("api_idempotency", "audit_log", "approvals", "agent_runs", "outbox", "jobs", "invoices", "documents"):
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
    op.execute("DROP FUNCTION IF EXISTS audit_log_immutable()")
    op.execute("DROP FUNCTION IF EXISTS audit_append(text, text, text, jsonb)")
