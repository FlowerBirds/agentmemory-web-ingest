# agentmemory-web-ingest

A standalone service that crawls blog posts and technical articles, distils them with an
LLM, and writes the distilled knowledge into [agentmemory](https://github.com/) so that
coding agents recall it semantically.

This repository is the **producer** side. agentmemory owns indexing, vectorisation and
retrieval; this service owns fetching, extraction and writing. The two talk over HTTP
only (MCP Streamable HTTP), so the service can run on a different host from the
agentmemory daemon.

## Status

**Design approved, implementation not started.** The full design document is the
contract for the implementation and lives at
[`docs/superpowers/specs/2026-12-02-web-knowledge-ingest-design.md`](docs/superpowers/specs/2026-12-02-web-knowledge-ingest-design.md).

Read it before writing code — it records the measured findings that constrain the
design (in particular why key-point deduplication must run locally before writing, and
why the source URL belongs in `concepts` rather than in `content`).

## Planned shape

```
FeedReader -> Fetcher -> Extractor -> Distiller -> DedupGate -> Writer -> agentmemory
```

| Module | Responsibility |
|---|---|
| `feedreader` | Fetch and parse RSS/Atom into feed entries |
| `fetcher` | HTTP GET a URL; enforces timeout, size cap, content type |
| `extractor` | HTML to clean main text, title and canonical URL (`trafilatura`) |
| `distiller` | Main text to a summary plus N key points, via an OpenAI-compatible LLM |
| `dedupgate` | Pure, dependency-free: drops key points too similar to a sibling |
| `writer` | Writes memories over MCP (`mem::remember`) |
| `store` | SQLite record of ingested URLs, content hashes and memory ids |
| `scheduler` | Polls feeds on an interval; picks up ad-hoc URL requests |

The `dedupgate` is deliberately pure and dependency-free — it is the one place where a
silent correctness bug would corrupt the corpus.

## Configuration

All configuration is environment variables, read once at startup. See the
[Configuration](docs/superpowers/specs/2026-12-02-web-knowledge-ingest-design.md#configuration)
table in the design document for the full list and defaults. The required ones are:

| Variable | Meaning |
|---|---|
| `AGENTMEMORY_SECRET` | Bearer token for the agentmemory MCP endpoint (required) |
| `LLM_BASE_URL` | OpenAI-compatible endpoint base for the distillation LLM |
| `LLM_API_KEY` | Key for the distillation LLM |
| `LLM_MODEL` | Model id for the distillation LLM |
| `FEEDS` | Comma-separated feed URLs, or a path to a JSON file of feed descriptors |

## Licence

TBD
