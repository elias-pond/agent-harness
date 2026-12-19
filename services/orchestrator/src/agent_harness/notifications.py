"""Durable in-app notifications with opt-in, best-effort external delivery."""

import json
import logging
import smtplib
import ssl
from collections.abc import Callable
from email.message import EmailMessage

import httpx

from .db import Database
from .inference import JobMissing


def adapters(http: httpx.Client, options: dict) -> dict[str, Callable[[str], None]]:
    channels = {}

    def sender(url, field, extra):
        def send(text: str):
            if httpx.URL(url).scheme != "https":
                raise ValueError("Notification destinations require HTTPS.")
            response = http.post(url, json={field: text, **extra}, timeout=5, follow_redirects=False)
            response.raise_for_status()
        return send

    for name, option, field in (
        ("discord", "HARNESS_DISCORD_URL", "content"),
        ("slack", "HARNESS_SLACK_URL", "text"),
        ("webhook", "HARNESS_NOTIFY_URL", "text"),
    ):
        if url := options.get(option):
            extra = {"allowed_mentions": {"parse": []}} if name == "discord" else {}
            channels[name] = sender(url, field, extra)

    token = options.get("HARNESS_TELEGRAM_TOKEN")
    chat = options.get("HARNESS_TELEGRAM_CHAT")
    if token and chat:
        channels["telegram"] = sender(f"https://api.telegram.org/bot{token}/sendMessage", "text", {"chat_id": chat})

    def email(text: str):
        message = EmailMessage()
        message["From"] = options["HARNESS_EMAIL_FROM"]
        message["To"] = options["HARNESS_EMAIL_TO"]
        message["Subject"] = "Agent Harness activity"
        message.set_content(text)
        with smtplib.SMTP_SSL(options["HARNESS_SMTP_HOST"], int(options.get("HARNESS_SMTP_PORT") or 465),
                              timeout=5, context=ssl.create_default_context()) as smtp:
            if user := options.get("HARNESS_SMTP_USER"):
                smtp.login(user, options["HARNESS_SMTP_PASSWORD"])
            smtp.send_message(message)

    if all(options.get(key) for key in ("HARNESS_SMTP_HOST", "HARNESS_EMAIL_FROM", "HARNESS_EMAIL_TO")):
        channels["email"] = email
    return channels


class Notifications:
    def __init__(self, db: Database, scope: tuple[str, str], channels: dict[str, Callable[[str], None]]):
        self.db, self.scope, self.channels = db, scope, channels

    def list_after(self, after: int):
        with self.db.connection() as conn:
            rows = conn.execute(
                """SELECT id,run_id,state,created_at,read_at,delivery FROM notifications
                   WHERE user_id=? AND workspace_id=? AND id>? ORDER BY id LIMIT 100""",
                (*self.scope, after),
            )
            return [{**dict(row), "delivery": json.loads(row["delivery"] or "{}")} for row in rows]

    def mark_read(self, event_id: int):
        with self.db.connection() as conn:
            if not conn.execute(
                """UPDATE notifications SET read_at=COALESCE(read_at,CURRENT_TIMESTAMP)
                   WHERE user_id=? AND workspace_id=? AND id=?""", (*self.scope, event_id),
            ).rowcount:
                raise JobMissing("notification")

    def deliver(self):
        for _ in range(16):
            with self.db.connection() as conn:
                # Claim before sending. An interrupted delivery stays unknown to prevent duplicate messages.
                row = conn.execute(
                    """UPDATE notifications SET delivery=? WHERE id=(
                       SELECT id FROM notifications WHERE user_id=? AND workspace_id=? AND delivery IS NULL
                       ORDER BY id LIMIT 1) RETURNING id,run_id,state""",
                    (json.dumps(dict.fromkeys(self.channels, "unknown")), *self.scope),
                ).fetchone()
            if not row:
                break
            status = {}
            text = f"Agent Harness run {row['run_id']} is {row['state']}."
            for name, send in self.channels.items():
                try:
                    send(text)
                    status[name] = "sent"
                except Exception:
                    # Provider exceptions may contain credential-bearing URLs.
                    logging.getLogger(__name__).warning("Notification delivery failed for %s", name)
                    status[name] = "failed"
            with self.db.connection() as conn:
                conn.execute("UPDATE notifications SET delivery=? WHERE user_id=? AND workspace_id=? AND id=?",
                             (json.dumps(status), *self.scope, row["id"]))
