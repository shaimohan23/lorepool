"""Memory records the Lorepool server will store.

A memory is tied to the code it describes, records where it came from, and
carries an access scope. Nothing in this module persists a record. Staleness
(the code at ``revision`` no longer matching the file) is not computed here.
"""

from enum import StrEnum

from pydantic import BaseModel, Field, ValidationError


class Scope(StrEnum):
    """Who may read a memory."""

    PRIVATE = "private"
    TEAM = "team"
    ORG = "org"


class MemoryRecord(BaseModel):
    """One piece of team memory, anchored to code."""

    content: str
    repo: str
    path: str
    revision: str
    source: str
    recorded_by: str
    scope: Scope


class RememberResult(BaseModel):
    """Result of asking the server to keep a memory."""

    persisted: bool
    memory: MemoryRecord


class RecallResult(BaseModel):
    """Result of asking the server for memories about a piece of code."""

    persisted: bool
    memories: list[MemoryRecord] = Field(default_factory=list)
    note: str


class ServerInfo(BaseModel):
    """What this build of the server actually does."""

    name: str
    persists_memories: bool
    scopes: list[str]
    anchor_fields: list[str]
    provenance_fields: list[str]
    staleness: str


def parse_scope(scope: str) -> Scope:
    try:
        return Scope(scope)
    except ValueError as exc:
        allowed = ", ".join(item.value for item in Scope)
        raise ValueError(f"scope must be one of: {allowed}") from exc


def _clean(label: str, value: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string")
    stripped = value.strip()
    if not stripped:
        raise ValueError(f"{label} must not be empty")
    if "\x00" in stripped:
        raise ValueError(f"{label} must not contain NUL")
    return stripped


def build_memory(
    *,
    content: str,
    repo: str,
    path: str,
    revision: str,
    source: str,
    recorded_by: str,
    scope: Scope | str,
) -> MemoryRecord:
    """Validate and build a memory. Raises ``ValueError`` when a field is unusable."""
    parsed_scope = scope if isinstance(scope, Scope) else parse_scope(scope)
    try:
        return MemoryRecord(
            content=_clean("content", content),
            repo=_clean("repo", repo),
            path=_clean("path", path),
            revision=_clean("revision", revision),
            source=_clean("source", source),
            recorded_by=_clean("recorded_by", recorded_by),
            scope=parsed_scope,
        )
    except ValidationError as exc:
        raise ValueError(_validation_message(exc)) from exc


def _validation_message(exc: ValidationError) -> str:
    parts: list[str] = []
    for error in exc.errors():
        loc = ".".join(str(item) for item in error["loc"]) or "memory"
        parts.append(f"{loc}: {error['msg']}")
    return "; ".join(parts) if parts else "invalid memory"
