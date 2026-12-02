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

**Implemented.** The full design document is the contract the implementation follows and
lives at
[`docs/superpowers/specs/2026-12-02-web-knowledge-ingest-design.md`](docs/superpowers/specs/2026-12-02-web-knowledge-ingest-design.md).

Read it before changing the code — it records the measured findings that constrain the
design (in particular why key-point deduplication must run locally before writing, and
why the source URL belongs in `concepts` rather than in `content`).

## Shape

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
| `writer` | Writes memories over MCP (`add_memory`) |
| `store` | SQLite: the subscription list, plus ingested feed URLs, content hashes and memory ids |
| `scheduler` | Polls the subscriptions on their intervals |
| `pipeline` | Runs one article end to end: fetch → extract → distil → gate → write |
| `webapp` | Single-page server for submitting a URL by hand and managing subscriptions |
| `urlguard` | Rejects URLs pointing at private, loopback and link-local addresses |
| `auth` | Token comparison, sessions and login rate limiting |
| `config` | Environment and TOML parsing, merge, validation |
| `cli` | `argparse` entry point |

The `dedupgate` is deliberately pure and dependency-free — it is the one place where a
silent correctness bug would corrupt the corpus. `jaccard` is a separate module
because it is a direct port of another project's function and must be verifiable
against it on its own.

Runtime dependencies: `feedparser`, `trafilatura`, `httpx`.

## Development

```bash
python -m venv .venv
./.venv/Scripts/python -m pip install -e ".[dev]"
./.venv/Scripts/python -m pytest
```

The suite runs without a running agentmemory; the end-to-end test in
`tests/test_end_to_end.py` is skipped unless `AGENTMEMORY_URL` and
`AGENTMEMORY_SECRET` are set.

## Command line

```
agentmemory-web-ingest run              # start the scheduler loop (daemon mode)
agentmemory-web-ingest ingest <url>     # ingest a single URL now, in the foreground
agentmemory-web-ingest web              # start the web page on loopback
agentmemory-web-ingest feeds            # list the subscriptions
agentmemory-web-ingest feeds add <url>  # add a subscription
agentmemory-web-ingest feeds remove <url> # remove a subscription
agentmemory-web-ingest status           # print the store's contents
agentmemory-web-ingest config           # print the resolved configuration
```

`ingest` is the manual path for "a URL I found by hand". `run` is the scheduled path
for feeds. `web` serves the same manual path as a page, plus subscription management.
`config` prints each setting's value and where it came from (`environment`,
`file: <path>`, or `default`), with secrets redacted.

## The web page

A single page on `http://127.0.0.1:8787` for submitting a URL and managing the
subscription list:

```
┌──────────────────────────────────────────────┐
│  Web Knowledge Ingest                        │
│                                              │
│  URL [______________________] [ 抓取 ]        │
│                                              │
│  ✓ 标题：Some article title                   │
│    3 个要点已写入 agentmemory                 │
├──────────────────────────────────────────────┤
│  订阅 (3)                                    │
│                                              │
│  https://example.com/feed.xml      [编辑][删除]│
│    30 min · config · 上次轮询 12:04 · 正常    │
│                                              │
│  https://blog.example.org/rss.xml   [编辑][删除]│
│    60 min · web · 上次轮询 12:01 · 正常       │
│                                              │
│  + 添加订阅                                   │
└──────────────────────────────────────────────┘
```

Built on `http.server` from the standard library: no framework, no build step, no new
dependency.

### Authentication

The page requires a token. There is no unauthenticated mode — the page writes
memories and edits the subscription list, so access to it is access to the operator's
knowledge base.

```
$ agentmemory-web-ingest web
✓ listening on 127.0.0.1:8787
✓ generated token at ~/.agentmemory-web-ingest/web-token (mode 0600)
```

If a token is not supplied, one is generated and written to the state directory with
mode `0600`; read it to log in. To supply your own, use `WEB_INGEST_WEB_TOKEN` or
`WEB_INGEST_WEB_TOKEN_FILE`. As with the other secrets, the token may not appear in
the TOML configuration file.

The server binds to `127.0.0.1` by default; set `WEB_INGEST_WEB_HOST` to change it.
The container image sets it to `0.0.0.0`, because inside a container a
loopback-bound service is unreachable from the host however the port is mapped.

Manually submitted URLs are checked before any connection is made: loopback, private
and link-local addresses are rejected, as are non-HTTP schemes. The check runs again
on the resolved address, so a hostname or a redirect cannot reach an address the
guard rejected. Feed URLs are operator-configured and are not subject to this check.

## Subscriptions

The subscription list lives in the local store and is editable through the page or
the `feeds` subcommands. The configuration file's `ingest.feeds` is an **import
source**, not the list itself:

- A feed in the configuration that is not in the store is added on startup.
- A feed already in the store is left alone — an edit made through the page survives
  a restart.
- A feed removed from the configuration is not unsubscribed; removal is an explicit
  act.

Removing a subscription stops the polling but keeps the records of the articles it
produced. Re-adding the feed then resumes where it left off: articles whose content
is unchanged are skipped without calling the LLM. Nothing is deleted from
agentmemory — removing ingested knowledge remains an operator action against
agentmemory directly.

## Docker

```
docker build -t agentmemory-web-ingest .

docker run -d \
  --name web-ingest \
  -p 8787:8787 \
  -v web-ingest-state:/var/lib/agentmemory-web-ingest \
  -e AGENTMEMORY_URL=http://10.0.0.5:3111 \
  -e AGENTMEMORY_SECRET_FILE=/run/secrets/agentmemory_secret \
  -e LLM_BASE_URL=https://api.example.com/v1 \
  -e LLM_API_KEY_FILE=/run/secrets/llm_key \
  -e LLM_MODEL=gpt-4o-mini \
  -e WEB_INGEST_WEB_TOKEN_FILE=/run/secrets/web_token \
  agentmemory-web-ingest run --with-web
```

The image is a multi-stage build: the compiler and headers stay in the builder
stage, and the runtime stage carries only the virtualenv and the shared libraries.
The service runs as an unprivileged user.

`/var/lib/agentmemory-web-ingest` is the only path the container writes to, and it
is declared as a volume — one volume covers the SQLite store and the generated web
token, and the store survives container replacement.

Secrets are mounted as files rather than passed as environment variables, because an
environment variable is visible in `docker inspect`.

The image's healthcheck runs `agentmemory-web-ingest healthcheck`, which performs
the agentmemory authentication handshake. It checks the daemon rather than the web
page because agentmemory is the dependency the service cannot work without — and
because `run` mode starts no web server.

## Configuration

Configuration is resolved once at startup from three sources, in descending priority:

1. Environment variables
2. A TOML configuration file, named by `WEB_INGEST_CONFIG`
3. Built-in defaults

Environment variables alone are sufficient — the file is optional and is the right
home for a deployment's shape (endpoints, model, feed list, intervals), while the
environment is the right home for what differs per process and for secret injection.
Every TOML key has exactly one environment-variable equivalent; the full mapping
table is in the
[Configuration](docs/superpowers/specs/2026-12-02-web-knowledge-ingest-design.md#configuration)
section of the design document.

```toml
# /etc/agentmemory-web-ingest/config.toml

[agentmemory]
url = "http://127.0.0.1:3111"
project = "web-knowledge"

[llm]
base_url = "https://api.example.com/v1"
model = "gpt-4o-mini"
timeout = 120

[ingest]
feeds = ["https://example.com/feed.xml"]
feed_poll_interval = 1800
dedup_threshold = 0.7

[state]
dir = "/var/lib/agentmemory-web-ingest"
```

Unknown sections and unknown keys are startup errors, so a typo like
`dedup_treshold` fails loudly instead of silently running on the default threshold.

### Secrets

`AGENTMEMORY_SECRET` and `LLM_API_KEY` are secrets. Each may be supplied either in
the environment or in a file named by the matching `*_FILE` variable, whose contents
are the secret:

```toml
[llm]
api_key_file = "/run/secrets/llm_key"
```

The file form keeps the secret out of `docker inspect` and `kubectl describe pod`.
When both forms are set, the file wins and the shadowed variable is logged.

**A secret value may not appear in the TOML file** — `[agentmemory].secret` and
`[llm].api_key` are rejected as unknown keys. The configuration file is meant to be
committed, mounted from a ConfigMap, or readable while debugging, so it must be safe
to read. Only the environment and mounted secret files carry values that must not be.

The required settings are:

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

## Releasing

Pushing a version tag builds the distributions, builds and pushes the image, and
creates a GitHub Release with the wheel and sdist attached:

```bash
# The tag is the version. It must match the version in pyproject.toml —
# the workflow fails if they disagree. The `v` prefix is optional: both
# `v0.2.0` and `0.2.0` trigger the workflow and produce the same image tags.
sed -i 's/^version = ".*"/version = "0.2.0"/' pyproject.toml
git add pyproject.toml
git commit -m "Release 0.2.0"
git tag v0.2.0
git push origin main --tags
```

What that produces:

- `agentmemory_web_ingest-0.2.0-py3-none-any.whl` and the sdist, attached to
  the GitHub Release
- `ghcr.io/flowerbirds/agentmemory-web-ingest:0.2.0`, `:0.2` and `:latest`

The same release can be run by hand from the Actions tab with a `tag` input.

No secrets are needed: the image is pushed with the automatic `GITHUB_TOKEN` and
the release is created with the same token.

The `ci` workflow runs on every push and pull request — the tests on Python 3.11
and 3.12, the lint, and a build of the image. It does not push anything.

## Licence

Apache-2.0. See [LICENSE](LICENSE).
