import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import dotenv_values

OPTIONS = (
    "HARNESS_DOCKER_WSL",
    "HARNESS_WORKSPACE_ROOT", "HARNESS_DATA_DIR", "HARNESS_MODELS_FILE", "HARNESS_CREDENTIAL_KEY",
    "HARNESS_CHATGPT_OAUTH_CLIENT_ID", "HARNESS_CHATGPT_OAUTH_REDIRECT_URI", "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY", "OLLAMA_BASE_URL", "OLLAMA_MODEL",
)


@dataclass(frozen=True)
class Settings:
    workspace_root: Path
    data_dir: Path
    options: dict[str, str | None] = field(default_factory=dict, repr=False, compare=False)

    @classmethod
    def from_root(cls, root: Path) -> "Settings":
        """Resolve local paths from the launch directory, with environment overrides."""
        file_values = dotenv_values(root / ".env", interpolate=False)
        options = {key: os.getenv(key, file_values.get(key)) for key in OPTIONS}
        workspace = options.get("HARNESS_WORKSPACE_ROOT") or "."
        data = options.get("HARNESS_DATA_DIR") or ".agent-harness"
        models_file = options.get("HARNESS_MODELS_FILE")
        if models_file:
            options["HARNESS_MODELS_FILE"] = str((root / models_file).resolve())
        return cls((root / workspace).resolve(), (root / data).resolve(), options)
