import pytest
from lorepool.models import Scope, build_memory, parse_scope


def test_build_memory_strips_fields_and_keeps_scope() -> None:
    memory = build_memory(
        content="  prefer the existing parser  ",
        repo=" acme/widgets ",
        path=" src/parser.py ",
        revision=" abc123 ",
        source=" session-7 ",
        recorded_by=" ada ",
        scope="team",
    )
    assert memory.content == "prefer the existing parser"
    assert memory.repo == "acme/widgets"
    assert memory.path == "src/parser.py"
    assert memory.revision == "abc123"
    assert memory.source == "session-7"
    assert memory.recorded_by == "ada"
    assert memory.scope is Scope.TEAM


def test_build_memory_rejects_empty_and_unknown_scope() -> None:
    with pytest.raises(ValueError, match="content"):
        build_memory(
            content="  ",
            repo="acme/widgets",
            path="src/parser.py",
            revision="abc123",
            source="session-7",
            recorded_by="ada",
            scope=Scope.PRIVATE,
        )
    with pytest.raises(ValueError, match="scope"):
        parse_scope("public")


def test_scopes_are_private_team_org() -> None:
    assert [scope.value for scope in Scope] == ["private", "team", "org"]
