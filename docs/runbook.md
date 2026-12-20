# Runbook

## Start, stop, reset

```bash
make up       # build and start; web :3104, API :8104/docs, ERP :9401/docs, Mailpit :9402
make logs
make reset    # drop the database volume and re-seed: every invoice is processed again
make down
```

The `migrate` service runs migrations as `p2p_owner` and loads the inbox; the worker processes it in
about ten seconds.

## Health and metrics

- `GET /health` on the API and the ERP.
- API metrics on `/metrics`: `p2p_http_requests_total`, `p2p_invoices_routed_total{outcome}`.
- Worker metrics on `METRICS_PORT` (9100 in compose): `p2p_jobs_finished_total{kind,status}`,
  `p2p_queue_depth{status}`, `p2p_outbox_total{topic,result}`, `p2p_agent_runs_total{mode,guard_overridden}`
  and the step-duration histogram.
- `GET /api/ops/jobs` lists queued, running, failed and dead jobs (any persona); retrying needs an admin.

## A job is dead

1. Open the invoice; the History panel shows the error and attempts.
2. Fix the cause (ERP down, bad data). An ERP 4xx is not retried: it is a data problem.
3. Retry as an admin (`sokoro`): `POST /api/ops/jobs/{id}/retry`.

Retrying a `post` job is safe: the idempotency key returns the original ERP document if the first attempt
committed.

## The outbox is backing up

`SELECT topic, status, count(*) FROM outbox GROUP BY 1, 2;` Failed messages retry with backoff and
dead-letter after the maximum attempts. Check Mailpit (`SMTP_HOST`) and the webhook URL.

## The audit chain reports a break

`GET /api/audit/verify` (or the button on the Audit log page) returns the first entry that doesn't match.
The app role can't change the table, so a break means someone with the owner or superuser role did. Treat
it as an incident: snapshot the database before anything else.

## Recording Claude runs (costs money)

Replay mode needs no credentials. To record vision reads for the 24 scans and agent runs for the 83
exceptions:

```bash
ant auth login        # or set ANTHROPIC_API_KEY
make record           # asks before calling the API
make eval             # scores the recorded runs
```

Estimate: about $10 to $20 at Claude Opus 5.5 list prices ($4 / $20 per million tokens) with prompt
caching, at `LLM_EFFORT=medium`. `p2p-record --limit 3` records a small sample first and prints the
actual cost; recorded runs are skipped on a re-run.

## MCP server

```bash
make mcp                                            # stdio
uv run p2p-mcp --http --port 9404 --client-name ops  # streamable HTTP
```

Claude Code: `claude mcp add p2p -- uv run --directory /path/to/agentic-procure-to-pay p2p-mcp`.
Proposals appear on the invoice as an agent run with mode `mcp`.

## Deploy to Google Cloud (free tier)

1. Create a Neon project; run `infra/db/init-roles.sh` against it.
2. `cd infra/terraform && terraform init && terraform apply -var-file=example.tfvars` with
   `TF_VAR_database_url` and `TF_VAR_database_owner_url` exported.
3. Push the image: `docker build -f backend/Dockerfile -t <image_repository>/api:latest . && docker push ...`
4. `gcloud run jobs execute p2p-seed --region us-central1 --wait`.
5. Deploy `frontend/` to Vercel with `NEXT_PUBLIC_API_URL` set to the `api_url` output.
