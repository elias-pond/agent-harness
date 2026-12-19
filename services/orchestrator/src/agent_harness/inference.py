import json
import sqlite3
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

from pydantic import BaseModel, Field

from .db import Database
from .models import Budget, Completion, Generation, Model
from .oauth import ChatGPTLogin
from .providers import ProviderClient, ProviderFailure

MAX_ATTEMPTS = 4
STALE_CALL_SECONDS = 900


class JobMissing(LookupError):
    """The job, task, or agent is outside the current scope."""


class JobConflict(ValueError):
    """The requested transition is unavailable."""


class JobView(BaseModel):
    id: str
    task_id: str
    connection: str
    state: str
    reason: str | None
    attempts: int
    retry_at: int | None
    completion: Completion | None = None
    alternatives: list[str] = Field(default_factory=list)


@dataclass(frozen=True)
class Claim:
    job_id: str
    task_id: str
    agent_id: str
    name: str
    model: Model
    request: Generation
    output_limit: int
    reserved_tokens: int
    reserved_cost: int | None
    attempt: int


class Inference:
    def __init__(self, db: Database, scope: tuple[str, str], models: dict[str, Model],
                 providers: ProviderClient, login: ChatGPTLogin):
        self.db, self.scope, self.models = db, scope, models
        self.providers, self.login = providers, login

    def available(self, model: Model) -> bool:
        return self.login.connected() if model.provider == "chatgpt" else self.providers.available(model)

    def connections(self) -> list[dict]:
        return [
            {"id": name, "provider": model.provider, "model": model.model,
             "connected": self.available(model), "hard_caps_supported": model.provider != "chatgpt"}
            for name, model in self.models.items()
        ]

    def create_agent(self, name: str, budget: Budget, profile: str | None = None) -> str:
        agent_id = uuid4().hex
        with self.db.connection() as conn:
            conn.execute(
                "INSERT INTO agents (user_id, workspace_id, id, name) VALUES (?, ?, ?, ?)",
                (*self.scope, agent_id, name),
            )
            conn.execute("INSERT INTO agent_budgets VALUES (?, ?, ?, ?)", (*self.scope, agent_id, budget.model_dump_json()))
            if profile is not None:
                conn.execute("INSERT INTO agent_profiles VALUES (?, ?, ?, ?)", (*self.scope, agent_id, profile))
        return agent_id

    def create_task(self, agent_id: str, goal: str, budget: Budget) -> str:
        task_id = uuid4().hex
        with self.db.connection() as conn:
            self._lookup(conn, "agents", agent_id)
            conn.execute(
                "INSERT INTO tasks (user_id, workspace_id, id, agent_id, goal) VALUES (?, ?, ?, ?, ?)",
                (*self.scope, task_id, agent_id, goal),
            )
            conn.execute("INSERT INTO task_budgets VALUES (?, ?, ?, ?)", (*self.scope, task_id, budget.model_dump_json()))
        return task_id

    def _lookup(self, conn: sqlite3.Connection, table: str, record_id: str) -> sqlite3.Row:
        # Table names here are internal constants, and IDs are always bound parameters.
        row = conn.execute(
            f"SELECT * FROM {table} WHERE user_id=? AND workspace_id=? AND id=?",
            (*self.scope, record_id),
        ).fetchone()
        if row is None:
            raise JobMissing(table)
        return row

    def _model(self, name: str) -> Model:
        if name not in self.models:
            raise JobConflict("Unknown model connection.")
        return self.models[name]

    def create_job(self, task_id: str, name: str, request: Generation) -> str:
        self._model(name)
        job_id = uuid4().hex
        with self.db.connection() as conn:
            if not self._lookup(conn, "tasks", task_id)["agent_id"]:
                raise JobConflict("The task requires an assigned agent.")
            conn.execute(
                """INSERT INTO inference_jobs (user_id, workspace_id, id, task_id, connection, request)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (*self.scope, job_id, task_id, name, request.model_dump_json()),
            )
        return job_id

    def get(self, job_id: str) -> JobView:
        with self.db.connection() as conn:
            row = self._lookup(conn, "inference_jobs", job_id)
            task = self._lookup(conn, "tasks", row["task_id"])
            capped = any(
                b.tokens is not None or b.usd_micros is not None
                for b in (self._budget(conn, "task", task["id"]), self._budget(conn, "agent", task["agent_id"]))
            )
        alternatives = []
        if row["state"] == "paused":
            alternatives = [
                name for name, model in self.models.items()
                if name != row["connection"] and (not capped or model.provider != "chatgpt") and self.available(model)
            ]
        return JobView(
            id=row["id"], task_id=row["task_id"], connection=row["connection"], state=row["state"],
            reason=row["reason"], attempts=row["attempts"], retry_at=row["retry_at"], alternatives=alternatives,
            completion=Completion.model_validate_json(row["result"]) if row["result"] else None,
        )

    def _budget(self, conn: sqlite3.Connection, kind: str, record_id: str) -> Budget:
        row = conn.execute(
            f"SELECT budget FROM {kind}_budgets WHERE user_id=? AND workspace_id=? AND {kind}_id=?",
            (*self.scope, record_id),
        ).fetchone()
        return Budget.model_validate_json(row["budget"]) if row else Budget()

    def _remaining(self, conn: sqlite3.Connection, kind: str, record_id: str, budget: Budget) -> tuple[int | None, int | None]:
        spent = conn.execute(
            f"""SELECT COALESCE(SUM(input_tokens + output_tokens),0), COALESCE(SUM(cost_usd_micros),0),
                       COUNT(*)-COUNT(cost_usd_micros)
                FROM usage_events WHERE user_id=? AND workspace_id=? AND {kind}_id=?""",
            (*self.scope, record_id),
        ).fetchone()
        held = conn.execute(
            f"""SELECT COALESCE(SUM(j.reserved_tokens),0), COALESCE(SUM(j.reserved_cost),0), COUNT(*)-COUNT(j.reserved_cost)
                FROM inference_jobs AS j JOIN tasks AS t USING (user_id, workspace_id)
                WHERE j.task_id=t.id AND j.user_id=? AND j.workspace_id=?
                AND t.{"id" if kind == "task" else "agent_id"}=? AND j.reserved_tokens>0""",
            (*self.scope, record_id),
        ).fetchone()
        tokens = None if budget.tokens is None else budget.tokens - spent[0] - held[0]
        cost = None if budget.usd_micros is None else (-1 if spent[2] or held[2] else budget.usd_micros - spent[1] - held[1])
        return tokens, cost

    def _pause(self, conn: sqlite3.Connection, job_id: str, name: str, request: Generation, reason: str,
               attempts: int, retry_at: int | None = None) -> None:
        conn.execute(
            """UPDATE inference_jobs SET state='paused', connection=?, request=?, attempts=?, reason=?,
                                         retry_at=?, reserved_tokens=0, reserved_cost=NULL
               WHERE user_id=? AND workspace_id=? AND id=?""",
            (name, request.model_dump_json(), attempts, reason, retry_at, *self.scope, job_id),
        )

    def _claim(self, job_id: str, switch: str | None, approve: bool, now: int, scheduled: bool) -> Claim | None:
        with self.db.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = self._lookup(conn, "inference_jobs", job_id)
            if scheduled and (row["state"] != "paused" or row["retry_at"] is None or row["retry_at"] > now):
                return None
            if row["state"] in ("running", "completed", "uncertain", "cancelled"):
                raise JobConflict(f"Job is {row['state']}.")
            if switch and switch != row["connection"] and row["state"] != "paused":
                raise JobConflict("Pause the job before switching connections.")
            switched = switch is not None and switch != row["connection"]
            if row["retry_at"] is not None and now < row["retry_at"] and not switched:
                return None
            name = switch or row["connection"]
            task = self._lookup(conn, "tasks", row["task_id"])
            agent_id = task["agent_id"]
            request = Generation.model_validate_json(row["request"])
            request.approve_external = approve or (request.approve_external and not switched)
            attempts = 0 if switched else row["attempts"]
            if not switched and name not in self.models:
                self._pause(conn, job_id, name, request, "connection_unavailable", attempts)
                return None
            model = self._model(name)
            output = min(request.max_output_tokens, model.output_limit)
            reserve_tokens, reserve_cost = model.input_bound + output, model.cost(model.input_bound, output)
            reason = None
            if model.provider != "ollama" and not request.approve_external:
                reason = "external_approval_required"
            for kind, record_id in (("task", task["id"]), ("agent", agent_id)):
                budget = self._budget(conn, kind, record_id)
                if model.provider == "chatgpt" and (budget.tokens is not None or budget.usd_micros is not None):
                    reason = reason or "provider_cannot_enforce_caps"
                    continue
                tokens, cost = self._remaining(conn, kind, record_id, budget)
                if tokens is not None and tokens < reserve_tokens:
                    reason = reason or f"{kind}_token_cap"
                if cost is not None and (reserve_cost is None or cost < reserve_cost):
                    reason = reason or f"{kind}_cost_cap"
            if reason:
                self._pause(conn, job_id, name, request, reason, attempts)
                return None
            conn.execute(
                """UPDATE inference_jobs SET connection=?, request=?, state='running', attempts=?, reason=NULL,
                                             retry_at=NULL, reserved_tokens=?, reserved_cost=?, started_at=?
                   WHERE user_id=? AND workspace_id=? AND id=?""",
                (name, request.model_dump_json(), attempts + 1, reserve_tokens, reserve_cost, now, *self.scope, job_id),
            )
            return Claim(job_id, task["id"], agent_id, name, model, request, output, reserve_tokens, reserve_cost, attempts + 1)

    def _record_result(self, claim: Claim, completion: Completion | None, failure: ProviderFailure | None,
                       limits: list[dict], now: int) -> None:
        with self.db.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cancelled = self._lookup(conn, "inference_jobs", claim.job_id)["state"] == "cancelled"
            if limits:
                conn.execute(
                    """INSERT INTO provider_limits VALUES (?, ?, ?, ?, ?)
                       ON CONFLICT(user_id, workspace_id, connection) DO UPDATE SET
                           observed_at=excluded.observed_at, limits_json=excluded.limits_json""",
                    (*self.scope, claim.name, now, json.dumps(limits)),
                )
            if completion is not None:
                usage = completion.usage
                inputs, outputs, cost = usage.input_tokens, usage.output_tokens, usage.cost_usd_micros
                state, reason = "completed", None
                if claim.model.provider != "chatgpt" and (
                    inputs > claim.model.input_bound or outputs > claim.output_limit
                    or (claim.reserved_cost is not None and cost is not None and cost > claim.reserved_cost)
                ):
                    state, reason = "uncertain", "provider_exceeded_reservation"
            elif failure and failure.uncertain:
                inputs, outputs, cost = claim.model.input_bound, claim.output_limit, claim.reserved_cost
                state, reason = "uncertain", failure.reason
            else:
                assert failure is not None
                if cancelled:
                    conn.execute("""UPDATE inference_jobs SET reserved_tokens=0,reserved_cost=NULL
                                    WHERE user_id=? AND workspace_id=? AND id=?""", (*self.scope, claim.job_id))
                    return
                retry_at = None
                if failure.retryable and claim.attempt < MAX_ATTEMPTS:
                    retry_at = now + max(2 ** claim.attempt, failure.retry_after)
                self._pause(conn, claim.job_id, claim.name, claim.request, failure.reason, claim.attempt, retry_at)
                return
            conn.execute(
                """INSERT INTO usage_events
                   (user_id, workspace_id, id, task_id, agent_id, provider, model, input_tokens, output_tokens,
                    cost_usd_micros, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (*self.scope, claim.job_id, claim.task_id, claim.agent_id, claim.model.provider, claim.model.model,
                 inputs, outputs, cost, self._sql_time(now)),
            )
            conn.execute(
                """UPDATE inference_jobs SET state=?, reason=?, result=?, reserved_tokens=0, reserved_cost=NULL
                   WHERE user_id=? AND workspace_id=? AND id=?""",
                ("cancelled" if cancelled else state, "panic" if cancelled else reason,
                 completion.model_dump_json() if completion and not cancelled else None, *self.scope, claim.job_id),
            )

    def run(self, job_id: str, switch: str | None = None, approve: bool = False, *, scheduled: bool = False) -> JobView:
        claim = self._claim(job_id, switch, approve, int(time.time()), scheduled)
        if claim:
            try:
                token = self.login.access_token() if claim.model.provider == "chatgpt" else None
                completion, limits = self.providers.generate(claim.model, claim.request, claim.output_limit, int(time.time()), token)
            except ProviderFailure as failure:
                self._record_result(claim, None, failure, failure.limits, int(time.time()))
            else:
                self._record_result(claim, completion, None, limits, int(time.time()))
        return self.get(job_id)

    def run_due(self) -> None:
        with self.db.connection() as conn:
            now = int(time.time())
            # A process may die after dispatch. Keep its reservation until a result is reconciled.
            stale = conn.execute(
                """SELECT 1 FROM inference_jobs
                   WHERE user_id=? AND workspace_id=? AND state='running' AND started_at<=? LIMIT 1""",
                (*self.scope, now - STALE_CALL_SECONDS),
            ).fetchone()
            if stale:
                conn.execute(
                    """UPDATE inference_jobs SET state='uncertain', reason='interrupted_dispatch'
                       WHERE user_id=? AND workspace_id=? AND state='running' AND started_at<=?""",
                    (*self.scope, now - STALE_CALL_SECONDS),
                )
            rows = conn.execute(
                """SELECT id FROM inference_jobs WHERE user_id=? AND workspace_id=? AND state='paused'
                   AND retry_at<=? ORDER BY retry_at LIMIT 4""",
                (*self.scope, now),
            ).fetchall()
        for row in rows:
            try:
                self.run(row["id"], scheduled=True)
            except JobConflict:
                pass

    @staticmethod
    def _sql_time(now: int) -> str:
        return datetime.fromtimestamp(now, UTC).strftime("%Y-%m-%d %H:%M:%S")

    def usage(self, name: str, refresh: bool = False) -> dict:
        model = self._model(name)
        now = int(time.time())
        windows = []
        with self.db.connection() as conn:
            for window, seconds, limit in (("5h", 18_000, model.gauge_5h_tokens), ("7d", 604_800, model.gauge_7d_tokens)):
                row = conn.execute(
                    """SELECT COUNT(*) AS requests, COALESCE(SUM(input_tokens + output_tokens),0) AS used_tokens,
                              SUM(cost_usd_micros) AS cost_usd_micros, COUNT(*)-COUNT(cost_usd_micros) AS unknown_cost
                       FROM usage_events WHERE user_id=? AND workspace_id=? AND provider=? AND model=?
                       AND created_at>=? AND created_at<=?""",
                    (*self.scope, model.provider, model.model, self._sql_time(now - seconds), self._sql_time(now)),
                ).fetchone()
                estimate = dict(row)
                estimate["cost_usd_micros"] = None if estimate.pop("unknown_cost") else (estimate["cost_usd_micros"] or 0)
                windows.append({"source": "local estimate", "window": window, "limit_tokens": limit, **estimate})
            row = conn.execute(
                "SELECT observed_at, limits_json FROM provider_limits WHERE user_id=? AND workspace_id=? AND connection=?",
                (*self.scope, name),
            ).fetchone()
        live_week = self.providers.weekly_openrouter() if refresh and model.provider == "openrouter" else None
        return {
            "windows": windows, "provider_week": live_week,
            "observed_at": row["observed_at"] if row else None,
            "provider_rate_limits": json.loads(row["limits_json"]) if row else [],
        }
