"""Short-lived project sandboxes. Only reviewed worktree snapshots are mounted."""

import hashlib
import os
import shutil
import subprocess
from contextlib import contextmanager
from pathlib import Path


class ExecutionError(RuntimeError):
    pass


def git(repo: Path, *args: str) -> str:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_LITERAL_PATHSPECS": "1"}
    command = ["git", "-c", "core.hooksPath=" + os.devnull, "-c", "commit.gpgSign=false",
               "-c", "core.fsmonitor=false", *args]
    result = subprocess.run(command, cwd=repo, capture_output=True, timeout=60, env=env)
    if result.returncode:
        raise ExecutionError(f"Git {args[0]} failed. Check the repository and Git identity.")
    return result.stdout.decode("utf-8").strip()


@contextmanager
def worktree(repo: Path, path: Path, base: str):
    """Detach from a pinned revision so cleanup only touches this temporary checkout."""
    git(repo, "worktree", "add", "--detach", str(path), base)
    try:
        yield path
    finally:
        git(repo, "worktree", "remove", "--force", str(path))


class DockerSandbox:
    def __init__(self, repo: Path, directory: Path, distro: str | None = None):
        self.directory = directory.resolve()
        self.name = "harness-" + hashlib.sha256(str(repo.resolve()).encode()).hexdigest()[:16]
        # --exec bypasses shell parsing of Windows paths and user-approved argv.
        self.prefix = ["wsl.exe", "-d", distro, "--exec"] if distro else []
        self.command = [*self.prefix, "docker"]
        self.container = None

    def __enter__(self):
        if not shutil.which(self.command[0]):
            raise ExecutionError("Docker unavailable. Configure Docker Desktop or HARNESS_DOCKER_WSL.")
        source = str(self.directory)
        if self.prefix:
            source = subprocess.check_output(
                [*self.prefix, "wslpath", "-a", self.directory.as_posix()], text=True, timeout=30,
            ).strip()
        if "," in source:
            raise ExecutionError("Docker bind paths must exclude commas.")
        result = subprocess.run([
            *self.command, "run", "--detach", "--rm", "--init", "--pull=never", "--name", self.name,
            "--network=none", "--read-only", "--user=10001:10001", "--cpus=1", "--memory=512m",
            "--pids-limit=128", "--cap-drop=ALL", "--security-opt=no-new-privileges",
            "--tmpfs=/tmp:size=128m", "--mount", f"type=bind,source={source},target=/work,readonly",
            "agent-harness-sandbox:local",
        ], capture_output=True, text=True, timeout=60)
        if result.returncode:
            raise ExecutionError("Docker launch failed. Check the sandbox image, daemon and project container.")
        self.container = result.stdout.strip()
        return self

    def test(self, tree: Path, argv: list[str]) -> bool:
        # The Linux timeout also kills the test if the Windows client disconnects.
        location = "/work/" + tree.resolve().relative_to(self.directory).as_posix()
        container = self.container
        if not container:
            raise ExecutionError("Docker sandbox stopped.")
        result = subprocess.run([
            *self.command, "exec", "--workdir", location, container,
            "timeout", "-k", "2", "--", "45", *argv,
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
        if result.returncode in (125, 126, 127):
            raise ExecutionError("Docker test command unavailable.")
        return result.returncode == 0

    def __exit__(self, *exc):
        self.stop()

    def stop(self):
        if self.container:
            subprocess.run([*self.command, "rm", "--force", self.container],
                           check=True, timeout=30, capture_output=True)
            self.container = None
