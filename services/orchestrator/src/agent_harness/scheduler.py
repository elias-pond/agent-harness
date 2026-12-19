"""Workspace-scoped UTC timers and idempotent webhook deliveries."""

import json
import time
from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from croniter import croniter
from filelock import Timeout
from pydantic import Field, model_validator

from .inference import JobConflict, JobMissing
from .swarm import Spec, Strict
from .swarm_api import Swarms


class Rule(Strict):
    kind: Literal["heartbeat", "cron", "webhook"]
    spec: Spec
    seconds: int | None = Field(default=None, ge=5, le=31536000)
    cron: str | None = Field(default=None, max_length=128)

    @model_validator(mode="after")
    def validate_rule(self):
        if self.spec.full_autonomy:
            raise ValueError("Each scheduled run requires its own approval.")
        if (self.kind == "heartbeat") != (self.seconds is not None):
            raise ValueError("Only heartbeat schedules require seconds.")
        if (self.kind == "cron") != (self.cron is not None):
            raise ValueError("Only cron schedules require a cron expression.")
        if self.cron is not None:
            if len(self.cron.split()) != 5 or not croniter.is_valid(self.cron):
                raise ValueError("Expected a five-field UTC cron expression.")
            try:
                self.next_after(int(time.time()))
            except (ValueError, OverflowError) as error:
                raise ValueError("Cron expression has no reachable date.") from error
        return self

    def next_after(self, now: int) -> int | None:
        if self.seconds:
            return now + self.seconds
        if self.cron:
            return int(croniter(self.cron, datetime.fromtimestamp(now, UTC)).get_next(float))
        return None


class Scheduler:
    def __init__(self, swarms: Swarms):
        self.swarms = swarms
        self.db, self.scope = swarms.db, swarms.scope

    def mode(self, enabled: bool | None = None) -> dict:
        with self.db.connection() as conn:
            if enabled is not None:
                conn.execute(
                    """INSERT INTO persistent_mode(user_id,workspace_id,enabled) VALUES (?,?,?)
                       ON CONFLICT(user_id,workspace_id) DO UPDATE SET enabled=excluded.enabled""",
                    (*self.scope, enabled),
                )
            row = conn.execute("SELECT * FROM persistent_mode WHERE user_id=? AND workspace_id=?", self.scope).fetchone()
        return {"enabled": bool(row and row["enabled"]), "heartbeat_at": row["heartbeat_at"] if row else None}

    def add(self, rule: Rule) -> str:
        self.swarms.prepare(rule.spec)
        schedule_id = uuid4().hex
        with self.db.connection() as conn:
            conn.execute(
                "INSERT INTO schedules(user_id,workspace_id,id,trigger_kind) VALUES (?,?,?,?)",
                (*self.scope, schedule_id, rule.kind),
            )
            conn.execute("INSERT INTO schedule_rules VALUES (?,?,?,?,?)",
                         (*self.scope, schedule_id, rule.model_dump_json(), rule.next_after(int(time.time()))))
        return schedule_id

    def schedules(self):
        with self.db.connection() as conn:
            rows = conn.execute(
                """SELECT id,enabled,next_at,definition FROM schedules JOIN schedule_rules USING(user_id,workspace_id,id)
                   WHERE user_id=? AND workspace_id=? ORDER BY created_at,id""", self.scope,
            )
            return [{"id": row["id"], "enabled": bool(row["enabled"]), "next_at": row["next_at"],
                     "rule": json.loads(row["definition"])} for row in rows]

    def enable(self, schedule_id: str, enabled: bool):
        with self.db.connection() as conn:
            updated = conn.execute("UPDATE schedules SET enabled=? WHERE user_id=? AND workspace_id=? AND id=?",
                                   (enabled, *self.scope, schedule_id))
            if not updated.rowcount:
                raise JobMissing("schedule")

    def fire(self, schedule_id: str, now: int, event_id: str | None = None):
        """Commit the approval, event receipt and next deadline together, even across competing polls."""
        key = (*self.scope, schedule_id)
        with self.db.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                """SELECT definition,next_at FROM schedules JOIN schedule_rules USING(user_id,workspace_id,id)
                   JOIN persistent_mode p USING(user_id,workspace_id)
                   WHERE user_id=? AND workspace_id=? AND id=? AND schedules.enabled=1 AND p.enabled=1""", key,
            ).fetchone()
            if not row:
                if event_id is None:
                    return None
                raise JobConflict("Schedule or persistent mode is disabled.")
            rule = Rule.model_validate_json(row["definition"])
            if (rule.kind == "webhook") != (event_id is not None):
                raise JobConflict("Incorrect trigger type.")
            if event_id is None:
                if row["next_at"] > now:
                    return None
                event_id = str(row["next_at"])
                # Coalesce missed intervals and avoid a backlog of identical approvals.
                conn.execute("UPDATE schedule_rules SET next_at=? WHERE user_id=? AND workspace_id=? AND id=?",
                             (rule.next_after(now), *key))
                active = conn.execute(
                    """SELECT 1 FROM scheduled_runs s JOIN swarm_runs r USING(user_id,workspace_id)
                       WHERE r.id=s.run_id AND user_id=? AND workspace_id=? AND schedule_id=?
                       AND state IN ('pending','ready','running','paused','interrupted')""", key,
                ).fetchone()
                if active:
                    return None
            receipt = conn.execute(
                """SELECT run_id FROM scheduled_runs WHERE user_id=? AND workspace_id=?
                   AND schedule_id=? AND event_id=?""", (*key, event_id),
            ).fetchone()
            if receipt:
                return receipt["run_id"]
            action = self.swarms.prepare(rule.spec)
            action["schedule_id"] = schedule_id
            run_id = self.swarms.insert_run(conn, rule.spec, action)
            conn.execute("INSERT INTO scheduled_runs VALUES (?,?,?,?,?)", (*key, event_id, run_id))
            return run_id

    def reconcile(self):
        """An abandoned run may already have committed or spent money. Require inspection."""
        with self.db.connection() as conn:
            rows = conn.execute("SELECT id FROM swarm_runs WHERE user_id=? AND workspace_id=? AND state='running'",
                                self.scope).fetchall()
        for row in rows:
            try:
                with self.swarms.execution_lock(row["id"]), self.db.connection() as conn:
                    conn.execute(
                        """UPDATE swarm_runs SET state='interrupted', result=?
                           WHERE user_id=? AND workspace_id=? AND id=? AND state='running'""",
                        (json.dumps({"blocker": "Inspect branch and inference jobs before resubmitting."}),
                         *self.scope, row["id"]),
                    )
            except Timeout:
                continue

    def tick(self):
        now = int(time.time())
        with self.db.connection() as conn:
            if not conn.execute(
                "UPDATE persistent_mode SET heartbeat_at=? WHERE user_id=? AND workspace_id=? AND enabled=1",
                (now, *self.scope),
            ).rowcount:
                return
            due = conn.execute(
                """SELECT id FROM schedule_rules JOIN schedules USING(user_id,workspace_id,id)
                   WHERE user_id=? AND workspace_id=? AND enabled=1 AND next_at<=? ORDER BY next_at LIMIT 32""",
                (*self.scope, now),
            ).fetchall()
        for row in due:
            try:
                self.fire(row["id"], now)
            except JobConflict:
                self.enable(row["id"], False)

    def dispatch(self):
        with self.db.connection() as conn:
            row = conn.execute(
                """SELECT r.id FROM scheduled_runs s JOIN swarm_runs r USING(user_id,workspace_id)
                   JOIN persistent_mode p USING(user_id,workspace_id)
                   JOIN schedules t ON t.user_id=s.user_id AND t.workspace_id=s.workspace_id AND t.id=s.schedule_id
                   WHERE s.user_id=? AND s.workspace_id=? AND r.id=s.run_id AND p.enabled=1 AND t.enabled=1
                   AND (r.state='ready' OR (r.state='paused' AND NOT EXISTS (
                       SELECT 1 FROM swarm_steps x JOIN inference_jobs j USING(user_id,workspace_id)
                       WHERE x.run_id=r.id AND x.user_id=r.user_id AND x.workspace_id=r.workspace_id
                       AND j.id=x.job_id AND j.state<>'completed')))
                   ORDER BY s.rowid LIMIT 1""", self.scope,
            ).fetchone()
        if row:
            self.swarms.execute(row["id"], scheduled=True)
