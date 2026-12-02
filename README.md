# agentmemory-web-ingest

A standalone service that crawls blog posts and technical articles, distils them with an
LLM, and writes the distilled knowledge into [agentmemory](https://github.com/) so that
coding agents recall it semantically.

This repository is the **producer** side. agentmemory owns indexing, vectorisation and
retrieval; this service owns fetching, extraction and writing. The two talk over HTTP
only (MCP Streamable HTTP), so the service can run on a different host from the
agentmemory daemon.

Requires Python 3.11+. Published as a PyPI package named `agentmemory-web-ingest`.

## Status

**Design approved, implementation not started.** The full design document is the
contract for the implementation and lives at
[`docs/superpowers/specs/2026-12-02-web-knowledge-ingest-design.md`](docs/superpowers/specs/2026-12-02-web-knowledge-ingest-design.md).

Read it before writing code — it records the measured findings that constrain the
design (in particular why key-point deduplication must run locally before writing, and
why the source URL belongs in `concepts` rather than in `content`).

## Planned shape

```
feedreader -> fetcher -> extractor -> distiller -> dedupgate -> writer -> agentmemory
```

| Module | Responsibility |
|---|---|
| `feedreader` | Fetch and parse RSS/Atom into feed entries |
| `fetcher` | HTTP GET a URL; enforces timeout, size cap, content type |
| `extractor` | HTML to clean main text, title and canonical URL (`trafilatura`) |
| `distiller` | Main text to a summary plus N key points, via an OpenAI-compatible LLM |
| `dedupgate` | Pure, dependency-free: drops key points too similar to a sibling |
| `jaccard` | Faithful port of agentmemory's `jaccardSimilarity`, including the CJK-bigram path |
| `writer` | Writes memories over MCP (`mem::remember`) |
| `store` | SQLite record of ingested URLs, content hashes and memory ids |
| `scheduler` | Polls feeds on an interval; picks up ad-hoc URL requests |
| `config` | Environment parsing and validation |
| `cli` | `argparse` entry point |

The `dedupgate` is deliberately pure and dependency-free — it is the one place where a
silent correctness bug would corrupt the corpus. `jaccard` is a separate module
because it is a direct port of another project's function and must be verifiable
against it on its own.

Runtime dependencies: `feedparser`, `trafilatura`, `httpx`.

## Command line

```
agentmemory-web-ingest run              # start the scheduler loop (daemon mode)
agentmemory-web-ingest ingest <url>     # ingest one URL now, in the foreground
agentmemory-web-ingest status           # print the store's contents
```

`ingest` is the manual path for "a URL I found by hand". `run` is the scheduled path
for feeds.

## Configuration

All configuration is environment variables, read once at startup. Service-specific
variables are prefixed `WEB_INGEST_`; the `AGENTMEMORY_*` variables keep their names
because they refer to the agentmemory daemon's own settings. See the
[Configuration](docs/superpowers/specs/2026-12-02-web-knowledge-ingest-design.md#configuration)
table in the design document for the full list and defaults. The required ones are:

| Variable | Meaning |
|---|---|
| `AGENTMEMORY_SECRET` | Bearer token for the agentmemory MCP endpoint (required) |
| `LLM_BASE_URL` | OpenAI-compatible endpoint base for the distillation LLM |
| `LLM_API_KEY` | Key for the distillation LLM |
| `LLM_MODEL` | Model id for the distillation LLM |
| `WEB_INGEST_FEEDS` | Comma-separated feed URLs, or a path to a JSON file of feed descriptors |

## State

The local SQLite store lives at `~/.agentmemory-web-ingest/state.db` by default. Two
variables control it:

| Variable | Default | Meaning |
|---|---|---|
| `WEB_INGEST_STATE_DIR` | `~/.agentmemory-web-ingest` | Directory holding the local state. Created on startup if absent. |
| `WEB_INGEST_STATE_DB` | `state.db` inside `WEB_INGEST_STATE_DIR` | SQLite file name. An absolute path is used as-is and overrides the directory. |

Separating the directory from the file name means a container only needs one volume
mounted: point `WEB_INGEST_STATE_DIR` at it and everything the service persists lands
inside.

```
docker run -v web-ingest-state:/var/lib/agentmemory-web-ingest \
  -e WEB_INGEST_STATE_DIR=/var/lib/agentmemory-web-ingest ...
```

## Licence

TBD
