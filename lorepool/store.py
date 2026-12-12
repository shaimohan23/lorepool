"""SQLite storage for Lorepool memories.

One database file is the sharing boundary. Several processes can open it.
Private rows are filtered when a caller reads through this store. The file
itself is not encrypted: anyone who can read the file can read every row.

``write`` inserts a new row. It does not replace a different existing row.
The same anchor (repo, path, and exact line range) or the same key, with
different content, links the rows as ``conflicts``. ``replaces`` adds a
``supersedes`` link and still keeps the older row. An exact repeat of an
active memory returns that row instead of inserting another copy.
"""

import sqlite3
import threading
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path

from lorepool.models import (
    MemoryLink,
    Scope,
    StoredMemory,
    clean_optional,
    clean_text,
    require_scope,
    validate_content_hash,
    validate_line_range,
    validate_rel_path,
    validate_revision,
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS memories (
    id TEXT PRIMARY KEY,
    content TEXT NOT NULL,
    author TEXT NOT NULL,
    scope TEXT NOT NULL CHECK (scope IN ('private', 'team', 'org')),
    source TEXT NOT NULL,
    repo TEXT,
    path TEXT,
    start_line INTEGER,
    end_line INTEGER,
    revision TEXT,
    content_hash TEXT,
    key TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    retired_at TEXT,
    CHECK (
        (start_line IS NULL AND end_line IS NULL)
        OR (start_line >= 1 AND end_line >= start_line)
    )
);

CREATE TABLE IF NOT EXISTS memory_links (
    from_id TEXT NOT NULL,
    to_id TEXT NOT NULL,
    relation TEXT NOT NULL CHECK (relation IN ('conflicts', 'supersedes')),
    PRIMARY KEY (from_id, to_id, relation),
    FOREIGN KEY (from_id) REFERENCES memories(id),
    FOREIGN KEY (to_id) REFERENCES memories(id)
);

CREATE INDEX IF NOT EXISTS memories_scope ON memories(scope);
CREATE INDEX IF NOT EXISTS memories_anchor ON memories(repo, path);
CREATE INDEX IF NOT EXISTS memories_key ON memories(key);
"""


class MemoryNotFound(ValueError):
    def __init__(self) -> None:
        super().__init__("memory not found")


class AuthorOnly(ValueError):
    def __init__(self, action: str) -> None:
        super().__init__(f"only the author can {action} this memory")


class MemoryRetired(ValueError):
    def __init__(self) -> None:
        super().__init__("memory is retired")


def _now_utc() -> datetime:
    return datetime.now(UTC)


class Store:
    """Open a SQLite file and create the memory tables if they are missing."""

    def __init__(self, path: Path, *, clock: Callable[[], datetime] | None = None) -> None:
        self.path = path
        self._clock = clock or _now_utc
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(_SCHEMA)
            conn.execute("PRAGMA journal_mode = WAL").fetchone()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    @contextmanager
    def _transaction(self, *, write: bool) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield conn
                conn.execute("COMMIT")
            except Exception:
                with suppress(sqlite3.Error):
                    conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    def _timestamp(self) -> str:
        moment = self._clock()
        if moment.tzinfo is None:
            raise ValueError("clock must return a timezone-aware datetime")
        return moment.astimezone(UTC).isoformat()

    def write(
        self,
        *,
        content: str,
        author: str,
        scope: Scope | str,
        source: str,
        repo: str | None = None,
        path: str | None = None,
        start_line: int | None = None,
        end_line: int | None = None,
        revision: str | None = None,
        content_hash: str | None = None,
        key: str | None = None,
        replaces: str | None = None,
    ) -> tuple[StoredMemory, bool]:
        """Insert a memory. Returns ``(memory, created)``.

        ``created`` is false only when an identical active memory is returned
        and ``replaces`` was not set. Conflict and supersedes links are added
        in the same transaction as the insert.
        """
        fields = _validated_fields(
            content=content,
            author=author,
            scope=scope,
            source=source,
            repo=repo,
            path=path,
            start_line=start_line,
            end_line=end_line,
            revision=revision,
            content_hash=content_hash,
            key=key,
        )
        replaces_id = _optional_id(replaces)
        with self._transaction(write=True) as conn:
            if replaces_id is not None:
                self._visible_row(conn, replaces_id, fields["author"])
            elif (
                existing := _find_duplicate(
                    conn,
                    content=fields["content"],
                    author=fields["author"],
                    scope=fields["scope"],
                    source=fields["source"],
                    repo=fields["repo"],
                    path=fields["path"],
                    start_line=fields["start_line"],
                    end_line=fields["end_line"],
                    revision=fields["revision"],
                    content_hash=fields["content_hash"],
                    key=fields["key"],
                )
            ) is not None:
                memory = self._hydrate_one(conn, existing, fields["author"])
                return memory, False

            stamp = self._timestamp()
            memory_id = str(uuid.uuid4())
            conn.execute(
                """
                INSERT INTO memories (
                    id, content, author, scope, source, repo, path, start_line, end_line,
                    revision, content_hash, key, created_at, updated_at, retired_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
                """,
                (
                    memory_id,
                    fields["content"],
                    fields["author"],
                    fields["scope"],
                    fields["source"],
                    fields["repo"],
                    fields["path"],
                    fields["start_line"],
                    fields["end_line"],
                    fields["revision"],
                    fields["content_hash"],
                    fields["key"],
                    stamp,
                    stamp,
                ),
            )
            for row in _conflict_rows(
                conn,
                memory_id=memory_id,
                content=fields["content"],
                key=fields["key"],
                repo=fields["repo"],
                path=fields["path"],
                start_line=fields["start_line"],
                end_line=fields["end_line"],
            ):
                _insert_conflict(conn, memory_id, row["id"])
            if replaces_id is not None:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO memory_links (from_id, to_id, relation)
                    VALUES (?, ?, 'supersedes')
                    """,
                    (memory_id, replaces_id),
                )
            stored = self._hydrate_one(conn, _require_row(conn, memory_id), fields["author"])
            return stored, True

    def search(
        self,
        *,
        caller: str,
        scope: Scope | str | None = None,
        repo: str | None = None,
        path: str | None = None,
        key: str | None = None,
        author: str | None = None,
        query: str | None = None,
        include_retired: bool = False,
        limit: int = 100,
    ) -> tuple[list[StoredMemory], bool]:
        """Return ``(memories, truncated)`` visible to ``caller``."""
        caller_id = clean_text("caller", caller, allow_newlines=False)
        scope_name = None if scope is None else require_scope(scope).value
        repo_name = _optional_filter("repo", repo)
        path_name = validate_rel_path(path) if path is not None else None
        if path is not None and path_name is None:
            raise ValueError("path must not be empty")
        key_name = _optional_filter("key", key)
        author_name = _optional_filter("author", author)
        text = _optional_filter("query", query)
        bounded = _limit(limit)
        text_cf = text.casefold() if text is not None else None
        with self._transaction(write=False) as conn:
            rows = conn.execute(
                """
                SELECT * FROM memories
                WHERE (scope != 'private' OR author = ?)
                  AND (? OR retired_at IS NULL)
                  AND (? IS NULL OR scope = ?)
                  AND (? IS NULL OR repo = ?)
                  AND (? IS NULL OR path = ?)
                  AND (? IS NULL OR key = ?)
                  AND (? IS NULL OR author = ?)
                ORDER BY updated_at DESC, id ASC
                """,
                (
                    caller_id,
                    1 if include_retired else 0,
                    scope_name,
                    scope_name,
                    repo_name,
                    repo_name,
                    path_name,
                    path_name,
                    key_name,
                    key_name,
                    author_name,
                    author_name,
                ),
            ).fetchall()
            if text_cf is not None:
                rows = [row for row in rows if text_cf in row["content"].casefold()]
            truncated = len(rows) > bounded
            return self._hydrate(conn, rows[:bounded], caller_id), truncated

    def read(self, *, caller: str, memory_id: str) -> StoredMemory:
        caller_id = clean_text("caller", caller, allow_newlines=False)
        with self._transaction(write=False) as conn:
            row = self._visible_row(conn, _required_id(memory_id), caller_id)
            return self._hydrate_one(conn, row, caller_id)

    def update(
        self,
        *,
        caller: str,
        memory_id: str,
        content: str | None = None,
        scope: Scope | str | None = None,
        source: str | None = None,
        repo: str | None = None,
        path: str | None = None,
        start_line: int | None = None,
        end_line: int | None = None,
        revision: str | None = None,
        content_hash: str | None = None,
        key: str | None = None,
        set_repo: bool = False,
        set_path: bool = False,
        set_lines: bool = False,
        set_revision: bool = False,
        set_content_hash: bool = False,
        set_key: bool = False,
    ) -> StoredMemory:
        """Overwrite fields on the author's row. Does not keep the previous content.

        Links are left as they were. A new contradicting memory should be a
        ``write``, not an update. Omitted fields stay as they are. This method
        cannot clear an optional field back to empty.
        """
        caller_id = clean_text("caller", caller, allow_newlines=False)
        with self._transaction(write=True) as conn:
            row = self._author_row(conn, _required_id(memory_id), caller_id, action="update")
            updated = _merge_update(
                row,
                content=content,
                scope=scope,
                source=source,
                repo=repo,
                path=path,
                start_line=start_line,
                end_line=end_line,
                revision=revision,
                content_hash=content_hash,
                key=key,
                set_repo=set_repo,
                set_path=set_path,
                set_lines=set_lines,
                set_revision=set_revision,
                set_content_hash=set_content_hash,
                set_key=set_key,
            )
            stamp = self._timestamp()
            conn.execute(
                """
                UPDATE memories SET
                    content = ?, scope = ?, source = ?, repo = ?, path = ?,
                    start_line = ?, end_line = ?, revision = ?, content_hash = ?,
                    key = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    updated["content"],
                    updated["scope"],
                    updated["source"],
                    updated["repo"],
                    updated["path"],
                    updated["start_line"],
                    updated["end_line"],
                    updated["revision"],
                    updated["content_hash"],
                    updated["key"],
                    stamp,
                    row["id"],
                ),
            )
            return self._hydrate_one(conn, _require_row(conn, row["id"]), caller_id)

    def retire(self, *, caller: str, memory_id: str) -> StoredMemory:
        """Mark the author's memory retired. A second retire returns the same row."""
        caller_id = clean_text("caller", caller, allow_newlines=False)
        with self._transaction(write=True) as conn:
            row = self._author_row(conn, _required_id(memory_id), caller_id, action="retire")
            if row["retired_at"] is None:
                stamp = self._timestamp()
                conn.execute(
                    "UPDATE memories SET retired_at = ?, updated_at = ? WHERE id = ?",
                    (stamp, stamp, row["id"]),
                )
                row = _require_row(conn, row["id"])
            return self._hydrate_one(conn, row, caller_id)

    def _visible_row(self, conn: sqlite3.Connection, memory_id: str, caller: str) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
        if row is None or not _visible(row, caller):
            raise MemoryNotFound
        return row

    def _author_row(
        self, conn: sqlite3.Connection, memory_id: str, caller: str, *, action: str
    ) -> sqlite3.Row:
        row = self._visible_row(conn, memory_id, caller)
        if row["author"] != caller:
            raise AuthorOnly(action)
        if action == "update" and row["retired_at"] is not None:
            raise MemoryRetired
        return row

    def _hydrate(
        self, conn: sqlite3.Connection, rows: list[sqlite3.Row], caller: str
    ) -> list[StoredMemory]:
        link_map = _links_for(conn, [row["id"] for row in rows], caller)
        return [_stored(row, link_map.get(row["id"], [])) for row in rows]

    def _hydrate_one(self, conn: sqlite3.Connection, row: sqlite3.Row, caller: str) -> StoredMemory:
        return self._hydrate(conn, [row], caller)[0]


def _validated_fields(
    *,
    content: str,
    author: str,
    scope: Scope | str,
    source: str,
    repo: str | None,
    path: str | None,
    start_line: int | None,
    end_line: int | None,
    revision: str | None,
    content_hash: str | None,
    key: str | None,
) -> dict[str, str | int | None]:
    start, end = validate_line_range(start_line, end_line)
    return {
        "content": clean_text("content", content, allow_newlines=True),
        "author": clean_text("author", author, allow_newlines=False),
        "scope": require_scope(scope).value,
        "source": clean_text("source", source, allow_newlines=False),
        "repo": _optional_label("repo", repo),
        "path": validate_rel_path(path),
        "start_line": start,
        "end_line": end,
        "revision": validate_revision(revision),
        "content_hash": validate_content_hash(content_hash),
        "key": _optional_label("key", key),
    }


def _optional_label(label: str, value: str | None) -> str | None:
    return clean_optional(label, value)


def _optional_filter(label: str, value: str | None) -> str | None:
    cleaned = _optional_label(label, value)
    if value is not None and cleaned is None:
        raise ValueError(f"{label} must not be empty")
    return cleaned


def _optional_id(value: str | None) -> str | None:
    if value is None:
        return None
    return clean_text("replaces", value, allow_newlines=False)


def _required_id(value: str) -> str:
    return clean_text("memory_id", value, allow_newlines=False)


def _limit(limit: int) -> int:
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise ValueError("limit must be an integer")
    if limit < 1 or limit > 500:
        raise ValueError("limit must be from 1 to 500")
    return limit


def _visible(row: sqlite3.Row, caller: str) -> bool:
    if row["scope"] == Scope.PRIVATE.value and row["author"] != caller:
        return False
    return True


def _find_duplicate(conn: sqlite3.Connection, **fields: str | int | None) -> sqlite3.Row | None:
    rows = conn.execute(
        """
        SELECT * FROM memories
        WHERE retired_at IS NULL AND content = ? AND author = ? AND scope = ? AND source = ?
        ORDER BY created_at ASC, id ASC
        """,
        (fields["content"], fields["author"], fields["scope"], fields["source"]),
    ).fetchall()
    compared = (
        "repo",
        "path",
        "start_line",
        "end_line",
        "revision",
        "content_hash",
        "key",
    )
    for row in rows:
        if all(row[name] == fields[name] for name in compared):
            return row
    return None


def _conflict_rows(
    conn: sqlite3.Connection,
    *,
    memory_id: str,
    content: str,
    key: str | None,
    repo: str | None,
    path: str | None,
    start_line: int | None,
    end_line: int | None,
) -> list[sqlite3.Row]:
    clauses: list[str] = []
    params: list[str] = []
    if key is not None:
        clauses.append("key = ?")
        params.append(key)
    if repo is not None and path is not None:
        clauses.append("(repo = ? AND path = ?)")
        params.extend([repo, path])
    if not clauses:
        return []
    rows = conn.execute(
        f"""
        SELECT * FROM memories
        WHERE retired_at IS NULL AND id != ? AND ({" OR ".join(clauses)})
        """,
        (memory_id, *params),
    ).fetchall()
    matched: list[sqlite3.Row] = []
    for row in rows:
        if row["content"] == content:
            continue
        key_hit = key is not None and row["key"] == key
        anchor_hit = (
            repo is not None
            and path is not None
            and row["repo"] == repo
            and row["path"] == path
            and row["start_line"] == start_line
            and row["end_line"] == end_line
        )
        if key_hit or anchor_hit:
            matched.append(row)
    return matched


def _insert_conflict(conn: sqlite3.Connection, left_id: str, right_id: str) -> None:
    first, second = sorted((left_id, right_id))
    conn.execute(
        """
        INSERT OR IGNORE INTO memory_links (from_id, to_id, relation)
        VALUES (?, ?, 'conflicts')
        """,
        (first, second),
    )


def _require_row(conn: sqlite3.Connection, memory_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
    if row is None:
        raise MemoryNotFound
    return row


def _links_for(
    conn: sqlite3.Connection, memory_ids: list[str], caller: str
) -> dict[str, list[MemoryLink]]:
    if not memory_ids:
        return {}
    placeholders = ",".join("?" for _ in memory_ids)
    rows = conn.execute(
        f"""
        SELECT from_id, to_id, relation FROM memory_links
        WHERE from_id IN ({placeholders}) OR to_id IN ({placeholders})
        """,
        (*memory_ids, *memory_ids),
    ).fetchall()
    other_ids = {row["from_id"] for row in rows} | {row["to_id"] for row in rows}
    visible: dict[str, bool] = {}
    if other_ids:
        other_placeholders = ",".join("?" for _ in other_ids)
        for row in conn.execute(
            f"SELECT id, scope, author FROM memories WHERE id IN ({other_placeholders})",
            tuple(other_ids),
        ):
            visible[row["id"]] = _visible(row, caller)
    grouped: dict[str, list[MemoryLink]] = {memory_id: [] for memory_id in memory_ids}
    seen: set[tuple[str, str, str]] = set()
    for row in rows:
        if row["relation"] == "conflicts":
            pairs = ((row["from_id"], row["to_id"]), (row["to_id"], row["from_id"]))
            relation = "conflicts"
        elif row["relation"] == "supersedes":
            pairs = (
                (row["from_id"], row["to_id"]),
                (row["to_id"], row["from_id"]),
            )
            relation = "supersedes"
        else:
            continue
        for owner, other in pairs:
            if owner not in grouped or not visible.get(other, False):
                continue
            if relation == "supersedes" and owner == row["to_id"]:
                shown = "superseded_by"
            else:
                shown = relation
            marker = (owner, other, shown)
            if marker in seen:
                continue
            seen.add(marker)
            grouped[owner].append(MemoryLink(memory_id=other, relation=shown))
    for links in grouped.values():
        links.sort(key=lambda item: (item.relation, item.memory_id))
    return grouped


def _stored(row: sqlite3.Row, links: list[MemoryLink]) -> StoredMemory:
    return StoredMemory(
        id=row["id"],
        content=row["content"],
        author=row["author"],
        scope=Scope(row["scope"]),
        source=row["source"],
        repo=row["repo"],
        path=row["path"],
        start_line=row["start_line"],
        end_line=row["end_line"],
        revision=row["revision"],
        content_hash=row["content_hash"],
        key=row["key"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        retired_at=row["retired_at"],
        links=links,
    )


def _merge_update(row: sqlite3.Row, **changes: object) -> dict[str, str | int | None]:
    content = row["content"] if changes["content"] is None else changes["content"]
    scope = row["scope"] if changes["scope"] is None else changes["scope"]
    source = row["source"] if changes["source"] is None else changes["source"]
    repo = changes["repo"] if changes["set_repo"] else row["repo"]
    path = changes["path"] if changes["set_path"] else row["path"]
    if changes["set_lines"]:
        start_line = changes["start_line"]
        end_line = changes["end_line"]
    else:
        start_line = row["start_line"]
        end_line = row["end_line"]
    revision = changes["revision"] if changes["set_revision"] else row["revision"]
    content_hash = changes["content_hash"] if changes["set_content_hash"] else row["content_hash"]
    key = changes["key"] if changes["set_key"] else row["key"]
    if not any(
        (
            changes["content"] is not None,
            changes["scope"] is not None,
            changes["source"] is not None,
            changes["set_repo"],
            changes["set_path"],
            changes["set_lines"],
            changes["set_revision"],
            changes["set_content_hash"],
            changes["set_key"],
        )
    ):
        raise ValueError("update_memory requires at least one field to change")
    return _validated_fields(
        content=str(content),
        author=row["author"],
        scope=scope if isinstance(scope, Scope) else str(scope),
        source=str(source),
        repo=None if repo is None else str(repo),
        path=None if path is None else str(path),
        start_line=start_line if isinstance(start_line, int) or start_line is None else None,
        end_line=end_line if isinstance(end_line, int) or end_line is None else None,
        revision=None if revision is None else str(revision),
        content_hash=None if content_hash is None else str(content_hash),
        key=None if key is None else str(key),
    )
