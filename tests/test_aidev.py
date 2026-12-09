from lorepool_bench.aidev import (
    REPLAY_MIN_HUMAN_AUTHORS,
    author_kind,
    format_summary,
    repo_slug,
    summarize_records,
)


def _sample_records() -> list[dict[str, object]]:
    widgets = "https://api.github.com/repos/acme/widgets"
    solo = "https://api.github.com/repos/acme/solo"
    other = "https://github.com/acme/other"
    return [
        {"agent": "OpenAI_Codex", "user": "alice", "repo_url": widgets},
        {"agent": "OpenAI_Codex", "user": "bob", "repo_url": widgets},
        {"agent": "Copilot", "user": "copilot", "repo_url": widgets},
        {"agent": "Devin", "user": "devin-ai-integration[bot]", "repo_url": solo},
        {"agent": "Cursor", "user": "carol", "repo_url": solo},
        {"agent": "Cursor", "user": "alice", "repo_url": other},
        {"agent": "Cursor", "user": None, "repo_url": other},
        {"agent": "Cursor", "user": "dave[bot]", "repo_url": None},
    ]


def test_repo_slug_reads_api_and_web_urls() -> None:
    assert repo_slug("https://api.github.com/repos/acme/widgets") == "acme/widgets"
    assert repo_slug("https://github.com/acme/other") == "acme/other"
    assert repo_slug("https://api.github.com/repos/acme/widgets/") == "acme/widgets"


def test_author_kind_excludes_bots_and_the_copilot_account() -> None:
    assert author_kind("alice") == ("human", "alice")
    assert author_kind("notcopilot") == ("human", "notcopilot")
    assert author_kind("Copilot") == ("agent_account", "Copilot")
    assert author_kind("devin-ai-integration[bot]")[0] == "agent_account"
    assert author_kind(None) == ("missing", "")
    assert author_kind("  ") == ("missing", "")


def test_summary_counts_humans_repos_and_replay_candidates() -> None:
    summary = summarize_records(_sample_records(), top=10)
    assert summary.pull_requests == 8
    assert summary.repositories == 3
    assert summary.human_authors == 3
    assert summary.missing_user_prs == 1
    assert summary.missing_repo_prs == 1
    assert summary.excluded_author_prs == 3
    assert summary.excluded_author_logins == 3

    by_agent = {row.agent: row for row in summary.agents}
    assert by_agent["OpenAI_Codex"].pull_requests == 2
    assert by_agent["OpenAI_Codex"].human_authors == 2
    assert by_agent["Copilot"].human_authors == 0
    assert by_agent["Devin"].repositories == 1
    assert by_agent["Cursor"].pull_requests == 4
    assert by_agent["Cursor"].human_authors == 2
    assert by_agent["Cursor"].repositories == 2
    assert [row.agent for row in summary.agents] == [
        "Cursor",
        "OpenAI_Codex",
        "Copilot",
        "Devin",
    ]

    assert summary.top_by_human_authors[0].repo == "acme/widgets"
    assert summary.top_by_human_authors[0].human_authors == 2
    assert summary.top_by_human_authors[0].agent_prs == 3
    assert summary.top_by_agent_prs[0].repo == "acme/widgets"
    assert [row.repo for row in summary.replay_candidates] == ["acme/widgets"]
    assert REPLAY_MIN_HUMAN_AUTHORS == 2

    text = format_summary(summary)
    assert "pull requests: 8" in text
    assert "human authors: 3" in text
    assert "acme/widgets" in text
    assert "copilot" in text
    assert "dave[bot]" in text


def test_same_human_on_two_repos_is_one_author() -> None:
    summary = summarize_records(
        [
            {
                "agent": "Cursor",
                "user": "alice",
                "repo_url": "https://github.com/acme/a",
            },
            {
                "agent": "Cursor",
                "user": "alice",
                "repo_url": "https://github.com/acme/b",
            },
            {
                "agent": "Copilot",
                "user": "copilot",
                "repo_url": "https://github.com/acme/a",
            },
        ]
    )
    assert summary.human_authors == 1
    assert summary.repositories == 2
    assert summary.replay_candidates == ()
    assert summary.top_by_human_authors[0].human_authors == 1
