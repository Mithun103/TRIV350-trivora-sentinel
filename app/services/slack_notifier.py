"""Slack Escalation Notifier — sends incident escalations via Webhook or Bot API."""

from __future__ import annotations

import logging

import requests

import app.config as cfg

logger = logging.getLogger(__name__)


def _trim_clean(text: str, limit: int = 1200) -> str:
    s = str(text or "").strip()
    if len(s) <= limit:
        return s
    cut = s[:limit].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return f"{cut}..."


def send_slack_escalation(
    incident: dict,
    *,
    channel: str | None = None,
    notes: str = "",
) -> dict:
    """Send an escalated incident alert to Slack (Bot API or Incoming Webhook)."""
    inc_id = incident.get("incident_id") or "unknown"
    pod = incident.get("pod") or incident.get("deployment") or ""
    if not pod or pod == "unknown":
        pod = incident.get("scope") or "cluster"
    ns = incident.get("namespace") or "default"
    sev = str(incident.get("severity") or "high").upper()
    root_cause = _trim_clean(incident.get("root_cause") or "Pending root-cause investigation", 500)
    diagnosis = _trim_clean(incident.get("diagnosis") or "", 1200)
    action_taken = incident.get("action_taken") or "none"

    target_channel = (channel or getattr(cfg, "SLACK_CHANNEL", None) or "#incidents").strip()
    text = (
        f"*[SENTINEL ESCALATION]* `{inc_id}` ({sev})\n"
        f"*Target:* `{ns}/{pod}`\n"
        f"*Root Cause:* {root_cause}\n"
        f"*Actions Tried:* `{action_taken}`\n"
        + (f"*Diagnosis:* {diagnosis}\n" if diagnosis and diagnosis != root_cause else "")
        + (f"*Notes:* {notes}\n" if notes else "")
    )

    bot_token = getattr(cfg, "SLACK_BOT_TOKEN", None)
    webhook_url = getattr(cfg, "SLACK_WEBHOOK_URL", None)

    if bot_token:
        try:
            resp = requests.post(
                "https://slack.com/api/chat.postMessage",
                headers={"Authorization": f"Bearer {bot_token}", "Content-Type": "application/json"},
                json={"channel": target_channel, "text": text},
                timeout=6.0,
            )
            data = resp.json() if resp.ok else {}
            ok = bool(resp.ok and data.get("ok"))
            return {"sent": ok, "channel": target_channel, "detail": "Sent via Slack Bot API" if ok else str(data.get("error") or resp.text[:160])}
        except Exception as exc:
            logger.warning("Slack Bot API error: %s", exc)
            return {"sent": False, "channel": target_channel, "detail": str(exc)}

    if webhook_url:
        try:
            payload = {"text": text}
            if channel and channel.strip():
                payload["channel"] = channel.strip()
            resp = requests.post(
                webhook_url,
                json=payload,
                timeout=6.0,
            )
            return {"sent": resp.ok, "channel": target_channel, "detail": "Sent via Slack Webhook" if resp.ok else resp.text[:160]}
        except Exception as exc:
            logger.warning("Slack Webhook error: %s", exc)
            return {"sent": False, "channel": target_channel, "detail": str(exc)}

    return {
        "sent": False,
        "channel": target_channel,
        "detail": "Escalated locally (set SLACK_WEBHOOK_URL or SLACK_BOT_TOKEN in .env to deliver to Slack)",
    }
