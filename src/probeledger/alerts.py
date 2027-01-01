"""Alert state machine + webhook delivery.

An endpoint pages only after `failure_threshold` consecutive failures and
recovers only after `success_threshold` consecutive successes, so one flaky
probe never pages and one lucky probe never closes an incident. Results
inside a maintenance window are recorded but never move the state machine.
"""
from __future__ import annotations

import json
import urllib.request

from .models import Config, Endpoint, ProbeResult, Webhook
from .store import Store


def payload_for(style: str, event: dict) -> dict:
    text = (f"[{event['event'].upper()}] {event['endpoint']}: {event['reason']}")
    if style == "slack":
        return {"text": text}
    if style == "discord":
        return {"content": text}
    return event


def send_webhook(hook: Webhook, event: dict, opener=None) -> tuple[bool, str]:
    data = json.dumps(payload_for(hook.style, event)).encode()
    req = urllib.request.Request(
        hook.url, data=data, method="POST",
        headers={"Content-Type": "application/json", **hook.headers})
    open_fn = opener or (lambda r, timeout: urllib.request.urlopen(r, timeout=timeout))
    try:
        with open_fn(req, hook.timeout_s) as resp:
            return 200 <= resp.status < 300, f"HTTP {resp.status}"
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"


class AlertEngine:
    def __init__(self, config: Config, store: Store, sender=send_webhook):
        self.config, self.store, self.sender = config, store, sender

    def process(self, ep: Endpoint, result: ProbeResult) -> dict | None:
        """Update state for one result; return an event dict on transition."""
        if result.maintenance:
            return None
        state = self.store.get_state(ep.name)
        alerting = bool(state["alerting"])
        failures = int(state["consecutive_failures"])
        successes = int(state["consecutive_successes"])
        since = state["since"]
        event = None
        if result.ok:
            successes, failures = successes + 1, 0
            if alerting and successes >= ep.success_threshold:
                alerting, since = False, None
                self.store.close_incident(ep.name, result.ts)
                event = {"event": "recovered", "endpoint": ep.name, "ts": result.ts,
                         "reason": f"{successes} consecutive successes"}
        else:
            failures, successes = failures + 1, 0
            if not alerting and failures >= ep.failure_threshold:
                alerting, since = True, result.ts
                reason = result.error or "failed checks: " + ",".join(
                    k for k, v in result.checks.items() if not v)
                self.store.open_incident(ep.name, result.ts, reason)
                event = {"event": "down", "endpoint": ep.name, "ts": result.ts,
                         "reason": reason, "consecutive_failures": failures}
        self.store.set_state(ep.name, alerting=alerting, failures=failures,
                             successes=successes, since=since)
        if event:
            event["deliveries"] = [
                {"webhook": h.name, "ok": ok, "detail": detail}
                for h in self.config.webhooks
                for ok, detail in [self.sender(h, event)]]
        return event
