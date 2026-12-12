from datetime import UTC, datetime, timedelta

import pytest
from lorepool.models import Scope
from lorepool.store import AuthorOnly, MemoryNotFound, MemoryRetired, Store


class Clock:
    def __init__(self) -> None:
        self.n = 0

    def __call__(self) -> datetime:
        self.n += 1
        return datetime(2026, 1, 1, tzinfo=UTC) + timedelta(seconds=self.n)


def _write(store: Store, **overrides: object) -> tuple[object, bool]:
    fields: dict[str, object] = {
        "content": "The parser rejects empty input.",
        "author": "ada",
        "scope": Scope.TEAM,
        "source": "conversation:session-7",
        "repo": "acme/widgets",
        "path": "src/parser.py",
        "key": "parser-empty",
    }
    fields.update(overrides)
    return store.write(**fields)  # type: ignore[arg-type]


def test_write_search_and_read_round_trip(tmp_path) -> None:
    store = Store(tmp_path / "lore.sqlite", clock=Clock())
    memory, created = _write(
        store,
        start_line=10,
        end_line=12,
        revision="abc123",
        content_hash="ab" * 32,
    )
    assert created is True
    assert memory.author == "ada"
    assert memory.scope is Scope.TEAM
    assert memory.source == "conversation:session-7"
    assert memory.start_line == 10
    assert memory.end_line == 12
    assert memory.revision == "abc123"
    assert memory.content_hash == "ab" * 32
    assert memory.created_at == "2026-01-01T00:00:01+00:00"
    assert memory.updated_at == memory.created_at
    assert memory.retired_at is None

    found, truncated = store.search(caller="grace", repo="acme/widgets", path="src/parser.py")
    assert truncated is False
    assert [item.id for item in found] == [memory.id]
    assert store.read(caller="grace", memory_id=memory.id).content == memory.content


def test_private_is_author_only_and_team_and_org_are_shared(tmp_path) -> None:
    store = Store(tmp_path / "lore.sqlite")
    private, _ = _write(store, scope=Scope.PRIVATE, content="ada only", key="solo")
    team, _ = _write(store, scope=Scope.TEAM, content="team note", key="shared-team")
    org, _ = _write(store, scope=Scope.ORG, content="org note", key="shared-org")

    grace, _ = store.search(caller="grace")
    grace_ids = {item.id for item in grace}
    assert private.id not in grace_ids
    assert {team.id, org.id} <= grace_ids
    with pytest.raises(MemoryNotFound):
        store.read(caller="grace", memory_id=private.id)

    ada, _ = store.search(caller="ada", scope=Scope.PRIVATE)
    assert [item.id for item in ada] == [private.id]
    team_only, _ = store.search(caller="grace", scope=Scope.TEAM)
    assert [item.id for item in team_only] == [team.id]


def test_two_store_objects_share_one_file(tmp_path) -> None:
    path = tmp_path / "shared.sqlite"
    first = Store(path)
    memory, _ = _write(first, content="from ada's process")
    second = Store(path)
    found, _ = second.search(caller="grace", query="ADA'S")
    assert [item.id for item in found] == [memory.id]


def test_same_key_or_anchor_with_different_content_links_both(tmp_path) -> None:
    store = Store(tmp_path / "lore.sqlite")
    first, _ = _write(store, content="reject empty input")
    second, created = _write(store, content="allow empty input", author="grace", source="pr:18")
    assert created is True
    assert second.id != first.id
    again = store.read(caller="ada", memory_id=first.id)
    assert {(link.relation, link.memory_id) for link in again.links} == {("conflicts", second.id)}
    assert {(link.relation, link.memory_id) for link in second.links} == {("conflicts", first.id)}

    ranged, _ = _write(
        store,
        content="only lines 4-6",
        key=None,
        start_line=4,
        end_line=6,
        source="file:src/parser.py",
    )
    other_range, _ = _write(
        store,
        content="only lines 8-9",
        key=None,
        start_line=8,
        end_line=9,
        source="file:src/parser.py#other",
    )
    assert ranged.links == []
    assert other_range.links == []

    same_range, _ = _write(
        store,
        content="lines 4-6 changed",
        key=None,
        start_line=4,
        end_line=6,
        source="commit:abc",
    )
    assert {(link.relation, link.memory_id) for link in same_range.links} == {
        ("conflicts", ranged.id)
    }


def test_same_content_is_not_a_conflict_and_an_exact_repeat_is_reused(tmp_path) -> None:
    store = Store(tmp_path / "lore.sqlite")
    first, _ = _write(store, content="same words", source="conversation:one")
    second, created = _write(store, content="same words", source="conversation:two", author="grace")
    assert created is True
    assert second.links == []
    reread = store.read(caller="ada", memory_id=first.id)
    assert reread.links == []

    reused, created_again = _write(store, content="same words", source="conversation:one")
    assert created_again is False
    assert reused.id == first.id
    listed, _ = store.search(caller="ada")
    assert (
        len([item for item in listed if item.content == "same words" and item.author == "ada"]) == 1
    )


def test_replaces_keeps_both_rows_and_links_supersedes(tmp_path) -> None:
    store = Store(tmp_path / "lore.sqlite")
    original, _ = _write(store, content="first claim", key="claim")
    replacement, created = _write(
        store,
        content="second claim",
        key="claim",
        replaces=original.id,
        source="pr:19",
    )
    assert created is True
    relations = {(link.relation, link.memory_id) for link in replacement.links}
    assert ("supersedes", original.id) in relations
    assert ("conflicts", original.id) in relations
    older = store.read(caller="grace", memory_id=original.id)
    assert {(link.relation, link.memory_id) for link in older.links} >= {
        ("superseded_by", replacement.id),
        ("conflicts", replacement.id),
    }
    visible, _ = store.search(caller="grace")
    assert {original.id, replacement.id} <= {item.id for item in visible}


def test_private_conflict_ids_are_hidden_from_other_callers(tmp_path) -> None:
    store = Store(tmp_path / "lore.sqlite")
    private, _ = _write(store, scope=Scope.PRIVATE, content="ada's private claim", key="hidden-key")
    public, _ = _write(
        store, content="grace's team claim", author="grace", key="hidden-key", source="pr:4"
    )
    assert public.links == []
    ada_view = store.read(caller="ada", memory_id=private.id)
    assert {(link.relation, link.memory_id) for link in ada_view.links} == {
        ("conflicts", public.id)
    }
    with pytest.raises(MemoryNotFound):
        store.write(
            content="cannot replace what I cannot see",
            author="grace",
            scope=Scope.TEAM,
            source="pr:5",
            replaces=private.id,
        )


def test_update_overwrites_the_row_and_retire_hides_it_from_search(tmp_path) -> None:
    clock = Clock()
    store = Store(tmp_path / "lore.sqlite", clock=clock)
    memory, _ = _write(store, content="old text")
    updated = store.update(caller="ada", memory_id=memory.id, content="new text")
    assert updated.id == memory.id
    assert updated.content == "new text"
    assert updated.created_at == memory.created_at
    assert updated.updated_at == "2026-01-01T00:00:02+00:00"
    listed, _ = store.search(caller="grace", query="old text")
    assert listed == []
    found, _ = store.search(caller="grace", query="new text")
    assert [item.id for item in found] == [memory.id]

    with pytest.raises(AuthorOnly):
        store.update(caller="grace", memory_id=memory.id, content="nope")
    with pytest.raises(AuthorOnly):
        store.retire(caller="grace", memory_id=memory.id)

    retired = store.retire(caller="ada", memory_id=memory.id)
    assert retired.retired_at == "2026-01-01T00:00:03+00:00"
    again = store.retire(caller="ada", memory_id=memory.id)
    assert again.retired_at == retired.retired_at
    hidden, _ = store.search(caller="grace")
    assert hidden == []
    shown, _ = store.search(caller="ada", include_retired=True)
    assert [item.id for item in shown] == [memory.id]
    assert store.read(caller="grace", memory_id=memory.id).retired_at == retired.retired_at
    with pytest.raises(MemoryRetired):
        store.update(caller="ada", memory_id=memory.id, content="too late")

    rewritten, created = _write(store, content="old text")
    assert created is True
    assert rewritten.id != memory.id


def test_search_orders_by_updated_at_and_reports_truncation(tmp_path) -> None:
    store = Store(tmp_path / "lore.sqlite", clock=Clock())
    _write(store, content="one", key="k1")
    second, _ = _write(store, content="two", key="k2")
    third, _ = _write(store, content="three", key="k3")
    store.update(caller="ada", memory_id=second.id, content="two revised")
    page, truncated = store.search(caller="ada", limit=2)
    assert truncated is True
    assert [item.content for item in page] == ["two revised", "three"]
    with pytest.raises(ValueError, match="limit"):
        store.search(caller="ada", limit=0)


def test_rejects_a_path_that_escapes_the_checkout(tmp_path) -> None:
    store = Store(tmp_path / "lore.sqlite")
    with pytest.raises(ValueError, match="relative"):
        _write(store, path="../secret")
