from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram

HTTP_REQUESTS = Counter("p2p_http_requests_total", "HTTP requests", ["method", "route", "status"])
INVOICES_ROUTED = Counter("p2p_invoices_routed_total", "Where matched invoices went", ["outcome"])
AGENT_RUNS = Counter("p2p_agent_runs_total", "Exception agent runs", ["mode", "guard_overridden"])
STEP_SECONDS = Histogram(
    "p2p_step_seconds", "Workflow step duration", ["kind"], buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60)
)
JOBS_FINISHED = Counter("p2p_jobs_finished_total", "Jobs finished", ["kind", "status"])
OUTBOX_SENT = Counter("p2p_outbox_total", "Outbox deliveries", ["topic", "result"])
QUEUE_DEPTH = Gauge("p2p_queue_depth", "Jobs waiting", ["status"])
