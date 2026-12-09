import asyncio

from lorepool.server import mcp
from mcp import Client


def test_server_is_named_lorepool_and_does_not_persist() -> None:
    async def check() -> None:
        async with Client(mcp) as client:
            listed = await client.list_tools()
            names = {tool.name for tool in listed.tools}
            assert names == {"server_info", "remember", "recall"}
            info = await client.call_tool("server_info", {})
            assert info.is_error is False
            body = info.structured_content
            assert body is not None
            assert body["name"] == "lorepool"
            assert body["persists_memories"] is False
            assert body["scopes"] == ["private", "team", "org"]
            assert body["staleness"] == "not implemented"

    asyncio.run(check())


def test_remember_validates_and_does_not_persist() -> None:
    async def check() -> None:
        async with Client(mcp) as client:
            remembered = await client.call_tool(
                "remember",
                {
                    "content": "The parser rejects empty input.",
                    "repo": "acme/widgets",
                    "path": "src/parser.py",
                    "revision": "abc123",
                    "source": "session-7",
                    "recorded_by": "ada",
                    "scope": "private",
                },
            )
            assert remembered.is_error is False
            body = remembered.structured_content
            assert body is not None
            assert body["persisted"] is False
            assert body["memory"]["scope"] == "private"
            assert body["memory"]["revision"] == "abc123"
            assert body["memory"]["recorded_by"] == "ada"

            empty = await client.call_tool(
                "remember",
                {
                    "content": "   ",
                    "repo": "acme/widgets",
                    "path": "src/parser.py",
                    "revision": "abc123",
                    "source": "session-7",
                    "recorded_by": "ada",
                    "scope": "org",
                },
            )
            assert empty.is_error is True

            recalled = await client.call_tool(
                "recall", {"repo": "acme/widgets", "path": "src/parser.py"}
            )
            assert recalled.is_error is False
            recall_body = recalled.structured_content
            assert recall_body is not None
            assert recall_body["persisted"] is False
            assert recall_body["memories"] == []

    asyncio.run(check())


def test_recall_rejects_a_blank_repo() -> None:
    async def check() -> None:
        async with Client(mcp) as client:
            result = await client.call_tool("recall", {"repo": "  "})
            assert result.is_error is True

    asyncio.run(check())
