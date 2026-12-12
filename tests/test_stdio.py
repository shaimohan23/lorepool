import asyncio
import sys
from pathlib import Path

from lorepool.staleness import REASON_CHANGED, REASON_DELETED
from mcp import Client, StdioServerParameters
from tests.support import commit_file, init_repo


def _server(
    db: Path | None, checkout: Path | None = None, cwd: Path | None = None
) -> StdioServerParameters:
    args = ["-m", "lorepool"]
    if db is not None:
        args.extend(["--db", str(db)])
    if checkout is not None:
        args.extend(["--checkout", str(checkout)])
    return StdioServerParameters(
        command=sys.executable, args=args, cwd=str(cwd) if cwd is not None else None
    )


def _write_args(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "content": "The parser rejects empty input.",
        "author": "ada",
        "scope": "team",
        "source": "conversation:session-7",
        "repo": "acme/widgets",
        "path": "src/parser.py",
        "key": "parser-empty",
    }
    payload.update(overrides)
    return payload


def test_stdio_session_lists_tools_and_calls_them(tmp_path: Path) -> None:
    db = tmp_path / "lore.sqlite"
    params = _server(db)

    async def check() -> None:
        async with Client(params, read_timeout_seconds=30) as client:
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
            assert info.structured_content is not None
            assert info.structured_content["persists_memories"] is True
            assert info.structured_content["database"] == str(db.resolve())

            written = await client.call_tool("write_memory", _write_args())
            assert written.is_error is False
            memory = written.structured_content["memory"]
            read = await client.call_tool(
                "read_memory", {"caller": "grace", "memory_id": memory["id"]}
            )
            assert read.is_error is False
            assert read.structured_content["content"] == memory["content"]

            updated = await client.call_tool(
                "update_memory",
                {"caller": "ada", "memory_id": memory["id"], "content": "Reject empty input."},
            )
            assert updated.is_error is False
            assert updated.structured_content["content"] == "Reject empty input."
            assert updated.structured_content["id"] == memory["id"]

            retired = await client.call_tool(
                "retire_memory", {"caller": "ada", "memory_id": memory["id"]}
            )
            assert retired.is_error is False
            assert retired.structured_content["retired_at"] is not None
            hidden = await client.call_tool("search_memories", {"caller": "grace"})
            assert hidden.structured_content["memories"] == []

    asyncio.run(check())


def test_two_stdio_sessions_share_team_memories_and_surface_conflicts(tmp_path: Path) -> None:
    db = tmp_path / "shared.sqlite"
    params = _server(db)

    async def check() -> None:
        async with Client(params, read_timeout_seconds=30) as ada:
            await ada.call_tool("write_memory", _write_args(content="reject empty input"))
            private = await ada.call_tool(
                "write_memory",
                _write_args(
                    content="ada's scratch note",
                    scope="private",
                    key="scratch",
                    source="conversation:ada-private",
                ),
            )
            assert private.is_error is False
            private_id = private.structured_content["memory"]["id"]
            async with Client(params, read_timeout_seconds=30) as grace:
                visible = await grace.call_tool("search_memories", {"caller": "grace"})
                assert visible.is_error is False
                bodies = visible.structured_content["memories"]
                assert [item["content"] for item in bodies] == ["reject empty input"]
                assert all(item["id"] != private_id for item in bodies)
                contradicting = await grace.call_tool(
                    "write_memory",
                    _write_args(
                        content="allow empty input",
                        author="grace",
                        source="pr:18",
                    ),
                )
                assert contradicting.is_error is False
                grace_id = contradicting.structured_content["memory"]["id"]
                relations = {
                    (link["relation"], link["memory_id"])
                    for link in contradicting.structured_content["memory"]["links"]
                }
                assert ("conflicts", bodies[0]["id"]) in relations
            shared = await ada.call_tool(
                "search_memories", {"caller": "ada", "key": "parser-empty"}
            )
            assert shared.is_error is False
            ids = {item["id"] for item in shared.structured_content["memories"]}
            assert grace_id in ids
            ada_row = next(
                item for item in shared.structured_content["memories"] if item["author"] == "ada"
            )
            assert ("conflicts", grace_id) in {
                (link["relation"], link["memory_id"]) for link in ada_row["links"]
            }
            still_private = await ada.call_tool(
                "read_memory", {"caller": "ada", "memory_id": private_id}
            )
            assert still_private.structured_content["scope"] == "private"

    asyncio.run(check())


def test_stdio_staleness_uses_a_temporary_git_checkout(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    init_repo(repo)
    relpath = "src/parser.py"
    sha = commit_file(repo, relpath, "print('v1')\n", "add parser")
    db = tmp_path / "lore.sqlite"
    params = _server(db, checkout=repo)

    async def check() -> None:
        async with Client(params, read_timeout_seconds=30) as client:
            written = await client.call_tool(
                "write_memory",
                _write_args(source="commit:" + sha),
            )
            assert written.is_error is False
            memory = written.structured_content["memory"]
            assert memory["revision"] == sha
            assert memory["content_hash"]
            assert memory["staleness"]["checked"] is True
            assert memory["staleness"]["possibly_stale"] is False

            (repo / relpath).write_text("print('v2')\n")
            changed = await client.call_tool(
                "search_memories", {"caller": "grace", "path": relpath}
            )
            assert changed.structured_content["memories"][0]["staleness"]["possibly_stale"] is True
            assert (
                changed.structured_content["memories"][0]["staleness"]["reason"] == REASON_CHANGED
            )

            (repo / relpath).unlink()
            deleted = await client.call_tool(
                "search_memories", {"caller": "grace", "path": relpath}
            )
            flag = deleted.structured_content["memories"][0]["staleness"]
            assert flag["possibly_stale"] is True
            assert flag["reason"] == REASON_DELETED

    asyncio.run(check())


def test_stdio_default_database_is_under_the_working_directory(tmp_path: Path) -> None:
    params = _server(None, cwd=tmp_path)

    async def check() -> None:
        async with Client(params, read_timeout_seconds=30) as client:
            info = await client.call_tool("server_info", {})
            assert info.is_error is False
            database = info.structured_content["database"]
            assert database == str((tmp_path / ".lorepool" / "lorepool.sqlite").resolve())
            written = await client.call_tool(
                "write_memory",
                _write_args(content="kept in the default file", key="default-db"),
            )
            assert written.is_error is False
        async with Client(params, read_timeout_seconds=30) as again:
            found = await again.call_tool(
                "search_memories", {"caller": "grace", "key": "default-db"}
            )
            assert found.structured_content["memories"][0]["content"] == "kept in the default file"

    asyncio.run(check())
    assert (tmp_path / ".lorepool" / "lorepool.sqlite").is_file()
