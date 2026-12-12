"""MCP server that stores shared memories in SQLite.

The process speaks MCP on stdin and stdout. Do not write logs to stdout.
Identity is a string the client sends. There is no authentication. ``private``
memories are returned only to that author string. ``team`` and ``org`` memories
are returned to every caller of this database. The file is not encrypted.

``write_memory`` keeps an older memory when a new one shares its anchor or key
and says something else. Those rows are linked. ``update_memory`` overwrites
fields on one row and does not keep the previous text.
"""

import argparse
import os
import sqlite3
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TypeVar

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from lorepool.models import (
    MemoryRecord,
    Scope,
    SearchMemoriesResult,
    ServerInfo,
    StoredMemory,
    WriteMemoryResult,
    validate_content_hash,
    validate_rel_path,
    validate_revision,
)
from lorepool.staleness import assess_staleness, capture_anchor
from lorepool.store import Store

_T = TypeVar("_T")

mcp = MCPServer(
    "lorepool",
    instructions=(
        "Lorepool stores memories for developers and coding agents in one SQLite file. "
        "write_memory adds a memory and does not overwrite a different one. "
        "search_memories and read_memory return memories this caller can see. "
        "private memories are visible only to the author string they were stored with. "
        "team and org memories are visible to every caller of this database. "
        "author and caller are self-asserted; this server does not authenticate them. "
        "update_memory overwrites fields on a row the caller authored and drops the previous text. "
        "To keep both texts, call write_memory. "
        "retire_memory hides a memory from the default search and keeps the row. "
        "The same anchor or key with different content links both memories as conflicts. "
        "replaces links the new memory as superseding an older one and keeps both. "
        "possibly_stale means an anchored file is missing or its bytes differ from the "
        "stored sha256 or revision. It does not mean the memory is wrong. "
        "Conflict links are a structural match, not a judgment that the statements contradict. "
        "This server does not score benchmarks."
    ),
)


class Runtime:
    """The open database and the optional checkout used for file checks."""

    def __init__(self, store: Store, checkout: Path | None) -> None:
        self.store = store
        self.checkout = checkout


_runtime: Runtime | None = None


def configure(db_path: Path | str, checkout: Path | str | None) -> Runtime:
    """Open ``db_path`` and remember ``checkout``. Replaces any previous configuration."""
    global _runtime
    resolved_checkout = _as_checkout(checkout)
    path = Path(db_path).expanduser().resolve()
    _runtime = Runtime(store=Store(path), checkout=resolved_checkout)
    return _runtime


def reset_runtime() -> None:
    """Drop the in-process database handle. Used by tests."""
    global _runtime
    _runtime = None


def get_runtime() -> Runtime:
    if _runtime is None:
        raise ToolError("Lorepool is not configured")
    return _runtime


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="lorepool",
        description=(
            "Lorepool shared-memory MCP server. "
            "Reads MCP JSON-RPC from stdin and writes it to stdout."
        ),
    )
    parser.add_argument(
        "--db",
        help=(
            "SQLite file to share. Defaults to the LOREPOOL_DB environment variable, "
            "or ./.lorepool/lorepool.sqlite under the working directory."
        ),
    )
    parser.add_argument(
        "--checkout",
        help=(
            "Git working tree used to hash anchored files and to judge staleness. "
            "Defaults to the LOREPOOL_CHECKOUT environment variable. "
            "Omit both to skip file checks."
        ),
    )
    return parser.parse_args(argv)


def paths_from_args(
    args: argparse.Namespace, *, environ: Mapping[str, str], cwd: Path
) -> tuple[Path, Path | None]:
    """Resolve the database and checkout paths. ``--db`` wins over the environment."""
    if args.db is not None and not str(args.db).strip():
        raise ValueError("db must not be empty")
    if args.checkout is not None and not str(args.checkout).strip():
        raise ValueError("checkout must not be empty")
    db_text = args.db or environ.get("LOREPOOL_DB") or str(cwd / ".lorepool" / "lorepool.sqlite")
    if args.checkout is not None:
        checkout_text: str | None = str(args.checkout)
    else:
        checkout_text = environ.get("LOREPOOL_CHECKOUT") or None
    checkout = Path(checkout_text) if checkout_text else None
    return Path(db_text), checkout


def _as_checkout(checkout: Path | str | None) -> Path | None:
    if checkout is None:
        return None
    text = str(checkout).strip()
    if not text:
        return None
    path = Path(text).expanduser().resolve()
    if not path.is_dir():
        raise ValueError(f"checkout is not a directory: {path}")
    return path


def _checkout_for(override: str | None, fallback: Path | None) -> Path | None:
    if override is not None:
        text = override.strip()
        if not text:
            raise ValueError("checkout must not be empty")
        path = Path(text).expanduser().resolve()
    elif fallback is not None:
        path = fallback
    else:
        return None
    if not path.is_dir():
        raise ValueError(f"checkout is not a directory: {path}")
    return path


def _present(memory: StoredMemory, checkout: Path | None) -> MemoryRecord:
    staleness = assess_staleness(
        checkout=checkout,
        path=memory.path,
        content_hash=memory.content_hash,
        revision=memory.revision,
    )
    return MemoryRecord(**memory.model_dump(), staleness=staleness)


def _run(fn: Callable[[], _T]) -> _T:
    try:
        return fn()
    except ValueError as exc:
        raise ToolError(str(exc)) from exc


def _fill_anchor(
    *,
    checkout: Path | None,
    path: str | None,
    revision: str | None,
    content_hash: str | None,
    require_file: bool,
) -> tuple[str | None, str | None]:
    cleaned_path = validate_rel_path(path)
    cleaned_revision = validate_revision(revision)
    cleaned_hash = validate_content_hash(content_hash)
    if checkout is None or cleaned_path is None:
        if require_file:
            raise ValueError("reanchor requires a checkout and a path")
        return cleaned_revision, cleaned_hash
    return capture_anchor(
        checkout=checkout,
        path=cleaned_path,
        revision=cleaned_revision,
        content_hash=cleaned_hash,
        require_file=require_file,
    )


@mcp.tool()
def server_info() -> ServerInfo:
    """Report the server name, the SQLite file, the scopes, and how staleness is judged."""
    runtime = get_runtime()
    checkout = str(runtime.checkout) if runtime.checkout is not None else None
    return ServerInfo(
        name="lorepool",
        persists_memories=True,
        storage="sqlite",
        database=str(runtime.store.path),
        checkout=checkout,
        scopes=[scope.value for scope in Scope],
        anchor_fields=["repo", "path", "start_line", "end_line", "revision", "content_hash"],
        provenance_fields=["source"],
        staleness=(
            "possibly_stale when the anchored file is missing or its bytes differ "
            "from the stored sha256, or from git show of revision when no hash is stored"
        ),
        authentication="none; author and caller are self-asserted strings",
    )


@mcp.tool()
def write_memory(
    content: str,
    author: str,
    scope: Scope,
    source: str,
    repo: str | None = None,
    path: str | None = None,
    start_line: int | None = None,
    end_line: int | None = None,
    revision: str | None = None,
    content_hash: str | None = None,
    key: str | None = None,
    replaces: str | None = None,
    checkout: str | None = None,
) -> WriteMemoryResult:
    """Store a new memory. A different existing memory is kept and linked, not overwritten.

    ``author`` is the human or agent identity stored on the row. ``source`` is
    provenance, such as a pull request, commit, file, or conversation reference.
    ``scope`` is private, team, or org. ``repo`` and ``path`` anchor the memory.
    ``start_line`` and ``end_line`` are an optional 1-based inclusive range and
    are not part of the file hash. ``revision`` is a commit id. ``content_hash``
    is the sha256 hex digest of the file's raw bytes. When a checkout is set and
    ``path`` is set, a missing hash is filled from the file and a missing revision
    is filled from HEAD. ``key`` is an optional label used, with the anchor, to
    find other memories. The same anchor (same repo, path, and exact line range)
    or the same key, with different content, links both rows as conflicts.
    ``replaces`` is an existing memory id; the new row links as superseding it
    and the older row stays. An identical active memory is returned with
    ``created`` false, unless ``replaces`` is set.
    """

    def run() -> WriteMemoryResult:
        runtime = get_runtime()
        checkout_path = _checkout_for(checkout, runtime.checkout)
        cleaned_path = validate_rel_path(path)
        filled_revision, filled_hash = _fill_anchor(
            checkout=checkout_path,
            path=cleaned_path,
            revision=revision,
            content_hash=content_hash,
            require_file=False,
        )
        memory, created = runtime.store.write(
            content=content,
            author=author,
            scope=scope,
            source=source,
            repo=repo,
            path=cleaned_path,
            start_line=start_line,
            end_line=end_line,
            revision=filled_revision,
            content_hash=filled_hash,
            key=key,
            replaces=replaces,
        )
        return WriteMemoryResult(created=created, memory=_present(memory, checkout_path))

    return _run(run)


@mcp.tool()
def search_memories(
    caller: str,
    scope: Scope | None = None,
    repo: str | None = None,
    path: str | None = None,
    key: str | None = None,
    author: str | None = None,
    query: str | None = None,
    include_retired: bool = False,
    limit: int = 100,
    checkout: str | None = None,
) -> SearchMemoriesResult:
    """Return memories this caller can see, with a staleness flag on each.

    Private memories are included only when ``caller`` is their author. Team and
    org memories are included for every caller. Filters are exact, except
    ``query``, which is a case-insensitive substring of the content. Retired
    rows are omitted unless ``include_retired`` is true. ``limit`` is 1 to 500
    and applies after the text filter. ``truncated`` is true when more rows
    matched than ``limit``. A link to a memory this caller cannot see is omitted.
    ``possibly_stale`` is null when no checkout was available or the memory has
    no path.
    """

    def run() -> SearchMemoriesResult:
        runtime = get_runtime()
        checkout_path = _checkout_for(checkout, runtime.checkout)
        memories, truncated = runtime.store.search(
            caller=caller,
            scope=scope,
            repo=repo,
            path=path,
            key=key,
            author=author,
            query=query,
            include_retired=include_retired,
            limit=limit,
        )
        return SearchMemoriesResult(
            memories=[_present(memory, checkout_path) for memory in memories],
            truncated=truncated,
        )

    return _run(run)


@mcp.tool()
def read_memory(caller: str, memory_id: str, checkout: str | None = None) -> MemoryRecord:
    """Return one memory by id if this caller can see it, including a retired row.

    A missing id and a private memory written by someone else both return
    "memory not found".
    """

    def run() -> MemoryRecord:
        runtime = get_runtime()
        checkout_path = _checkout_for(checkout, runtime.checkout)
        memory = runtime.store.read(caller=caller, memory_id=memory_id)
        return _present(memory, checkout_path)

    return _run(run)


@mcp.tool()
def update_memory(
    caller: str,
    memory_id: str,
    content: str | None = None,
    scope: Scope | None = None,
    source: str | None = None,
    repo: str | None = None,
    path: str | None = None,
    start_line: int | None = None,
    end_line: int | None = None,
    revision: str | None = None,
    content_hash: str | None = None,
    key: str | None = None,
    reanchor: bool = False,
    checkout: str | None = None,
) -> MemoryRecord:
    """Overwrite fields on a memory this caller authored. The previous text is not kept.

    Omitted fields stay as they are. This tool cannot clear an anchor or a key
    back to empty. It does not add or remove conflict links; call write_memory
    to keep both texts. Only the author can update, and a retired memory cannot
    be updated. ``reanchor`` refills a missing hash from the current file and a
    missing revision from HEAD. It requires a checkout and a path, and it fails
    if that file is missing. Values you pass for ``revision`` and ``content_hash``
    are kept.
    """

    def run() -> MemoryRecord:
        runtime = get_runtime()
        checkout_path = _checkout_for(checkout, runtime.checkout)
        filled_revision = revision
        filled_hash = content_hash
        set_revision = revision is not None
        set_hash = content_hash is not None
        anchor_path = path
        if reanchor and anchor_path is None:
            current = runtime.store.read(caller=caller, memory_id=memory_id)
            anchor_path = current.path
        if reanchor:
            filled_revision, filled_hash = _fill_anchor(
                checkout=checkout_path,
                path=anchor_path,
                revision=revision,
                content_hash=content_hash,
                require_file=True,
            )
            # A missing HEAD must not wipe a revision already stored on the row.
            set_revision = filled_revision is not None
            set_hash = filled_hash is not None
        if (start_line is None) != (end_line is None):
            raise ValueError("start_line and end_line must be set together")
        memory = runtime.store.update(
            caller=caller,
            memory_id=memory_id,
            content=content,
            scope=scope,
            source=source,
            repo=repo,
            path=path,
            start_line=start_line,
            end_line=end_line,
            revision=filled_revision,
            content_hash=filled_hash,
            key=key,
            set_repo=repo is not None,
            set_path=path is not None,
            set_lines=start_line is not None and end_line is not None,
            set_revision=set_revision,
            set_content_hash=set_hash,
            set_key=key is not None,
        )
        return _present(memory, checkout_path)

    return _run(run)


@mcp.tool()
def retire_memory(caller: str, memory_id: str, checkout: str | None = None) -> MemoryRecord:
    """Mark a memory this caller authored as retired. The row stays in the database.

    Retired memories are left out of search_memories unless include_retired is
    true. read_memory still returns them to a caller who can see them. Retiring
    an already retired memory returns that row and does not change retired_at.
    Only the author can retire a memory. This does not delete the row.
    """

    def run() -> MemoryRecord:
        runtime = get_runtime()
        checkout_path = _checkout_for(checkout, runtime.checkout)
        memory = runtime.store.retire(caller=caller, memory_id=memory_id)
        return _present(memory, checkout_path)

    return _run(run)


def main(argv: list[str] | None = None) -> None:
    """Serve Lorepool over MCP stdio."""
    try:
        args = parse_args(argv)
        db_path, checkout = paths_from_args(args, environ=os.environ, cwd=Path.cwd())
        configure(db_path, checkout)
    except (ValueError, OSError, sqlite3.Error) as exc:
        print(f"lorepool: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    mcp.run(transport="stdio")
