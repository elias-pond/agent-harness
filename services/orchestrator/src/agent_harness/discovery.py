"""Explicit, bounded skill reads and lazy MCP discovery."""

import asyncio
import json
import os
import re
from pathlib import Path

from fastapi import HTTPException
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field, TypeAdapter


class Server(BaseModel, extra="forbid"):
    command: str = Field(min_length=1)
    args: list[str] = Field(default_factory=list)


class Discovery:
    def __init__(self, options: dict):
        self.directory = Path(options.get("HARNESS_SKILLS_DIR") or "skills").resolve()
        self.config = options.get("HARNESS_MCP_FILE")

    def skills(self):
        return sorted(p.stem for p in self.directory.glob("*.md")
                      if re.fullmatch(r"[a-z0-9_-]{1,64}", p.stem) and p.is_file() and not p.is_symlink())

    def load(self, name: str) -> str:
        if name not in self.skills():
            raise HTTPException(404, "Unknown skill.")
        path = self.directory / f"{name}.md"
        if path.resolve().parent != self.directory or path.stat().st_nlink != 1:
            raise HTTPException(400, "Linked skills are disabled.")
        with path.open("rb") as source:
            data = source.read(8193)
        if len(data) > 8192:
            raise HTTPException(413, "Skill exceeds 8 KiB.")
        try:
            return data.decode("utf-8")
        except UnicodeError as error:
            raise HTTPException(422, "Expected UTF-8 Markdown.") from error

    def create(self, name: str, instructions: str):
        data = instructions.encode("utf-8")
        if len(data) > 8192:
            raise HTTPException(413, "Skill exceeds 8 KiB.")
        self.directory.mkdir(parents=True, exist_ok=True)
        try:
            with (self.directory / f"{name}.md").open("xb") as output:
                output.write(data)
        except FileExistsError as error:
            raise HTTPException(409, "Skill already exists.") from error

    async def tool_search(self, server: str, query: str) -> list[dict]:
        """Search one operator-configured stdio server without invoking any discovered tool."""
        if not self.config:
            return []
        try:
            servers = TypeAdapter(dict[str, Server]).validate_json(Path(self.config).read_bytes())
        except (OSError, ValueError) as error:
            raise HTTPException(503, "Invalid MCP server configuration.") from error
        if server not in servers:
            raise HTTPException(404, "Unknown MCP server.")
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        parameters = StdioServerParameters(**servers[server].model_dump())
        matches = []
        cursor = None
        try:
            async with asyncio.timeout(15):
                with open(os.devnull, "w") as errors:
                    async with stdio_client(parameters, errlog=errors) as streams:
                        async with ClientSession(*streams) as session:
                            await session.initialize()
                            for _ in range(10):
                                page = await session.list_tools(cursor=cursor)
                                for tool in page.tools:
                                    description = (tool.description or "")[:300]
                                    if query.casefold() not in f"{tool.name} {description}".casefold():
                                        continue
                                    if len(json.dumps(tool.inputSchema)) > 4096:
                                        continue
                                    matches.append({"server": server, "name": tool.name,
                                                    "description": description, "inputSchema": tool.inputSchema})
                                    if len(matches) == 5:
                                        return matches
                                cursor = page.nextCursor
                                if not cursor:
                                    break
        except Exception as error:
            raise HTTPException(502, "MCP discovery failed.") from error
        return matches

    def deferred_search(self) -> StructuredTool:
        return StructuredTool.from_function(coroutine=self.tool_search)
