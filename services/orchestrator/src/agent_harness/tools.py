import os
import subprocess
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from tempfile import NamedTemporaryFile, TemporaryFile
from threading import Lock

from langchain_core.tools import StructuredTool, ToolException

MAX_FILE_BYTES = 65_536
MAX_COMMAND_OUTPUT = 16_384
PRIVATE_NAMES = {
    ".git", ".env", ".agent-harness", ".azure", ".aws", ".ssh", ".tailscale",
    ".venv", "secrets", "credentials.json", "secrets.json",
}
PRIVATE_SUFFIXES = (".jsonl", ".sqlite", ".sqlite3", ".db", ".key", ".pem", ".pfx", ".p12")
FILE_LOCK = Lock()


def workspace_path(root: Path, path: str) -> Path:
    """Apply the same path rules on Windows and Linux, including resolved links."""
    requested = PureWindowsPath(path)
    if requested.anchor or not requested.parts or any(
        part == ".." or ":" in part or part.endswith((".", " "))
        for part in requested.parts
    ) or requested.is_reserved():
        raise ToolException("Use a workspace-relative file path.")
    candidate = root.joinpath(*requested.parts)
    resolved = candidate.resolve()
    if not resolved.is_relative_to(root):
        raise ToolException("Path escapes the workspace.")
    for part in [*requested.parts, *resolved.relative_to(root).parts]:
        name = part.casefold()
        if (
            name in PRIVATE_NAMES or name.startswith(".env.")
            or name.endswith(PRIVATE_SUFFIXES)
            or any(f"{suffix}-" in name for suffix in (".sqlite", ".sqlite3", ".db"))
        ):
            raise ToolException("Path is reserved for local state or credentials.")
    if candidate != resolved or (resolved.is_file() and resolved.stat().st_nlink > 1):
        raise ToolException("Linked files are outside the tool scope.")
    return resolved


def read_text(path: Path) -> str:
    with path.open("rb") as original:
        content = original.read(MAX_FILE_BYTES + 1)
    if len(content) > MAX_FILE_BYTES:
        raise ToolException("File exceeds the tool size limit.")
    return content.decode("utf-8")


def replace_text(path: Path, text: str) -> None:
    content = text.encode("utf-8")
    if len(content) > MAX_FILE_BYTES:
        raise ToolException("Content exceeds the tool size limit.")
    path.parent.mkdir(parents=True, exist_ok=True)
    # Close the temporary handle before replacing the target on Windows.
    with NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
        temporary_path = Path(temporary.name)
    try:
        temporary_path.write_bytes(content)
        if path.exists():
            temporary_path.chmod(path.stat().st_mode)
        temporary_path.replace(path)
    finally:
        temporary_path.unlink(missing_ok=True)


@dataclass(frozen=True)
class ToolPolicy:
    root: Path
    file_paths: frozenset[str]
    approved_commands: frozenset[tuple[str, ...]] = frozenset()


def core_tools(policy: ToolPolicy) -> list[StructuredTool]:
    root = policy.root.resolve()
    allowed = frozenset(workspace_path(root, path) for path in policy.file_paths)

    def scoped(path: str) -> Path:
        checked = workspace_path(root, path)
        if checked not in allowed:
            raise ToolException("File is outside the task scope.")
        return checked

    def read(path: str) -> str:
        """Read an allowed UTF-8 file."""
        try:
            return read_text(scoped(path))
        except (OSError, UnicodeError) as exc:
            raise ToolException("Could not read the file as UTF-8.") from exc

    def write(path: str, content: str) -> str:
        """Create or replace an allowed UTF-8 file."""
        try:
            with FILE_LOCK:
                replace_text(scoped(path), content)
        except (OSError, UnicodeError) as exc:
            raise ToolException("Could not write the file.") from exc
        return "Written."

    def edit(path: str, old: str, new: str) -> str:
        """Replace one unique, exact text match in an allowed file."""
        try:
            with FILE_LOCK:
                target = scoped(path)
                text = read_text(target)
                if not old or text.count(old) != 1:
                    raise ToolException("Expected one exact match.")
                replace_text(target, text.replace(old, new, 1))
        except (OSError, UnicodeError) as exc:
            raise ToolException("Could not edit the file.") from exc
        return "Edited."

    def bash(argv: list[str]) -> dict[str, str | int]:
        """Run host-approved arguments in the workspace."""
        if not argv or tuple(argv) not in policy.approved_commands:
            raise ToolException("Host approval required.")
        env_keys = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LANG")
        env = {key: os.environ[key] for key in env_keys if key in os.environ}
        try:
            with TemporaryFile() as output:
                result = subprocess.run(
                    argv, cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=output,
                    stderr=subprocess.STDOUT, timeout=30, shell=False,
                )
                output.seek(0)
                data = output.read(MAX_COMMAND_OUTPUT + 1)
        except subprocess.TimeoutExpired as exc:
            raise ToolException("Approved command reached its time limit.") from exc
        except OSError as exc:
            raise ToolException("Could not start the approved command.") from exc
        text = data[:MAX_COMMAND_OUTPUT].decode("utf-8", errors="replace")
        if len(data) > MAX_COMMAND_OUTPUT:
            text += "\n[output truncated]"
        return {"exit_code": result.returncode, "output": text}

    return [
        StructuredTool.from_function(tool, handle_tool_error=True)
        for tool in (read, write, edit, bash)
    ]
