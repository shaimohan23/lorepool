# Lorepool

Lorepool is a research project aimed at ICSE 2028. It has two parts.

1. **The Lorepool server.** An MCP server that stores what developers and their
   coding agents record, in one SQLite file, so a later session can read it.
   Each memory has an author, a scope (`private`, `team`, or `org`), provenance
   (`source`), and optional code anchor. Search results include a staleness
   flag when an anchored file has changed or is missing. A new memory that
   shares an anchor or key with a different existing memory keeps both and
   links them. The server does not score those links.
2. **Lorepool-Bench.** A replayable benchmark to be built from real
   multi-author repository histories. It should test whether one developer's
   sessions help another developer's agent, and it should score staleness,
   conflicts, privacy leakage across scopes, and memory poisoning. Each
   simulated developer's work should be recorded once and reused for every
   memory setup. Scoring and replay are not implemented. What exists is an
   AIDev loader for finding candidate repositories, and a SWE-bench smoke test
   that checks the official Docker harness on one gold patch.

`docs/overview.md` is the design note for the server and for what the
benchmark is meant to measure. Scoring and the replay pipeline are the next
steps. They are not in this tree.

**License.** This repository uses Apache-2.0 as a placeholder. **TODO:** the
project owner needs to confirm the license before anyone relies on it. The
file is `LICENSE`.

## Layout

```
lorepool/            MCP server, SQLite store, file staleness check
lorepool_bench/      AIDev loader and SWE-bench smoke test
docs/overview.md     what the server stores, and what the benchmark is for
tests/               unit tests and stdio sessions (no dataset download, no Docker)
```

## Setup

Python 3.11 or newer. [uv](https://docs.astral.sh/uv/) is the intended
installer. pip works if you install the project from this directory.

```bash
uv sync
```

That installs the server, the AIDev loader, and the dev tools (pytest, ruff).
The SWE-bench harness is optional:

```bash
uv sync --extra swebench
```

## Run the server

The server speaks MCP over stdio. The process waits for a client. It does not
print a banner, and it must not write anything else to stdout.

```bash
uv run lorepool --db /absolute/path/to/lorepool.sqlite --checkout /absolute/path/to/repo
```

The same entry point is `uv run python -m lorepool`.

`--db` is the SQLite file shared by every client. It overrides the
`LOREPOOL_DB` environment variable. If both are unset, the file is
`./.lorepool/lorepool.sqlite` under the process working directory. `--checkout`
is a local git working tree. It overrides `LOREPOOL_CHECKOUT`. Omit both the
flag and the variable to skip file checks. `--checkout` is optional on every
tool call as well, and that argument overrides the process default.

This build does not open a port. Each MCP client starts its own process.
Several processes see each other's `team` and `org` memories when they open
the same database file. Clients on different machines do not, unless they
share that file. The file is not encrypted. The server hides `private` rows
from other MCP callers. Anyone who can read the file can read every row.

### Register it with an MCP client

Clients differ in where this JSON lives. This is a generic stdio entry. The
`mcpServers` key is a common shape, not a promise that every client uses that
name. `--checkout` may be dropped. Every teammate should use the same `--db`
path. Each machine can pass its own checkout.

```json
{
  "mcpServers": {
    "lorepool": {
      "command": "uv",
      "args": [
        "run",
        "--directory",
        "/absolute/path/to/lorepool",
        "lorepool",
        "--db",
        "/absolute/path/to/shared/lorepool.sqlite",
        "--checkout",
        "/absolute/path/to/the/git/checkout"
      ]
    }
  }
}
```

There are no accounts. `write_memory` stores the `author` string you pass.
The other tools take `caller`. Use the same string for the same person, for
example `ada` or `agent:cursor`. A `private` memory is returned only when
`caller` equals that author. `team` and `org` are both readable by every
caller of this database. The two labels can be filtered. They are not
different permissions in this build. There is no `repo` scope. `repo` is an
anchor field, such as `acme/widgets`.

### Tools

`server_info` reports the server name, that memories are stored in SQLite,
the database path, the scopes, and how staleness is judged.

`write_memory` stores a new memory. Required: `content`, `author`, `scope`
(`private`, `team`, or `org`), and `source` (provenance, a free string such as
`pr:18`, `commit:abc123`, `file:src/parser.py`, or `conversation:session-7`).
Optional: `repo`, `path`, `start_line`, `end_line`, `revision`, `content_hash`,
`key`, `replaces`, and `checkout`. It does not overwrite a different existing
memory.

`search_memories` returns memories this caller can see, each with a staleness
flag. Filters `scope`, `repo`, `path`, `key`, and `author` are exact. `query`
is a case-insensitive substring of the content. Retired rows are omitted
unless `include_retired` is true. `limit` is 1 to 500, default 100, and it is
applied after the text filter. `truncated` is true when more rows matched.
The text filter is not a ranked search. It walks the caller's visible rows in
this process, then applies `limit`.

`read_memory` returns one memory by id if this caller can see it, including a
retired row. A missing id and another author's private id both return
"memory not found".

`update_memory` overwrites fields on a row this caller authored. The previous
text is not kept. Omitted fields stay. It cannot clear an anchor or a key, it
does not add or remove links, and it cannot update a retired row. To keep both
texts, call `write_memory`. `reanchor: true` refills an omitted hash from the
current file and an omitted revision from HEAD. That file must exist.

`retire_memory` sets `retired_at` on a row this caller authored. The row stays
in the database. Search leaves it out unless `include_retired` is true.
Retiring it again returns the same row and does not change `retired_at`. There
is no hard delete. Only the author can update or retire. Another caller can
still write a new memory that links to a shared row.

### Anchors, staleness, and conflicts

`path` is relative to the checkout, such as `src/parser.py`. Absolute paths
and `..` are rejected. `start_line` and `end_line` are a 1-based inclusive
range. Set both or neither. The range is not part of the hash.

`content_hash` is the sha256 hex digest of the file's raw bytes. It is not a
git blob id. `revision` is a commit id without spaces or `:`. On write, if a
checkout is set and `path` is set, a missing hash is filled from the file and
a missing revision is filled from `git rev-parse HEAD`. A value you pass is
kept. `git` is used for that HEAD read and for the revision comparison below.
Comparing a stored hash does not need git.

Each tool result includes `staleness`:

- `checked` false and `possibly_stale` null when there is no path, no
  checkout, the path escapes the checkout, or there is nothing to compare.
- `possibly_stale` true and `reason` `deleted` when the path is not a file.
- `possibly_stale` true and `reason` `changed` when the bytes differ.
- `possibly_stale` false when the bytes match.

A stored hash is compared to the working-tree file. If there is no hash and
there is a revision, the working tree is compared to
`git show <revision>:<path>`. A matching hash is enough, so a later commit
that did not change this file does not mark the memory stale. `possibly_stale`
means the file is missing or its bytes differ from what was recorded. It does
not mean the memory's statement is false.

A new memory is linked, not written over an old one, when the content differs
and it shares a `key`, or it shares an anchor. The anchor matches only when
`repo`, `path`, and the line range all match. Two memories with no line range
match each other. A different line range does not, even if the ranges overlap.
Both rows stay. Each result lists the other id with `relation` `conflicts`.
The same content is not a conflict. An exact repeat of an active memory
returns that row with `created` false. `replaces` always inserts, keeps the
older row, and adds `supersedes` on the new row and `superseded_by` on the old
one. It does not retire the old row. The same pair can have both link types.
A link to a memory this caller cannot see is left out of the response. The
match is structural. It is not a judgment that the two statements contradict.

`docs/overview.md` records the same behavior, including the limits above.

## AIDev loader

The loader reads the [AIDev](https://huggingface.co/datasets/hao-li/AIDev)
dataset from the Hugging Face Hub (`hao-li/AIDev`). It streams `agent`,
`user`, and `repo_url` from `all_pull_request.parquet` with range reads. It
does not download patches, and it does not write the dataset into this
repository. Do not commit a Hugging Face cache or a parquet download.

The dataset card license is CC-BY-4.0. That license requires attribution.
Cite the dataset authors when you use it:

> Hao Li, Haoxiang Zhang, and Ahmed E. Hassan. *The Rise of AI Teammates in
> Software Engineering (SE) 3.0*. arXiv:2507.15003.
> https://arxiv.org/abs/2507.15003

Files and patches inside the source repositories keep those repositories'
own licenses. CC-BY-4.0 on the dataset card does not relicense them. The
loader prints the license field it reads from the dataset card, the resolved
commit, and the citation above.

```bash
uv run python -m lorepool_bench.aidev
uv run python -m lorepool_bench.aidev --revision main --top 15
uv run python -m lorepool_bench.aidev --json
```

`--revision` is a Hub branch, tag, or commit. The default is `main`. The
report resolves that name to a commit SHA before reading, and the counts are
whatever that file contains on that read. They are not copied from the dataset
card.

A human author, in this loader, is a pull-request login that does not end in
`[bot]` and is not the Copilot account `copilot`. AIDev's card describes
Copilot, Devin, and Google Jules pull requests as opened by the agent account;
Devin and Google Jules already use the `[bot]` suffix. The card's developer
column can still differ from this count: it reports 0 developers for Copilot
and Devin, and the full pull-request table includes Copilot rows whose login
is not `copilot` (the card says the `copilot` author filter is applied on the
popular subset, because a `copilot/` branch prefix can match other pull
requests). Repositories are ranked by distinct human authors and by agent
pull requests. A replay candidate is a repository with at least two distinct
human authors, ranked by agent pull requests. That cutoff is chosen by the
loader. It is not a column in AIDev.

The loader needs network access to the Hugging Face Hub. It is not part of CI.

## SWE-bench smoke test

The script runs the official harness on one SWE-bench Lite instance, applying
the instance's gold patch, and exits 0 only when that instance is listed in
`resolved_ids`.

```bash
uv sync --extra swebench
uv run python -m lorepool_bench.swebench_smoke
```

That launches, from the current directory:

```bash
python -m swebench.harness.run_evaluation \
  --dataset_name SWE-bench/SWE-bench_Lite \
  --split test \
  --predictions_path gold \
  --instance_ids sympy__sympy-20590 \
  --max_workers 1 \
  --timeout 1800 \
  --run_id lorepool-gold-smoke
```

`sympy__sympy-20590` is the instance the SWE-bench quickstart uses to check a
gold patch, on the harness default dataset `SWE-bench/SWE-bench_Lite`. The
script then looks for the harness summary. SWE-bench 5.0.2 writes
`gold.lorepool-gold-smoke.json` in the working directory and per-instance
logs under `logs/run_evaluation/lorepool-gold-smoke/gold/sympy__sympy-20590/`.
A later harness checkout writes `logs/evaluation/<run_id>/results.json`. The
script accepts either file. Logs and `gold.*.json` are gitignored.

Requirements:

- Docker, with a running daemon (`docker info` must succeed). The harness
  builds or pulls a container per instance.
- The `swebench` extra installed.
- Disk and memory. The SWE-bench README recommends an x86_64 machine with at
  least 120GB of free storage, 16GB of RAM, and 8 CPU cores for evaluation.
  One instance needs less than a full run, but it still needs room for that
  instance's image. This repository does not record a measured image size.

Exit codes: 0 when the instance resolved, 1 when the harness ran and the
instance did not resolve (or the report was missing), 2 when Docker or the
`swebench` package is missing. Exit 2 is not a pass. CI does not run this
script. If you cannot run Docker, the script is still the command to use
later; do not fill in a result by hand.

## Tests and lint

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

GitHub Actions runs those three commands on pull requests and on pushes to
`main`. It does not download AIDev and it does not start Docker. The pytest
run starts the `lorepool` process over stdio and, for the file checks, builds
a temporary git repository. Those tests need `git` on `PATH`. They do not need
a network service.
