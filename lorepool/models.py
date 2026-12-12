"""Memory records stored by the Lorepool server.

A record has an id, content, an author identity, a scope, provenance
(``source``), and created/updated timestamps. It may also name a repository
path, an optional line range, and the commit or file hash that path was
written against. Nothing here opens a database or decides staleness.
"""

import re
from enum import StrEnum

from pydantic import BaseModel, Field

_SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")


class Scope(StrEnum):
    """Who may read a memory through the server.

    ``private`` is personal: only the author string it was stored with.
    ``team`` and ``org`` are shared labels. This build does not check
    membership; every caller of the database can read both. There is no
    separate ``repo`` scope. Repository anchoring is the ``repo`` and
    ``path`` fields.
    """

    PRIVATE = "private"
    TEAM = "team"
    ORG = "org"


class MemoryLink(BaseModel):
    """A link to another memory that was kept, not overwritten."""

    memory_id: str
    relation: str


class Staleness(BaseModel):
    """File check for an anchored memory. Not a judgment that the text is wrong."""

    checked: bool
    possibly_stale: bool | None = None
    reason: str | None = None


class StoredMemory(BaseModel):
    """One stored memory, without a staleness judgment."""

    id: str
    content: str
    author: str
    scope: Scope
    source: str
    repo: str | None = None
    path: str | None = None
    start_line: int | None = None
    end_line: int | None = None
    revision: str | None = None
    content_hash: str | None = None
    key: str | None = None
    created_at: str
    updated_at: str
    retired_at: str | None = None
    links: list[MemoryLink] = Field(default_factory=list)


class MemoryRecord(StoredMemory):
    """A stored memory plus the staleness flag returned to callers."""

    staleness: Staleness


class WriteMemoryResult(BaseModel):
    """Result of write_memory. ``created`` is false when an identical active row was reused."""

    created: bool
    memory: MemoryRecord


class SearchMemoriesResult(BaseModel):
    """Memories this caller can see. ``truncated`` means the limit cut the rest off."""

    memories: list[MemoryRecord]
    truncated: bool


class ServerInfo(BaseModel):
    """What this process actually does."""

    name: str
    persists_memories: bool
    storage: str
    database: str
    checkout: str | None
    scopes: list[str]
    anchor_fields: list[str]
    provenance_fields: list[str]
    staleness: str
    authentication: str


def parse_scope(scope: str) -> Scope:
    try:
        return Scope(scope)
    except ValueError as exc:
        allowed = ", ".join(item.value for item in Scope)
        raise ValueError(f"scope must be one of: {allowed}") from exc


def clean_text(label: str, value: str, *, allow_newlines: bool) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string")
    stripped = value.strip()
    if not stripped:
        raise ValueError(f"{label} must not be empty")
    if "\x00" in stripped:
        raise ValueError(f"{label} must not contain NUL")
    if not allow_newlines and ("\n" in stripped or "\r" in stripped):
        raise ValueError(f"{label} must not contain a newline")
    return stripped


def clean_optional(label: str, value: str | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string")
    if "\x00" in value:
        raise ValueError(f"{label} must not contain NUL")
    stripped = value.strip()
    if not stripped:
        return None
    if "\n" in stripped or "\r" in stripped:
        raise ValueError(f"{label} must not contain a newline")
    return stripped


def validate_rel_path(path: str | None) -> str | None:
    """A repository-relative path. Rejects absolute paths and ``..``."""
    cleaned = clean_optional("path", path)
    if cleaned is None:
        return None
    if cleaned.startswith("/") or cleaned.startswith("\\"):
        raise ValueError("path must be relative to the checkout")
    if "\\" in cleaned or ":" in cleaned:
        raise ValueError("path must use '/' separators and must not contain ':'")
    parts = cleaned.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError("path must be a relative path without '.' or '..'")
    return cleaned


def validate_line_range(
    start_line: int | None, end_line: int | None
) -> tuple[int | None, int | None]:
    if start_line is None and end_line is None:
        return None, None
    if start_line is None or end_line is None:
        raise ValueError("start_line and end_line must be set together")
    for label, value in (("start_line", start_line), ("end_line", end_line)):
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"{label} must be an integer")
        if value < 1:
            raise ValueError(f"{label} must be 1 or greater")
    if end_line < start_line:
        raise ValueError("end_line must be greater than or equal to start_line")
    return start_line, end_line


def validate_content_hash(value: str | None) -> str | None:
    cleaned = clean_optional("content_hash", value)
    if cleaned is None:
        return None
    lowered = cleaned.lower()
    if _SHA256_HEX.fullmatch(lowered) is None:
        raise ValueError("content_hash must be a sha256 hex digest of the file bytes")
    return lowered


def validate_revision(value: str | None) -> str | None:
    cleaned = clean_optional("revision", value)
    if cleaned is None:
        return None
    if ":" in cleaned or any(char.isspace() for char in cleaned):
        raise ValueError("revision must be a commit id without spaces or ':'")
    return cleaned


def require_scope(scope: Scope | str) -> Scope:
    if isinstance(scope, Scope):
        return scope
    return parse_scope(scope)
