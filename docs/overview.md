# Lorepool

Lorepool is a research project aimed at ICSE 2028. It has two parts. This
repository is the week-1 foundation: the shapes and entry points are real, and
the memory store, staleness checks, and benchmark scores are not built yet.

## Lorepool server

The server is an MCP (Model Context Protocol) service named `lorepool`. The
goal is a shared context that several developers can contribute to from their
own AI sessions. A later session, including one from a teammate, should be able
to use what earlier sessions learned.

Each memory is meant to carry three things:

- A code anchor: the repository, path, and revision the memory describes.
  When that code changes, the memory can be flagged stale. Staleness is not
  computed in this build.
- Provenance: where the memory came from (`source`) and who recorded it
  (`recorded_by`).
- An access scope: `private`, `team`, or `org`.

The week-1 server validates that record and returns it. `remember` sets
`persisted` to false. `recall` returns an empty list. There is no database.

## Lorepool-Bench

The benchmark should be built from real repository histories that have several
authors. It should test whether knowledge recorded in one developer's sessions
helps a different developer's agent. The scores it is meant to report are:

- staleness
- conflicts between memories
- privacy leakage across scopes
- memory poisoning

Each simulated developer's work should be recorded once, and every memory
setup should be scored against that same recording. None of those scores, and
no replay runner, are implemented yet.

What is implemented:

- An AIDev loader (`lorepool_bench.aidev`) that reads pull-request metadata
  from `hao-li/AIDev` and ranks repositories by distinct human authors and by
  agent pull requests. Those rankings are a way to find multi-developer
  histories. They are not a benchmark score.
- A SWE-bench smoke test (`lorepool_bench.swebench_smoke`) that asks the
  official Docker harness to apply one instance's gold patch and checks that
  the instance resolves. It checks that the evaluation stack runs. It is not a
  Lorepool-Bench task.

See the README for commands, dataset credit, and the Docker requirements.
