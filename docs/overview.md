# Lorepool

Lorepool is a research project aimed at ICSE 2028. It has two parts.

The server in this repository is a shared-memory MCP service. It stores
memories in a SQLite file and speaks MCP over stdio. Lorepool-Bench scoring
and the replay pipeline are not built. Those are the next steps.

## Lorepool server

Run it with [uv](https://docs.astral.sh/uv/) from this repository:

```bash
uv sync
uv run lorepool --db /absolute/path/to/lorepool.sqlite --checkout /absolute/path/to/repo
```

`uv run python -m lorepool` is the same process. It reads MCP JSON-RPC from
stdin and writes it to stdout. It does not print a banner. Do not write other
output to stdout.

`--db` is the SQLite file. It overrides `LOREPOOL_DB`. If both are unset, the
file is `./.lorepool/lorepool.sqlite` under the process working directory.
`--checkout` is a local git working tree used to hash files and to judge
staleness. It overrides `LOREPOOL_CHECKOUT`. If both are unset, file checks
are skipped.

This build does not open a port and does not use an external service. Each MCP
client starts its own process. Processes share context by opening the same
database file. Clients on different machines do not see each other unless they
share that file.

A generic stdio client entry looks like this. The `mcpServers` key is a common
shape; the file it goes in depends on the client.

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

`--checkout` may be omitted. Point every teammate at the same `--db` path.
Each person can pass their own checkout. Staleness is computed against that
working tree when a tool runs. It is not computed against a remote.

### What a memory holds

- `id`
- `content`
- `author`: a human or agent identity string, such as `ada` or `agent:cursor`
- `scope`: `private`, `team`, or `org`
- `source`: provenance, a free string such as `pr:18`, `commit:abc123`,
  `file:src/parser.py`, or `conversation:session-7`
- `created_at` and `updated_at` (UTC, ISO-8601). `retired_at` when retired
- optional anchor: `repo`, `path`, `start_line`, `end_line`, `revision`,
  `content_hash`
- optional `key`
- `links` to other memories
- `staleness` on each tool result

There is no `repo` scope. `repo` is the anchor's repository label, for example
`acme/widgets`. The week-1 names `private`, `team`, and `org` are unchanged.
`private` is the personal scope. `team` and `org` are both shared: every
caller of this database can read both. The labels can be filtered. They are
not different permissions yet. There is no membership list.

`author` on `write_memory`, and `caller` on the other tools, are whatever
string the client sends. The server does not authenticate them. A private
memory is visible only when `caller` equals the stored `author`. A missing id
and someone else's private id both come back as "memory not found".

The database file is not encrypted. The server hides private rows from other
MCP callers. Anyone who can read the file can read every row.

### Tools

`server_info` reports the server name, that memories are stored in SQLite, the
database path, the scopes, and how staleness is judged.

`write_memory` stores a new memory. It does not overwrite a different existing
memory. `content`, `author`, `scope`, and `source` are required.

`search_memories` returns memories this caller can see. Optional filters:
`scope`, `repo`, `path`, `key`, `author`, and `query` (a case-insensitive
substring of the content). Retired rows are omitted unless `include_retired`
is true. `limit` is 1 to 500, default 100, applied after the text filter.
`truncated` is true when more rows matched.

`read_memory` returns one memory by id if this caller can see it, including a
retired row.

`update_memory` overwrites fields on a row this caller authored. The previous
text is not kept. Omitted fields stay. It cannot clear an anchor or a key
back to empty, and it does not add or remove links. A retired row cannot be
updated. To keep both texts, call `write_memory` instead.

`retire_memory` sets `retired_at` on a row this caller authored. The row stays.
Search leaves it out unless `include_retired` is true. Retiring it again
returns the same row and does not change `retired_at`. There is no hard delete.

Only the author can update or retire. Another caller can still write a new
memory that links to a shared row.

### Anchors and staleness

`path` is relative to the checkout (`src/parser.py`). Absolute paths and `..`
are rejected. `start_line` and `end_line` are a 1-based inclusive range. Both
are set or both are omitted. The range is stored and returned. It is not part
of the hash: any byte change in the file counts.

`content_hash` is the sha256 hex digest of the file's raw bytes. It is not a
git blob id. `revision` is a commit id without spaces or `:`. When a checkout
is available and `path` is set, `write_memory` fills a missing hash from the
file and a missing revision from `git rev-parse HEAD`. A caller-supplied hash
or revision is kept. `git` is required only for that HEAD read and for the
revision comparison below. The hash itself does not need git.

On `search_memories`, `read_memory`, `update_memory`, `retire_memory`, and
`write_memory`, each result includes `staleness`:

- `checked: false` and `possibly_stale: null` when the memory has no path, no
  checkout was passed, the path escapes the checkout, or there is nothing to
  compare (no hash, and `git show <revision>:<path>` failed).
- `possibly_stale: true`, `reason: "deleted"` when the path is not a file in
  the checkout.
- `possibly_stale: true`, `reason: "changed"` when the bytes differ.
- `possibly_stale: false` when the bytes match.

If `content_hash` is stored, it is compared to the working-tree file. If it
is not stored and `revision` is, the working tree is compared to
`git show <revision>:<path>`. A matching hash wins over the revision, so a
commit that did not change this file does not mark the memory stale.

`possibly_stale` means the file is missing or its bytes differ from what was
recorded. It does not mean the memory's statement is false.

`update_memory` with `reanchor: true` refills an omitted hash from the current
file and an omitted revision from HEAD. The file must exist. Values you pass
are kept. A configured checkout is also used when the tool call omits
`checkout`.

### Conflicts

A new memory is linked, not written over an old one, when it shares a `key`,
or shares an anchor, and the content differs. The anchor matches only when
`repo`, `path`, and the line range all match. Two absent line ranges match.
A different line range is a different anchor, including a range that overlaps.
The link's `relation` is `conflicts` on both rows.

This is a structural match. It is not a judgment that the two statements
logically contradict. The same content is not linked. An exact repeat of an
active memory (same author, scope, source, content, anchor, key, revision,
and hash) returns that row with `created: false` instead of inserting another
copy. `replaces` skips that reuse: it always inserts, keeps the older row, and
adds `supersedes` on the new row and `superseded_by` on the old one. It does
not retire the old row. The same pair can carry both a conflict link and a
supersedes link.

A link to a memory this caller cannot see is omitted from the response. The
row is still stored. `update_memory` does not recompute links.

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
no replay runner, are implemented. They are the next milestone after this
server.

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

## Not in this build

- Authentication, encryption, and real team or org membership.
- A network server. Sharing is one SQLite file opened by several processes.
- Semantic contradiction detection, ranked search, and hard delete.
- Staleness limited to a line range, or detection of overlapping ranges.
- Lorepool-Bench scores and the recorded-once replay pipeline.
