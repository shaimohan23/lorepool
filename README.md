# Lorepool

Lorepool is a research project aimed at ICSE 2028. It has two parts.

1. **The Lorepool server.** An MCP server that should collect what developers
   learn in separate AI sessions into one shared team memory. Each memory is
   tied to the code it describes, records where it came from, and has an access
   scope (`private`, `team`, or `org`). A memory should be flaggable as stale
   when that code changes. This repository contains a stub server named
   `lorepool`. It validates that record and does not store it.
2. **Lorepool-Bench.** A replayable benchmark to be built from real
   multi-author repository histories. It should test whether one developer's
   sessions help another developer's agent, and it should score staleness,
   conflicts, privacy leakage across scopes, and memory poisoning. Each
   simulated developer's work should be recorded once and reused for every
   memory setup. Scoring and replay are not implemented. What exists is an
   AIDev loader for finding candidate repositories, and a SWE-bench smoke test
   that checks the official Docker harness on one gold patch.

`docs/overview.md` is the short design note. Week 1 stops at the foundation
above.

**License.** This repository uses Apache-2.0 as a placeholder. **TODO:** the
project owner needs to confirm the license before anyone relies on it. The
file is `LICENSE`.

## Layout

```
lorepool/            MCP server stub and the memory record
lorepool_bench/      AIDev loader and SWE-bench smoke test
docs/overview.md     what the two parts are for
tests/               unit tests (no dataset download, no Docker)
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

The stub speaks MCP over stdio. The process waits for a client.

```bash
uv run lorepool
```

The same entry point is `uv run python -m lorepool`.

`server_info` describes the stub. `remember` checks content, repo, path,
revision, source, recorded_by, and scope, then returns the record with
`persisted: false`. `recall` returns no memories. Tests call these tools
in-process through the MCP Python SDK. A separate stdio client session is not
part of the test suite.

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
`main`. It does not download AIDev and it does not start Docker.
