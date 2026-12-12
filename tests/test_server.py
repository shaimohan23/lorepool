import asyncio
from pathlib import Path

import pytest
from lorepool.server import configure, mcp, parse_args, paths_from_args, reset_runtime
from mcp import Client
from tests.support import tool_text


@pytest.fixture
def database(tmp_path: Path):
    runtime = configure(tmp_path / "lore.sqlite", None)
    yield runtime
    reset_runtime()


def test_paths_prefer_flags_over_the_environment(tmp_path: Path) -> None:
    args = parse_args(["--db", str(tmp_path / "flag.sqlite"), "--checkout", str(tmp_path)])
    db, checkout = paths_from_args(
        args,
        environ={"LOREPOOL_DB": "/env/db.sqlite", "LOREPOOL_CHECKOUT": "/env/checkout"},
        cwd=tmp_path,
    )
    assert db == tmp_path / "flag.sqlite"
    assert checkout == tmp_path

    default_db, default_checkout = paths_from_args(
        parse_args([]),
        environ={},
        cwd=tmp_path,
    )
    assert default_db == tmp_path / ".lorepool" / "lorepool.sqlite"
    assert default_checkout is None

    from_env, env_checkout = paths_from_args(
        parse_args([]),
        environ={"LOREPOOL_DB": "/env/db.sqlite", "LOREPOOL_CHECKOUT": str(tmp_path)},
        cwd=tmp_path,
    )
    assert from_env == Path("/env/db.sqlite")
    assert env_checkout == tmp_path
    with pytest.raises(ValueError, match="checkout"):
        paths_from_args(parse_args(["--checkout", " "]), environ={}, cwd=tmp_path)


def test_configure_rejects_a_checkout_that_is_not_a_directory(tmp_path: Path) -> None:
    missing = tmp_path / "missing"
    with pytest.raises(ValueError, match="checkout"):
        configure(tmp_path / "lore.sqlite", missing)
    reset_runtime()


def test_server_lists_tools_and_persists_a_memory(database) -> None:
    async def check() -> None:
        async with Client(mcp) as client:
            listed = await client.list_tools()
            names = {tool.name for tool in listed.tools}
            assert names == {
                "server_info",
                "write_memory",
                "search_memories",
                "read_memory",
                "update_memory",
                "retire_memory",
            }
            info = await client.call_tool("server_info", {})
            assert info.is_error is False
            body = info.structured_content
            assert body is not None
            assert body["name"] == "lorepool"
            assert body["persists_memories"] is True
            assert body["storage"] == "sqlite"
            assert body["database"] == str(database.store.path)
            assert body["scopes"] == ["private", "team", "org"]
            assert body["authentication"].startswith("none")

            empty = await client.call_tool(
                "write_memory",
                {
                    "content": "   ",
                    "author": "ada",
                    "scope": "team",
                    "source": "conversation:session-7",
                },
            )
            assert empty.is_error is True
            assert "content" in tool_text(empty)

            written = await client.call_tool(
                "write_memory",
                {
                    "content": "The parser rejects empty input.",
                    "author": "ada",
                    "scope": "team",
                    "source": "conversation:session-7",
                    "repo": "acme/widgets",
                    "path": "src/parser.py",
                },
            )
            assert written.is_error is False
            payload = written.structured_content
            assert payload is not None
            assert payload["created"] is True
            memory = payload["memory"]
            assert memory["author"] == "ada"
            assert memory["staleness"]["checked"] is False
            assert memory["staleness"]["possibly_stale"] is None
            assert memory["staleness"]["reason"] == "no checkout"

            found = await client.call_tool(
                "search_memories",
                {"caller": "grace", "repo": "acme/widgets"},
            )
            assert found.is_error is False
            found_body = found.structured_content
            assert found_body is not None
            assert [item["id"] for item in found_body["memories"]] == [memory["id"]]

    asyncio.run(check())


def test_reanchor_refills_the_hash_after_the_file_changes(tmp_path: Path) -> None:
    checkout = tmp_path / "tree"
    (checkout / "src").mkdir(parents=True)
    parser = checkout / "src" / "parser.py"
    parser.write_text("v1\n")
    configure(tmp_path / "lore.sqlite", checkout)

    async def check() -> None:
        async with Client(mcp) as client:
            written = await client.call_tool(
                "write_memory",
                {
                    "content": "Anchored to the parser.",
                    "author": "ada",
                    "scope": "team",
                    "source": "file:src/parser.py",
                    "repo": "acme/widgets",
                    "path": "src/parser.py",
                },
            )
            assert written.is_error is False
            body = written.structured_content
            assert body is not None
            memory = body["memory"]
            assert memory["content_hash"]
            assert memory["staleness"]["possibly_stale"] is False
            assert memory["revision"] is None

            parser.write_text("v2\n")
            stale = await client.call_tool("search_memories", {"caller": "grace"})
            assert stale.structured_content is not None
            assert stale.structured_content["memories"][0]["staleness"]["reason"] == "changed"

            refused = await client.call_tool(
                "update_memory",
                {
                    "caller": "ada",
                    "memory_id": memory["id"],
                    "path": "src/gone.py",
                    "reanchor": True,
                },
            )
            assert refused.is_error is True
            assert "missing" in tool_text(refused)

            refreshed = await client.call_tool(
                "update_memory",
                {"caller": "ada", "memory_id": memory["id"], "reanchor": True},
            )
            assert refreshed.is_error is False
            assert refreshed.structured_content is not None
            assert refreshed.structured_content["staleness"]["possibly_stale"] is False
            assert refreshed.structured_content["content_hash"] != memory["content_hash"]

    try:
        asyncio.run(check())
    finally:
        reset_runtime()
