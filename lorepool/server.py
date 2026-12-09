"""Stub MCP server named lorepool.

Tools accept the week-1 memory shape (code anchor, provenance, scope) and
validate it. They do not store anything, so a later session cannot recall a
memory, and staleness is not computed.
"""

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from lorepool.models import (
    RecallResult,
    RememberResult,
    Scope,
    ServerInfo,
    build_memory,
)

mcp = MCPServer(
    "lorepool",
    instructions=(
        "Lorepool is a shared memory for coding agents. This build is a stub: "
        "remember validates a memory and does not store it; recall returns nothing."
    ),
)


@mcp.tool()
def server_info() -> ServerInfo:
    """Describe this Lorepool server, including what the stub does not do yet."""
    return ServerInfo(
        name="lorepool",
        persists_memories=False,
        scopes=[scope.value for scope in Scope],
        anchor_fields=["repo", "path", "revision"],
        provenance_fields=["source", "recorded_by"],
        staleness="not implemented",
    )


@mcp.tool()
def remember(
    content: str,
    repo: str,
    path: str,
    revision: str,
    source: str,
    recorded_by: str,
    scope: Scope,
) -> RememberResult:
    """Validate a memory tied to code. The record is not stored.

    ``revision`` is the version of the code the memory describes. A later
    Lorepool build should flag the memory stale when that code changes.
    ``source`` and ``recorded_by`` are provenance. ``scope`` is private, team,
    or org.
    """
    try:
        memory = build_memory(
            content=content,
            repo=repo,
            path=path,
            revision=revision,
            source=source,
            recorded_by=recorded_by,
            scope=scope,
        )
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    return RememberResult(persisted=False, memory=memory)


@mcp.tool()
def recall(repo: str, path: str = "", scope: Scope | None = None) -> RecallResult:
    """Look up memories for a piece of code. This stub always returns none."""
    cleaned_repo = repo.strip()
    if not cleaned_repo:
        raise ToolError("repo must not be empty")
    scope_name = scope.value if scope is not None else None
    return RecallResult(
        persisted=False,
        memories=[],
        note=(
            "No memory store is implemented. Ignored query: "
            f"repo={cleaned_repo!r}, path={path.strip()!r}, scope={scope_name!r}."
        ),
    )


def main() -> None:
    """Serve Lorepool over MCP stdio."""
    mcp.run(transport="stdio")
