import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values


@dataclass(frozen=True)
class Settings:
    workspace_root: Path
    data_dir: Path

    @classmethod
    def from_root(cls, root: Path) -> "Settings":
        """Resolve local paths from the launch directory, with environment overrides."""
        file_values = dotenv_values(root / ".env", interpolate=False)
        workspace = os.getenv("HARNESS_WORKSPACE_ROOT") or file_values.get("HARNESS_WORKSPACE_ROOT")
        data = os.getenv("HARNESS_DATA_DIR") or file_values.get("HARNESS_DATA_DIR")
        return cls((root / (workspace or ".")).resolve(), (root / (data or ".agent-harness")).resolve())
