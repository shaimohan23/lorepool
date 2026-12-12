import pytest
from lorepool.models import (
    Scope,
    clean_text,
    parse_scope,
    validate_content_hash,
    validate_line_range,
    validate_rel_path,
    validate_revision,
)


def test_scopes_are_private_team_org() -> None:
    assert [scope.value for scope in Scope] == ["private", "team", "org"]


def test_clean_text_strips_and_rejects_empty_or_nul() -> None:
    assert (
        clean_text("content", "  prefer the parser  ", allow_newlines=True) == "prefer the parser"
    )
    assert clean_text("content", "line\nstill ok", allow_newlines=True) == "line\nstill ok"
    with pytest.raises(ValueError, match="content"):
        clean_text("content", "   ", allow_newlines=True)
    with pytest.raises(ValueError, match="NUL"):
        clean_text("author", "ada\x00", allow_newlines=False)
    with pytest.raises(ValueError, match="newline"):
        clean_text("author", "ad\na", allow_newlines=False)


def test_parse_scope_rejects_unknown_names() -> None:
    assert parse_scope("team") is Scope.TEAM
    with pytest.raises(ValueError, match="scope"):
        parse_scope("public")
    with pytest.raises(ValueError, match="scope"):
        parse_scope("repo")


def test_path_line_range_hash_and_revision_rules() -> None:
    assert validate_rel_path(" src/parser.py ") == "src/parser.py"
    assert validate_rel_path(None) is None
    assert validate_rel_path("   ") is None
    with pytest.raises(ValueError, match="relative"):
        validate_rel_path("../secret")
    with pytest.raises(ValueError, match="relative"):
        validate_rel_path("/etc/passwd")
    assert validate_line_range(None, None) == (None, None)
    assert validate_line_range(2, 4) == (2, 4)
    with pytest.raises(ValueError, match="together"):
        validate_line_range(1, None)
    with pytest.raises(ValueError, match="end_line"):
        validate_line_range(4, 2)
    digest = "a" * 64
    assert validate_content_hash(digest.upper()) == digest
    with pytest.raises(ValueError, match="sha256"):
        validate_content_hash("abc123")
    assert validate_revision(" HEAD~1 ") == "HEAD~1"
    with pytest.raises(ValueError, match="revision"):
        validate_revision("abc:def")
