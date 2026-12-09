"""Load AIDev pull-request metadata and print summary statistics.

The dataset is ``hao-li/AIDev`` on the Hugging Face Hub (dataset-card license
CC-BY-4.0). This module streams three columns of ``all_pull_request.parquet``
(``agent``, ``user``, ``repo_url``) with HTTP range reads. It does not download
patches and it does not write the dataset into the repository.

Human authors are GitHub logins on those pull requests, excluding accounts
whose login ends in ``[bot]`` and the Copilot account ``copilot``. AIDev's
dataset card uses the same idea: Copilot, Devin, and Google Jules pull
requests are opened by the agent account, while other agents' pull requests
are opened by a human login. Devin and Google Jules already match ``[bot]``.

A repository is a replay candidate when it has at least two distinct human
authors. That threshold is a filter chosen here, not a column in the dataset.
Rankings are computed from the rows that were actually read.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass

DATASET_ID = "hao-li/AIDev"
DATASET_URL = "https://huggingface.co/datasets/hao-li/AIDev"
PARQUET_FILE = "all_pull_request.parquet"
COLUMNS = ("agent", "user", "repo_url")
CITATION = (
    "Hao Li, Haoxiang Zhang, and Ahmed E. Hassan, "
    "arXiv:2507.15003 (https://arxiv.org/abs/2507.15003)"
)
# Chosen here so "multi-developer" has an explicit cutoff. Not a dataset field.
REPLAY_MIN_HUMAN_AUTHORS = 2
DEFAULT_TOP = 15
_REPOS_MARKER = "/repos/"


@dataclass(frozen=True)
class RepoStats:
    repo: str
    agent_prs: int
    human_authors: int


@dataclass(frozen=True)
class AgentStats:
    agent: str
    pull_requests: int
    repositories: int
    human_authors: int


@dataclass(frozen=True)
class AIDevSummary:
    dataset: str
    dataset_url: str
    requested_revision: str
    resolved_revision: str
    license: str | None
    citation: str
    pull_requests: int
    repositories: int
    human_authors: int
    missing_user_prs: int
    missing_repo_prs: int
    excluded_author_prs: int
    excluded_author_logins: int
    top_excluded_authors: tuple[tuple[str, int], ...]
    agents: tuple[AgentStats, ...]
    top_by_human_authors: tuple[RepoStats, ...]
    top_by_agent_prs: tuple[RepoStats, ...]
    replay_candidates: tuple[RepoStats, ...]
    metadata_rows: int | None = None

    @property
    def row_count_matches_metadata(self) -> bool | None:
        if self.metadata_rows is None:
            return None
        return self.pull_requests == self.metadata_rows


class _AgentAcc:
    def __init__(self) -> None:
        self.prs = 0
        self.repos: set[str] = set()
        self.humans: set[str] = set()


def repo_slug(repo_url: str) -> str:
    """Return ``owner/name`` from a GitHub API or web URL."""
    url = repo_url.strip()
    marker = url.find(_REPOS_MARKER)
    if marker != -1:
        slug = url[marker + len(_REPOS_MARKER) :].strip("/")
        slug = slug.split("?", 1)[0].split("#", 1)[0]
        if slug:
            return slug
    parts = [part for part in url.split("/") if part]
    if len(parts) >= 2:
        return "/".join(parts[-2:])
    return url


def author_kind(user: object) -> tuple[str, str]:
    """Classify a pull-request login.

    Returns ``("human", login)``, ``("agent_account", login)``, or
    ``("missing", "")``.
    """
    if not isinstance(user, str):
        return "missing", ""
    login = user.strip()
    if not login:
        return "missing", ""
    if login.endswith("[bot]") or login.casefold() == "copilot":
        return "agent_account", login
    return "human", login


def summarize_records(
    records: Iterable[Mapping[str, object]],
    *,
    top: int = DEFAULT_TOP,
    dataset: str = DATASET_ID,
    dataset_url: str = DATASET_URL,
    requested_revision: str = "",
    resolved_revision: str = "",
    license_id: str | None = None,
    metadata_rows: int | None = None,
) -> AIDevSummary:
    """Summarize an iterable of mappings with ``agent``, ``user``, and ``repo_url``."""
    rows = ((record.get("agent"), record.get("user"), record.get("repo_url")) for record in records)
    return summarize_rows(
        rows,
        top=top,
        dataset=dataset,
        dataset_url=dataset_url,
        requested_revision=requested_revision,
        resolved_revision=resolved_revision,
        license_id=license_id,
        metadata_rows=metadata_rows,
    )


def summarize_rows(
    rows: Iterable[tuple[object, object, object]],
    *,
    top: int = DEFAULT_TOP,
    dataset: str = DATASET_ID,
    dataset_url: str = DATASET_URL,
    requested_revision: str = "",
    resolved_revision: str = "",
    license_id: str | None = None,
    metadata_rows: int | None = None,
) -> AIDevSummary:
    if top < 1:
        raise ValueError("top must be at least 1")

    pull_requests = 0
    missing_user_prs = 0
    missing_repo_prs = 0
    excluded_author_prs = 0
    humans: set[str] = set()
    repo_prs: dict[str, int] = {}
    repo_humans: dict[str, set[str]] = {}
    agents: dict[str, _AgentAcc] = {}
    excluded: dict[str, int] = {}

    for agent, user, repo_url in rows:
        pull_requests += 1
        agent_name = (
            agent.strip() if isinstance(agent, str) and agent.strip() else "(missing agent)"
        )
        agent_acc = agents.get(agent_name)
        if agent_acc is None:
            agent_acc = _AgentAcc()
            agents[agent_name] = agent_acc
        agent_acc.prs += 1

        slug: str | None = None
        if isinstance(repo_url, str) and repo_url.strip():
            slug = repo_slug(repo_url)
            repo_prs[slug] = repo_prs.get(slug, 0) + 1
            agent_acc.repos.add(slug)
        else:
            missing_repo_prs += 1

        kind, login = author_kind(user)
        if kind == "missing":
            missing_user_prs += 1
            continue
        if kind == "agent_account":
            excluded_author_prs += 1
            excluded[login] = excluded.get(login, 0) + 1
            continue
        humans.add(login)
        agent_acc.humans.add(login)
        if slug is not None:
            bucket = repo_humans.get(slug)
            if bucket is None:
                bucket = set()
                repo_humans[slug] = bucket
            bucket.add(login)

    def repo_stats(slug: str) -> RepoStats:
        authors = repo_humans.get(slug)
        return RepoStats(
            repo=slug,
            agent_prs=repo_prs[slug],
            human_authors=0 if authors is None else len(authors),
        )

    by_humans = sorted(
        repo_prs,
        key=lambda slug: (
            -len(repo_humans.get(slug, ())),
            -repo_prs[slug],
            slug,
        ),
    )
    by_prs = sorted(
        repo_prs,
        key=lambda slug: (
            -repo_prs[slug],
            -len(repo_humans.get(slug, ())),
            slug,
        ),
    )
    candidates = [
        slug for slug, authors in repo_humans.items() if len(authors) >= REPLAY_MIN_HUMAN_AUTHORS
    ]
    candidates.sort(key=lambda slug: (-repo_prs[slug], -len(repo_humans[slug]), slug))

    agent_rows = [
        AgentStats(
            agent=name,
            pull_requests=acc.prs,
            repositories=len(acc.repos),
            human_authors=len(acc.humans),
        )
        for name, acc in agents.items()
    ]
    agent_rows.sort(key=lambda row: (-row.pull_requests, row.agent))

    excluded_rows = sorted(excluded.items(), key=lambda item: (-item[1], item[0]))

    return AIDevSummary(
        dataset=dataset,
        dataset_url=dataset_url,
        requested_revision=requested_revision,
        resolved_revision=resolved_revision,
        license=license_id,
        citation=CITATION,
        pull_requests=pull_requests,
        repositories=len(repo_prs),
        human_authors=len(humans),
        missing_user_prs=missing_user_prs,
        missing_repo_prs=missing_repo_prs,
        excluded_author_prs=excluded_author_prs,
        excluded_author_logins=len(excluded),
        top_excluded_authors=tuple(excluded_rows[:top]),
        agents=tuple(agent_rows),
        top_by_human_authors=tuple(repo_stats(slug) for slug in by_humans[:top]),
        top_by_agent_prs=tuple(repo_stats(slug) for slug in by_prs[:top]),
        replay_candidates=tuple(repo_stats(slug) for slug in candidates[:top]),
        metadata_rows=metadata_rows,
    )


def format_summary(summary: AIDevSummary) -> str:
    """Plain-text report. Counts come only from ``summary``."""
    license_text = summary.license if summary.license else "(not present on the dataset card)"
    lines = [
        "AIDev summary",
        f"dataset: {summary.dataset}",
        f"url: {summary.dataset_url}",
        f"requested revision: {summary.requested_revision or '(not set)'}",
        f"resolved revision: {summary.resolved_revision or '(not set)'}",
        f"dataset-card license: {license_text}",
        f"citation: {summary.citation}",
        "table: all_pull_request.parquet",
        "columns read: agent, user, repo_url",
        (
            "human author: a pull-request login that does not end in [bot] "
            'and is not the Copilot account "copilot" (case-insensitive)'
        ),
        (
            f"replay candidate: a repository with at least {REPLAY_MIN_HUMAN_AUTHORS} "
            "distinct human authors, ranked by agent pull requests "
            "(threshold chosen by this loader)"
        ),
        "",
        f"pull requests: {summary.pull_requests}",
        f"repositories: {summary.repositories}",
        f"human authors: {summary.human_authors}",
        f"pull requests with no user login: {summary.missing_user_prs}",
        f"pull requests with no repository URL: {summary.missing_repo_prs}",
        (
            f"pull requests by excluded agent accounts: {summary.excluded_author_prs} "
            f"across {summary.excluded_author_logins} logins"
        ),
    ]
    if summary.metadata_rows is not None:
        lines.append(f"parquet metadata rows: {summary.metadata_rows}")
        if summary.row_count_matches_metadata:
            lines.append("row count matches parquet metadata: yes")
        else:
            lines.append("row count matches parquet metadata: no")
    lines.append("")
    lines.append("agents:")
    if not summary.agents:
        lines.append("  (none)")
    for agent in summary.agents:
        lines.append(
            f"  {agent.pull_requests:10d} PRs  {agent.repositories:8d} repos  "
            f"{agent.human_authors:8d} humans  {agent.agent}"
        )
    lines.extend(
        _repo_section(
            "repositories with the most distinct human authors:", summary.top_by_human_authors
        )
    )
    lines.extend(
        _repo_section("repositories with the most agent pull requests:", summary.top_by_agent_prs)
    )
    lines.extend(
        _repo_section(
            "replay candidates (at least "
            f"{REPLAY_MIN_HUMAN_AUTHORS} human authors, most agent pull requests):",
            summary.replay_candidates,
        )
    )
    lines.append("")
    lines.append("most common excluded agent-account logins:")
    if not summary.top_excluded_authors:
        lines.append("  (none)")
    for login, count in summary.top_excluded_authors:
        lines.append(f"  {count:10d} PRs  {login}")
    lines.append("")
    lines.append(
        "Source repository contents keep their own licenses. "
        "This report did not download patches or commit the dataset."
    )
    return "\n".join(lines)


def _repo_section(title: str, rows: tuple[RepoStats, ...]) -> list[str]:
    lines = ["", title]
    if not rows:
        lines.append("  (none)")
        return lines
    for row in rows:
        lines.append(f"  {row.human_authors:6d} humans  {row.agent_prs:8d} PRs  {row.repo}")
    return lines


def summary_to_json(summary: AIDevSummary) -> str:
    return json.dumps(asdict(summary), indent=2)


def _quiet_hub_logs() -> None:
    for name in ("huggingface_hub", "httpx", "httpcore", "filelock", "urllib3"):
        logging.getLogger(name).setLevel(logging.ERROR)


def _license_from_card(card: object) -> str | None:
    if card is None:
        return None
    value: object
    if isinstance(card, dict):
        value = card.get("license")
    else:
        value = getattr(card, "license", None)
        if value is None and hasattr(card, "get"):
            value = card.get("license")  # type: ignore[attr-defined]
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def resolve_revision(revision: str) -> tuple[str, str | None]:
    """Return the commit SHA and the dataset-card license for ``revision``."""
    from huggingface_hub import HfApi

    info = HfApi().dataset_info(DATASET_ID, revision=revision)
    sha = info.sha
    if not sha:
        raise RuntimeError(f"Hugging Face did not return a commit SHA for {DATASET_ID}@{revision}")
    return sha, _license_from_card(info.card_data)


def iter_pull_requests(
    resolved_revision: str,
) -> tuple[Iterable[tuple[object, object, object]], int | None]:
    """Stream ``(agent, user, repo_url)`` rows. The iterable closes the remote file."""
    import pyarrow.parquet as pq
    from huggingface_hub import HfFileSystem

    filesystem = HfFileSystem()
    path = f"datasets/{DATASET_ID}@{resolved_revision}/{PARQUET_FILE}"
    handle = filesystem.open(path, "rb")
    try:
        parquet = pq.ParquetFile(handle)
    except Exception:
        handle.close()
        raise
    metadata_rows = parquet.metadata.num_rows if parquet.metadata is not None else None

    def rows() -> Iterable[tuple[object, object, object]]:
        seen = 0
        try:
            for batch in parquet.iter_batches(batch_size=200_000, columns=list(COLUMNS)):
                data = batch.to_pydict()
                agent_col = data["agent"]
                user_col = data["user"]
                repo_col = data["repo_url"]
                for index in range(batch.num_rows):
                    seen += 1
                    yield agent_col[index], user_col[index], repo_col[index]
                print(f"read {seen:,} pull requests", file=sys.stderr, flush=True)
        finally:
            handle.close()

    return rows(), metadata_rows


def load_summary(revision: str = "main", *, top: int = DEFAULT_TOP) -> AIDevSummary:
    """Stream AIDev pull-request metadata from the Hub and summarize it."""
    _quiet_hub_logs()
    resolved, license_id = resolve_revision(revision)
    print(
        f"Reading {DATASET_ID}@{resolved} {PARQUET_FILE} columns {', '.join(COLUMNS)}",
        file=sys.stderr,
        flush=True,
    )
    rows, metadata_rows = iter_pull_requests(resolved)
    return summarize_rows(
        rows,
        top=top,
        requested_revision=revision,
        resolved_revision=resolved,
        license_id=license_id,
        metadata_rows=metadata_rows,
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Print summary statistics for the AIDev dataset (hao-li/AIDev)."
    )
    parser.add_argument(
        "--revision",
        default="main",
        help="Hugging Face dataset revision (branch, tag, or commit). Default: main.",
    )
    parser.add_argument(
        "--top",
        type=int,
        default=DEFAULT_TOP,
        help=f"How many repositories to list in each ranking. Default: {DEFAULT_TOP}.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print the summary as JSON instead of text.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.top < 1:
        print("top must be at least 1", file=sys.stderr)
        return 2
    summary = load_summary(args.revision, top=args.top)
    if args.json:
        print(summary_to_json(summary))
    else:
        print(format_summary(summary))
    if summary.row_count_matches_metadata is False:
        print(
            "Refusing to report success: aggregated pull requests "
            f"({summary.pull_requests}) do not match parquet metadata "
            f"({summary.metadata_rows}).",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
