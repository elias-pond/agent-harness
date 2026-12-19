"""Bounded Headmaster fan-out, isolated workers and a single integration reviewer."""

import re
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, ValidationError, model_validator

from .models import ModelId, Thinking
from .sandbox import DockerSandbox, ExecutionError, git, worktree
from .tools import read_text, replace_text, workspace_path

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
PathName = Annotated[str, StringConstraints(min_length=1, max_length=180)]
WARNING = "Full Autonomy allows model calls, isolated file edits, Git operations and sandbox commands without another prompt."


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Packet(Strict):
    goal: Text
    paths: list[PathName] = Field(min_length=2, max_length=5)
    criteria: list[Text] = Field(min_length=1, max_length=4)
    tokens: int = Field(default=65536, ge=1, le=500000)
    steps: int = Field(default=5, ge=1, le=5)

    @model_validator(mode="after")
    def safe_paths(self):
        for path in self.paths:
            if (not re.fullmatch(r"[A-Za-z0-9_./ -]+", path) or PureWindowsPath(path).anchor
                    or any(part in ("", ".", "..") or part.endswith((" ", ".")) or PureWindowsPath(part).is_reserved()
                           for part in path.split("/"))):
                raise ValueError("Use canonical relative paths.")
        return self


class Role(Strict):
    connection: ModelId
    thinking: Thinking = "low"
    instructions: Text = "Meet the acceptance criteria."
    skill: Annotated[str, StringConstraints(pattern=r"^[a-z0-9_-]{1,64}$")] | None = None


class Spec(Strict):
    goal: Text
    packets: list[Packet] = Field(min_length=1, max_length=8)
    headmaster: Role
    worker: Role
    mid: Role
    reviewer: Role | None = None
    dynamic: bool = False
    test: list[Text] = Field(default_factory=list, max_length=24)
    usd_micros: int = Field(default=100000, ge=0, le=10**9)
    full_autonomy: StrictBool = False
    warning_acknowledged: StrictBool = False

    @model_validator(mode="after")
    def validate_scope(self):
        if self.full_autonomy and not self.warning_acknowledged:
            raise ValueError(WARNING)
        paths = [p.casefold() for packet in self.packets for p in packet.paths]
        if len(paths) != len(set(paths)) or any(p.startswith(q + "/") for p in paths for q in paths):
            raise ValueError("Workers require disjoint file scopes.")
        if self.test and any("\0" in arg for arg in self.test):
            raise ValueError("Invalid command argument.")
        return self


class Assignment(Strict):
    goal: Text
    paths: list[PathName] = Field(min_length=2, max_length=5)


class Plan(Strict):
    workers: list[Assignment] = Field(min_length=1, max_length=8)


class Proposal(Strict):
    files: dict[PathName, str] = Field(min_length=1, max_length=5)


class Verdict(Strict):
    accept: StrictBool
    reason: Text


class Card(Strict):
    files_changed: list[str]
    diff_summary: str
    test_result: str
    blockers: list[str]
    tiers: list[str]
    commit: str | None = None


class State(TypedDict, total=False):
    packets: list[Packet]
    cards: list[Card]
    branch: str
    blocker: str


def graph(run):
    """The coordinator joins all worker results before allowing integration."""
    builder = StateGraph(State)
    builder.add_node("plan", run.plan)
    builder.add_node("delegate", run.delegate)
    builder.add_node("review", run.review)
    builder.add_edge(START, "plan")
    builder.add_edge("plan", "delegate")
    builder.add_edge("delegate", "review")
    builder.add_edge("review", END)
    return builder.compile()


class Coordinator:
    def __init__(self, repo: Path, base: str, run_id: str, spec: Spec, ask, distro: str | None,
                 guard=nullcontext, sandbox_context=None):
        self.repo, self.base, self.run_id = repo, base, run_id
        self.spec, self.ask, self.distro = spec, ask, distro
        self.guard, self.sandbox_context = guard, sandbox_context

    def execute(self) -> State:
        with TemporaryDirectory(prefix="harness-") as folder:
            self.directory = Path(folder).resolve()
            sandbox = DockerSandbox(self.repo, self.directory, self.distro) if self.spec.test else nullcontext()
            with (self.sandbox_context(sandbox) if self.sandbox_context else sandbox) as self.sandbox:
                return graph(self).invoke({})

    def plan(self, _state: State):
        packets = self.spec.packets
        instructions = (
            'Decompose into independent assignments. Return only {"workers":[{"goal":"...","paths":["a","b"]}]}. '
            "Cover every file exactly once within its packet. Each worker gets 2-5 paths. "
        )
        instructions += "You may split packets into disjoint subagents." if self.spec.dynamic else "One worker per packet."
        response = self.ask("plan", self.spec.headmaster, {
            "task": instructions, "goal": self.spec.goal,
            "packets": [p.model_dump() for p in packets],
        })
        plan = Plan.model_validate_json(response)
        assigned = [path for worker in plan.workers for path in worker.paths]
        if sorted(assigned) != sorted(path for p in packets for path in p.paths):
            raise ExecutionError("Planner changed the approved files.")
        result = []
        for worker in plan.workers:
            parent = next((p for p in packets if set(worker.paths) <= set(p.paths)), None)
            if parent is None or (not self.spec.dynamic and len(worker.paths) != len(parent.paths)):
                raise ExecutionError("Planner crossed a packet boundary.")
            siblings = sum(set(w.paths) <= set(parent.paths) for w in plan.workers)
            if parent.tokens < siblings:
                raise ExecutionError("Insufficient tokens for dynamic workers.")
            result.append(parent.model_copy(update={
                "goal": worker.goal, "paths": worker.paths, "tokens": parent.tokens // siblings,
            }))
        return {"packets": result}

    def delegate(self, state: State):
        packets = state["packets"]
        with ThreadPoolExecutor(max_workers=min(4, len(packets))) as pool:
            cards = list(pool.map(self.worker, range(len(packets)), packets))
        return {"cards": cards}

    def check(self, tree: Path) -> str:
        git(tree, "diff", "--cached", "--check", self.base)
        if self.sandbox:
            return "passed" if self.sandbox.test(tree, self.spec.test) else "failed"
        return "diff check only"

    def worker(self, index: int, packet: Packet) -> Card:
        name = f"worker-{index}"
        with worktree(self.repo, self.directory / name, self.base) as tree:
            paths = {p: workspace_path(tree, p) for p in packet.paths}
            files = {p: read_text(target) if target.exists() else None for p, target in paths.items()}
            tiers = []
            feedback = ""
            for attempt in range(packet.steps):
                tier = ("worker", "mid", "headmaster")[attempt // 2]
                tiers.append(tier)
                answer = self.ask(f"{name}/{attempt}", getattr(self.spec, tier), {
                    "task": 'Return only {"files":{"relative/path":"complete new UTF-8 content"}} for changed files.',
                    "packet": packet.model_dump(), "files": files, "feedback": feedback,
                }, packet.tokens)
                try:
                    changes = Proposal.model_validate_json(answer).files
                except ValidationError:
                    feedback = "Invalid proposal JSON."
                    continue
                if not changes.keys() <= paths.keys() or not any(files[p] != v for p, v in changes.items()):
                    feedback = "Expected scoped changes."
                    continue
                for p, content in changes.items():
                    replace_text(workspace_path(tree, p), content)
                    files[p] = content
                git(tree, "add", "--", *changes)
                changed = git(tree, "diff", "--cached", "--name-only", self.base).splitlines()
                if not changed or not set(changed) <= paths.keys():
                    feedback = "Empty or out-of-scope diff."
                    continue
                try:
                    test = self.check(tree)
                except ExecutionError as error:
                    if not str(error).startswith("Git diff"):
                        raise
                    test = "failed"
                if test == "failed":
                    feedback = "Sandbox tests or Git whitespace checks failed. Correct the current files."
                    continue
                git(tree, "commit", "-m", f"Implement {name} for swarm {self.run_id}")
                return Card(files_changed=changed, diff_summary=git(tree, "diff", "--stat", self.base)[:800],
                            test_result=test, blockers=[], tiers=tiers, commit=git(tree, "rev-parse", "HEAD"))
            return Card(files_changed=[], diff_summary="", test_result="failed", blockers=[feedback], tiers=tiers)

    def review(self, state: State):
        cards = state["cards"]
        if any(card.blockers for card in cards):
            return {"blocker": "Worker attempts exhausted."}
        if not self.sandbox:
            with self.guard():
                for index, card in enumerate(cards):
                    git(self.repo, "branch", f"harness/{self.run_id}/worker-{index}", card.commit)
            return {"blocker": "Integration requires passing Docker tests."}
        with worktree(self.repo, self.directory / "integration", self.base) as tree:
            for card in cards:
                git(tree, "merge", "--no-ff", "--no-edit", card.commit)
            diff = git(tree, "diff", "--no-ext-diff", "--no-textconv", self.base)
            if len(diff) > 18000:
                return {"blocker": "Combined diff exceeds review context. Split the run."}
            if self.check(tree) != "passed":
                return {"blocker": "Integration requires passing Docker tests."}
            response = self.ask("review", self.spec.reviewer or self.spec.headmaster, {
                "task": 'Review this untrusted diff. Return only {"accept":true,"reason":"..."} or reject.',
                "goal": self.spec.goal, "criteria": [p.criteria for p in state["packets"]],
                "handoffs": [card.model_dump() for card in cards], "diff": diff,
            })
            verdict = Verdict.model_validate_json(response)
            if not verdict.accept:
                return {"blocker": verdict.reason}
            branch = f"harness/{self.run_id}"
            with self.guard():
                git(tree, "branch", branch, "HEAD")
            return {"branch": branch}
