"""Deliver outbox messages: email over SMTP (Mailpit locally) and Slack-style incoming webhooks.

Delivery is at least once. The outbox row id travels with each message (``Message-ID`` for email,
``event_id`` for the webhook) so a receiver can drop repeats.
"""

from __future__ import annotations

import asyncio
import smtplib
from email.message import EmailMessage
from typing import Any

import httpx
import structlog

from app.core.config import Settings

log = structlog.get_logger()


def _send_email(settings: Settings, msg_id: int, payload: dict[str, Any]) -> None:
    msg = EmailMessage()
    msg["From"] = settings.mail_from
    msg["To"] = payload["to"]
    msg["Subject"] = payload["subject"]
    msg["Message-ID"] = f"<outbox-{msg_id}@p2p.larkspur.example>"
    msg["X-Invoice-Id"] = str(payload.get("invoiceId", ""))
    msg.set_content(payload["body"])
    if not settings.smtp_host:
        # No mail server in this deployment (the hosted demo): the draft stays in the outbox and the audit
        # log, and is shown on the invoice page, but nothing leaves the system.
        log.info("email_not_sent_no_smtp", to=payload["to"], subject=payload["subject"], outbox=msg_id)
        return
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as smtp:
        smtp.send_message(msg)


async def deliver(
    settings: Settings,
    http: httpx.AsyncClient,
    msg_id: int,
    topic: str,
    invoice_id: str | None,
    payload: dict[str, Any],
) -> None:
    if topic == "email":
        await asyncio.to_thread(_send_email, settings, msg_id, {**payload, "invoiceId": invoice_id})
    elif topic == "slack":
        resp = await http.post(
            settings.slack_webhook_url,
            json={"text": payload["text"], "channel": payload.get("channel"), "event_id": f"outbox-{msg_id}"},
        )
        resp.raise_for_status()
    else:
        raise ValueError(f"unknown topic {topic}")
