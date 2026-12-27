"""Best-effort operator alerts: Discord webhook, Telegram bot and ntfy.

Configured only through the environment; with nothing set every call is a
no-op. ``notify`` never raises and uses a short timeout, so an alert outage can
never fail a publish or a pipeline run.

    DISCORD_WEBHOOK_URL            Discord channel webhook
    TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID
    NTFY_URL                       full topic URL, e.g. https://ntfy.sh/my-topic
    NOTIFY_TIMEOUT_SECONDS         per-request timeout (default 5)
"""
from __future__ import annotations

import json
import os
import urllib.request
from typing import Callable, Mapping

# Event names used across the codebase (free-form strings are also accepted).
QA_RETRIES_EXHAUSTED = "qa_retries_exhausted"
PUBLISH_UNCERTAIN = "publish_uncertain"
PUBLISH_FAILED = "publish_failed"
QUOTA_HIT = "quota_hit"
OAUTH_FAILURE = "oauth_failure"
RUNWAY_LOW = "runway_low"
LOW_DISK = "low_disk"
QUEUE_ADMISSION_FAILED = "queue_admission_failed"
HEARTBEAT = "daily_heartbeat"

_LEVEL_PREFIX = {"info": "[INFO]", "warning": "[WARN]", "error": "[ALERT]"}


def _post(url: str, body: bytes, headers: Mapping[str, str], timeout: float, opener: Callable | None) -> None:
    request = urllib.request.Request(url, data=body, headers=dict(headers), method="POST")
    (opener or urllib.request.urlopen)(request, timeout=timeout).close()


def configured_targets(env: Mapping[str, str] | None = None) -> list[str]:
    env = os.environ if env is None else env
    targets = []
    if env.get("DISCORD_WEBHOOK_URL", "").strip():
        targets.append("discord")
    if env.get("TELEGRAM_BOT_TOKEN", "").strip() and env.get("TELEGRAM_CHAT_ID", "").strip():
        targets.append("telegram")
    if env.get("NTFY_URL", "").strip():
        targets.append("ntfy")
    return targets


def notify(event: str, message: str, *, level: str = "warning",
           env: Mapping[str, str] | None = None, opener: Callable | None = None) -> bool:
    """Send one alert to every configured target; True if at least one accepted it."""
    try:
        env = os.environ if env is None else env
        try:
            timeout = float(env.get("NOTIFY_TIMEOUT_SECONDS", "5"))
        except ValueError:
            timeout = 5.0
        text = f"{_LEVEL_PREFIX.get(level, '[INFO]')} {event}: {message}"[:1800]
        sent = False
        for target in configured_targets(env):
            try:
                if target == "discord":
                    _post(env["DISCORD_WEBHOOK_URL"].strip(), json.dumps({"content": text}).encode(),
                          {"Content-Type": "application/json"}, timeout, opener)
                elif target == "telegram":
                    url = f"https://api.telegram.org/bot{env['TELEGRAM_BOT_TOKEN'].strip()}/sendMessage"
                    _post(url, json.dumps({"chat_id": env["TELEGRAM_CHAT_ID"].strip(), "text": text}).encode(),
                          {"Content-Type": "application/json"}, timeout, opener)
                else:
                    _post(env["NTFY_URL"].strip(), text.encode("utf-8"),
                          {"Title": event, "Priority": "high" if level == "error" else "default"}, timeout, opener)
                sent = True
            except Exception as exc:  # one dead target must not block the others
                print(f"[notify] {target} failed: {type(exc).__name__}")
        return sent
    except Exception:
        return False
