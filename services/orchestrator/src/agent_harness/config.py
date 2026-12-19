import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import dotenv_values

OPTIONS = (
    "HARNESS_WEBHOOK_TOKEN", "HARNESS_MCP_FILE", "HARNESS_SKILLS_DIR",
    "HARNESS_DISCORD_URL", "HARNESS_SLACK_URL", "HARNESS_NOTIFY_URL",
    "HARNESS_TELEGRAM_TOKEN", "HARNESS_TELEGRAM_CHAT",
    "HARNESS_SMTP_HOST", "HARNESS_SMTP_PORT", "HARNESS_SMTP_USER", "HARNESS_SMTP_PASSWORD",
    "HARNESS_EMAIL_FROM", "HARNESS_EMAIL_TO",
    "HARNESS_DOCKER_WSL", "HARNESS_DESKTOP_DIST", "HARNESS_PREVIEW_DIR",
    "HARNESS_BIND_HOST", "HARNESS_API_TOKEN", "HARNESS_ALLOWED_HOSTS",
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
        options["HARNESS_SKILLS_DIR"] = str((root / (options["HARNESS_SKILLS_DIR"] or "skills")).resolve())
        if options["HARNESS_MCP_FILE"]:
            options["HARNESS_MCP_FILE"] = str((root / options["HARNESS_MCP_FILE"]).resolve())
        for key in ("HARNESS_DESKTOP_DIST", "HARNESS_PREVIEW_DIR"):
            if options[key]:
                options[key] = str((root / options[key]).resolve())
        workspace = options.get("HARNESS_WORKSPACE_ROOT") or "."
        data = options.get("HARNESS_DATA_DIR") or ".agent-harness"
        models_file = options.get("HARNESS_MODELS_FILE")
        if models_file:
            options["HARNESS_MODELS_FILE"] = str((root / models_file).resolve())
        return cls((root / workspace).resolve(), (root / data).resolve(), options)
