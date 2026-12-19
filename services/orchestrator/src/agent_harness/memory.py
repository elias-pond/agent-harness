import re
from dataclasses import dataclass
from pathlib import Path

from langchain_core.tools import StructuredTool

from .db import Database
from .tools import workspace_path

NOTES_BYTES = 4_096


@dataclass(frozen=True)
class Memory:
    db: Database
    root: Path
    user_id: str
    workspace_id: str

    def remember(self, title: str, body: str) -> int:
        with self.db.connection() as conn:
            row = conn.execute(
                """INSERT INTO memory_entries (user_id, workspace_id, title, body)
                   VALUES (?, ?, ?, ?) RETURNING id""",
                (self.user_id, self.workspace_id, title, body),
            ).fetchone()
            return row["id"]

    def search(self, query: str, limit: int = 5) -> list[dict]:
        # Quote bounded word terms so prose input cannot become FTS syntax.
        terms = re.findall(r"[^\W_]+", query[:200])[:12]
        if not terms:
            return []
        match = " AND ".join(f'"{term}"' for term in terms)
        with self.db.connection() as conn:
            rows = conn.execute(
                """SELECT entries.id, entries.title,
                          snippet(memory_fts, 1, '', '', ' … ', 24) AS excerpt
                   FROM memory_fts JOIN memory_entries AS entries ON entries.id = memory_fts.rowid
                   WHERE memory_fts MATCH ? AND entries.user_id = ? AND entries.workspace_id = ?
                   ORDER BY rank, entries.id LIMIT ?""",
                (match, self.user_id, self.workspace_id, max(1, min(limit, 10))),
            )
            return [
                {"id": row["id"], "title": row["title"][:160], "excerpt": row["excerpt"][:500]}
                for row in rows
            ]

    def repository_notes(self) -> dict[str, str]:
        notes = {}
        for name in ("AGENTS.md", "MEMORY.md"):
            path = workspace_path(self.root.resolve(), name)
            try:
                with path.open("rb") as source:
                    content = source.read(NOTES_BYTES + 1)
            except FileNotFoundError:
                continue
            text = content[:NOTES_BYTES].decode("utf-8", errors="replace")
            notes[name] = text + ("\n[truncated]" if len(content) > NOTES_BYTES else "")
        return notes

    def recall_tool(self) -> StructuredTool:
        def recall(query: str = "", include_notes: bool = False) -> dict:
            """Search saved memory and optionally load repository guidance."""
            return {
                "matches": self.search(query),
                "notes": self.repository_notes() if include_notes else {},
            }

        return StructuredTool.from_function(recall)
