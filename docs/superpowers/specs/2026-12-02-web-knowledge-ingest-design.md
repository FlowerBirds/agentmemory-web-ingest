# agentmemory-web-ingest — Design

**Date:** 2026-12-02
**Status:** Design approved for implementation
**Name:** `agentmemory-web-ingest`
**Implementation language:** Python 3.11+ (separate repository — this document is the contract, not the code)

## Goal

A standalone service that crawls blog posts and technical articles, distils them with an
LLM, and writes the distilled knowledge into agentmemory so that coding agents recall it
semantically. agentmemory owns indexing, vectorisation and retrieval; this service owns
fetching, extraction and writing.

The service is a **producer**, not part of agentmemory. It talks to agentmemory over HTTP
only (MCP Streamable HTTP endpoint), so it can run on a different host from the agentmemory
daemon.

## Naming and distribution

**Name:** `agentmemory-web-ingest` — a PyPI package and the repository name.

**Separate repository.** The service has no code dependency on agentmemory; the only
coupling is the HTTP contract described in "Interaction with agentmemory". Keeping it out
of the agentmemory repository means agentmemory's npm-based release gate is unaffected, and
the service versions on its own schedule.

This also keeps the naming honest about scope. agentmemory's own packages are published
under the `@agentmemory/*` npm scope (`@agentmemory/mcp`, `@agentmemory/fs-watcher`,
`@agentmemory/pi`) and live inside the agentmemory repository under `packages/` or
`integrations/`. This service is neither: it is a Python program with a different release
train, so it uses a PyPI-style name without the npm scope. The name still leads with
`agentmemory-` because that is what a user searching for "how do I feed articles into
agentmemory" will type.

**Naming rationale.** `web-ingest` follows the pattern of agentmemory's existing
`fs-watcher`: a connector named for its source (`fs`, `web`) and its action (`watcher`,
`ingest`). It deliberately avoids `scraper` and `crawler`, which would suggest the
service produces raw page data rather than distilled memories.

### Release

A version tag drives the release. The tag is the version: pushing `v0.2.0` publishes
agentmemory-web-ingest 0.2.0. The tag must match the version in `pyproject.toml`, and
the workflow fails if they disagree — a mismatch would publish a package whose name
says one version and whose contents say another.

A release produces:

- A wheel and an sdist, attached to a GitHub Release.
- A container image pushed to GHCR as `ghcr.io/<owner>/agentmemory-web-ingest`, tagged
  with the version, the major.minor, and `latest`.

The distributions are **not** published to PyPI. The wheel is a release asset, so
installing it means downloading it from the release page rather than `pip install`.
That keeps the release free of a PyPI API token, and the name is not claimed on PyPI
until it is actually published there.

**Licence:** Apache-2.0, matching agentmemory. The `LICENSE` file is shipped inside
the distributions.

## Scope

### In scope

- RSS/Atom feed polling (the primary input).
- Ad-hoc single-URL ingestion (a URL the operator discovered by hand), requested
  through the CLI or the web page.
- LLM distillation of an article into one summary memory plus N key-point memories.
- Writing those memories to agentmemory over MCP JSON-RPC.
- Local deduplication of key points before writing, so that one article's points never
  supersede each other.
- Idempotent re-crawl: re-ingesting a changed feed article updates the previous
  memories instead of duplicating them.
- A local store recording what has been ingested, so a feed poll can skip unchanged
  articles.
- A local web page for requesting a single URL by hand and for managing the
  subscription list.

### Out of scope

- Site crawling (following links from a seed URL). Single-URL fetch only.
- Search-result discovery.
- Any modification to the agentmemory repository. The service is a client.
- Prompt injection defence beyond the stated trust model (see "Security and trust").
- Multi-user features on the web page: no accounts, no per-user state, no history. The
  page is a single-operator tool bound to loopback.
- Persisting manually submitted URLs. See "Manual ingestion".

## Decisions

| # | Decision | Rationale |
|---|---|---|
| D1 | Write via MCP Streamable HTTP (`POST /agentmemory/mcp`) | Same underlying function as REST `/remember`, but language-agnostic and accepts comma-separated `concepts`/`files` strings. Requires agentmemory >= 0.9.34. |
| D2 | Co-located with agentmemory (direct `127.0.0.1:3111`) | The REST port binds loopback only (`src/cli/compose-project.ts:344`), so cross-host access must go through the viewer proxy, which has a 10 s upstream timeout (`src/viewer/server.ts:483`) that is too tight for a cold embedding provider. |
| D3 | Every write uses `mem::remember` (via `tools/call`) | Keeps supersession, TTL, auditing and `origin` stamping identical to agent-authored memories. The `/import` bulk path is deliberately not used: it bypasses supersession and cannot coexist with `/remember` for the same corpus. |
| D4 | 2-5 key points per article, plus one summary | Fewer, richer points beat many thin ones. The corpus exists to serve a coding agent: a point of 150 characters that restates a conclusion is worth nothing, while a point of 1000 characters carries the API names, the code and the design reasoning an agent needs. Measured: the same article produced points of 107-136 characters under the old wording and 949-1019 characters under the current one. The deduplication gate is unaffected — the similarity between the sibling points measured 0.150, against a threshold of 0.7. |
| D5 | The source URL goes in both the `concepts` and the `content` | The URL was kept out of the `content` because it is identical text shared by every key point, and at the time the points were about 150 characters, so the URL was a third of the text and pushed the within-article Jaccard over the 0.7 supersession threshold. The points are now 800-1500 characters, and the URL is a single token to agentmemory's tokeniser, so it cannot dominate the comparison. Measured: adding the URL moved the similarity from 0.145 to 0.168, against a threshold of 0.7. The `concepts` keep the `source:<url>` convention, so nothing is lost on the search side. See "Supersession safety". |
| D6 | Every memory carries a prefix identifying its article and role | The prefix lets a re-crawl find and supersede its own predecessor, and separates sibling points on ASCII bodies. It cannot separate siblings on CJK bodies — see "Root cause". |
| D7 | A local deduplication gate runs before writing, and is the primary separation mechanism | Measured: no prefix scheme can separate two key points whose CJK bodies are near-identical, because agentmemory tokenises CJK as character bigrams. The gate guarantees the invariant that agentmemory does not. |
| D8 | The LLM is used for distillation only | agentmemory already owns summarisation and consolidation for its own observations. Two LLM pipelines over the same corpus produce conflicting abstractions. |
| D9 | Configuration comes from environment variables and an optional TOML file; a secret may be given in any of the three | A container's configuration is assembled from several places — a mounted config file, one environment variable per secret, a volume for the state. A TOML file is the right home for a deployment's shape; the environment is the right home for what differs per process and for secret injection. A secret may also be written inline in the TOML file, which is the convenient form for a local deployment where one file holds everything. The `*_file` form takes precedence over both, because a mounted secret file is the one that does not leak into `docker inspect` or `kubectl describe pod`. Parsed with `tomllib`, which is stdlib from 3.11 — no new dependency. |
| D10 | The state directory is configured separately from the state file | A container needs exactly one volume mounted. Separating the directory from the file name means one volume covers the database and anything added later, while a developer can still point a single variable at an exact path. |
| D11 | Manually submitted URLs are not persisted | The operator has the URL in hand and wants it ingested now; the content ends up in agentmemory, which is the durable store. A local record of the request would be a second, redundant copy that no one reads. The consequence is accepted deliberately: submitting the same URL twice writes two memory sets, and the second does not supersede the first, because the slug is re-derived from the title each time rather than reused from the store. Feed articles keep the full local record, because for them the store is what makes an unchanged article skippable. |
| D12 | The web page is a single page served over loopback, with no framework beyond the standard library | The page has one input and one result. A framework would add a dependency and a build step to a service whose point is that it is a small producer. `http.server` with `ThreadingHTTPServer` is enough. The cost is that the HTML is assembled by string formatting, which is acceptable at this size and is contained in one module. |
| D13 | The web page refuses to fetch private and loopback addresses | The page accepts a URL typed by a human, and the service runs on a host with a reachable agentmemory daemon and a secret. Without a check, the page would let a request reach `127.0.0.1:3111`, the cloud metadata endpoint, or the container's own network — turning the service into a proxy for the host's internal services. The check applies to manual ingestion only; feed URLs are operator-configured and trusted. |
| D14 | The store is the authoritative subscription list; the configuration file only imports into it | The subscription list must be editable at runtime and must survive a restart without being overwritten. If the configuration file were the definition of the list, a feed deleted through the page would come back on the next start, and there would be no way to remove a subscription. Making the store authoritative and the configuration an import source lets the page own the list while the configuration still works as a way to add feeds declaratively. |
| D15 | Deleting a subscription tombstones the row instead of deleting it | Without a tombstone, a subscription deleted through the page would be re-imported at the next start, because the configuration still lists it. The tombstone is what makes a deletion durable. It is not a graveyard — removed rows are excluded from every query and have no undelete UI, because re-adding a feed from the page is the same operation. |
| D16 | Deleting a subscription keeps the articles it produced | Re-adding a feed must not re-ingest articles already in the store. Supersession on re-ingest depends on the slug being reused from the `articles` table, so deleting those rows alongside the subscription would produce a second set of memories for content already ingested. Nothing is deleted from agentmemory either — removing ingested knowledge remains an operator action against agentmemory directly. |
| D17 | The web page requires a token; there is no unauthenticated mode | The page is not a viewer — it writes memories and edits the subscription list, so a request to it is an action on the operator's knowledge base. The token, not the bind address, is what keeps the page from being exposed: a container that publishes the port, or a tunnel or port-forward added without anyone revisiting the threat model, is exactly the case the token has to cover. Requiring one makes the exposure deliberate rather than accidental. |
| D18 | The web token is generated and stored with mode 0600 when not supplied | A token long enough to be unguessable is not something an operator should have to invent, and "always authenticated" must not degrade into "always authenticated with a token you made up". Generating one keeps the rule without adding a step that produces a weak token. The file is the operator's to read, and it lives in the state directory alongside the store. |

## Architecture

```
                 ┌──────────────────────────────────────────┐
                 │  agentmemory-web-ingest (Python 3.11+)  │
                 │                                          │
  RSS/Atom ──────▶│  1. feedreader    parse feed → entries   │
                 │  2. fetcher       GET entry.link          │
  ad-hoc URL ───▶│  3. extractor    HTML → main text         │
                 │  4. distiller    LLM → summary + points   │
                 │  5. dedupgate    drop near-duplicate pts  │
                 │  6. writer       MCP JSON-RPC → agentmemory│
                 │  7. store        SQLite: seen URLs, hashes│
                 └──────────────────────────────────────────┘
                     ▲                    │ HTTP (JSON-RPC)
                     │                    ▼
       ┌─────────────┴──────────┐  ┌──────────────────────────────────┐
       │  web page (loopback)   │  │ agentmemory (127.0.0.1:3111)       │
       │  GET  /                │  │   POST /agentmemory/mcp            │
       │  POST /ingest          │  │   tools/call → mem::remember       │
       └────────────────────────┘  │   → BM25 + vector index + graph    │
                                  └──────────────────────────────────┘
```

Each stage is a separate module with a single responsibility and a typed interface.
The pipeline is a pure function of (entry, config) → (memories written, report); the
only stateful component is the store.

### Module boundaries

| Module | Responsibility | Depends on |
|---|---|---|
| `feedreader` | Fetch and parse RSS/Atom into `FeedEntry(title, link, published, guid)` | network |
| `fetcher` | HTTP GET a URL, return the body; `fetch_html` accepts HTML and `fetch_feed` accepts XML; both enforce timeout, size cap and content-type; pin the connection to the validated address and re-check every redirect hop | network, urlguard |
| `extractor` | HTML → clean main text + title + canonical URL | `trafilatura` |
| `distiller` | main text → `Distillation(summary, points[], concepts[], topics[])` | LLM client |
| `dedupgate` | `Distillation` → filtered `Distillation`; drops points too similar to a sibling | none (pure) |
| `writer` | `Distillation` → agentmemory memory writes | MCP client |
| `store` | SQLite: the subscription list, which URLs were ingested, content hash, ingest timestamp | disk |
| `scheduler` | Poll the subscriptions on their intervals | feedreader, store |
| `pipeline` | Runs one article through fetch → extract → distil → gate → write; returns a report | fetcher, extractor, distiller, dedupgate, writer |
| `webapp` | Serves the single-page UI over loopback; ingests a URL and manages subscriptions | pipeline, store |
| `urlguard` | Rejects URLs pointing at private, loopback and link-local addresses | none (pure) |

The `dedupgate` is deliberately pure and dependency-free: it is the one place where a
silent correctness bug would corrupt the corpus, so it must be unit-testable without
network, LLM or agentmemory.

`pipeline` is separated from `scheduler` and `webapp` so that both entry points run
the identical sequence. The scheduler decides *what* to ingest and when; the web page
decides *what* to ingest and asks for it now. Neither owns the steps themselves, so
a change to the ingestion sequence cannot land in one path and miss the other.

`urlguard` is pure and dependency-free for the same reason as `dedupgate`: it is a
correctness boundary, and it must be testable without a network.

### Python project layout

```
agentmemory-web-ingest/
├── pyproject.toml
├── README.md
├── Dockerfile
├── .dockerignore
├── src/
│   └── agentmemory_web_ingest/
│       ├── __init__.py
│       ├── __main__.py        # python -m agentmemory_web_ingest
│       ├── cli.py             # argparse entry point: run, ingest, web, feeds, ...
│       ├── config.py          # env + TOML parsing, merge, validation
│       ├── feedreader.py
│       ├── fetcher.py
│       ├── extractor.py
│       ├── distiller.py
│       ├── dedupgate.py       # pure; no I/O imports
│       ├── jaccard.py         # faithful port of agentmemory's jaccardSimilarity
│       ├── urlguard.py        # pure; rejects private/loopback targets
│       ├── pipeline.py        # one article end to end
│       ├── writer.py          # MCP JSON-RPC client
│       ├── store.py           # SQLite
│       ├── scheduler.py
│       ├── webapp.py          # loopback single-page server
│       └── templates.py       # the page's HTML
└── tests/
```

`jaccard.py` is a separate module from `dedupgate.py` because it is a direct port of
another project's function and must be verifiable against it on its own.

`config.py` resolves the three configuration sources and validates the merged
result. It is the only module that reads the environment or the configuration file,
so every other module receives an already-validated settings object and never has to
ask where a value came from.

**Runtime dependencies:** `feedparser`, `trafilatura`, `httpx`. **Development
dependencies:** `pytest`, `pytest-asyncio`, `respx` (HTTP mocking).

**Entry point:** `agentmemory-web-ingest` console script, with subcommands:

| Command | Purpose |
|---|---|
| `run` | Start the scheduler loop (the daemon mode) |
| `ingest <url>` | Ingest a single URL now, in the foreground, and print the report |
| `web` | Start the web page on loopback. Requires a token; generates one if none is supplied |
| `feeds` | List the subscriptions — the CLI counterpart of the page's list |
| `feeds add <url>` | Add a subscription |
| `feeds remove <url>` | Remove a subscription |
| `status` | Print the store's contents: feeds, articles ingested, failures |
| `config` | Print the resolved configuration with secrets redacted, and where each value came from |
| `healthcheck` | Check that agentmemory is reachable and the credentials work; exit non-zero if not |

`ingest` is the manual path for "a URL I found by hand". `run` is the scheduled path for
feeds. `web` serves the same manual path as a page, plus the subscription management
the `feeds` subcommands provide. `config` exists because a container's configuration
is assembled from several places — a mounted config file, an environment variable per
secret, a volume mount for the state — and an operator needs to see what the process
actually resolved without reading every source. It prints each setting's value and its
origin (`environment`, `file: /etc/.../config.toml`, or `default`), with secret values
replaced by a placeholder.

`healthcheck` is the container's health probe. It performs the agentmemory
authentication handshake and exits zero if the daemon is reachable and the
credentials are accepted, non-zero otherwise. It checks the dependency the service
cannot work without, rather than the web page — in `run` mode no web server is
listening, and a probe that required one would report the container unhealthy
while it was doing its actual job.

The `feeds` subcommands and the page's subscription list are two front ends over the
same store operations. The CLI is the scriptable path — it is what a provisioning
script uses — and the page is the interactive one. Neither owns the logic; the store
does, and the web page's endpoints call exactly the methods the `feeds` subcommands
call.

## Data flow

### Per-article ingestion

1. **Select.** The scheduler produces a list of `FeedEntry` objects to process: feed items
   whose URL is not in the store. Manual requests come from the CLI or the web page
   and bypass this step entirely — they name their own single URL, and they are always
   processed.

   The check is on the URL, not on the feed's GUID. A feed lists its recent articles on
   every poll, so most of what it returns has been seen; without the check every cycle
   re-reads and re-distils the whole feed, at an LLM call per article per cycle.

   The check is on the URL rather than on the content hash because the content hash is
   only known after the article has been fetched and extracted — by which time the
   LLM call has been spent. The URL is known from the feed alone.

   A URL in the store is final, whether the article was ingested or judged irrelevant.
   Re-reading it would reach the same conclusion at the same cost.

   A skipped article does not use up the cycle's quota: the limit is on the work done,
   not on the entries looked at, so a feed full of old articles cannot starve the new
   ones.

   An article syndicated to two feeds is one article. It is processed once, and the
   second feed's copy is skipped — writing it twice would write the memories twice, and
   the second write would supersede the first.
2. **Fetch.** `fetcher` GETs the entry link. Rejects non-HTML content types and bodies
   above `WEB_INGEST_MAX_HTML_BYTES` (default 5 MB). Retries transient failures with backoff;
   permanent failures (404, 410, 403) are recorded and skipped.

   The feed itself is fetched by `fetch_feed`, not `fetch_html`. A feed is XML —
   `application/xml`, `application/rss+xml` or `application/atom+xml` — so a
   fetcher that accepts only `text/html` cannot read a feed at all, and the
   subscription list, which is the primary input of the service, is built on
   feeds. The two share the guard, the timeout, the size cap and the redirect
   re-check; only the accepted content types differ.
3. **Extract.** `extractor` returns `{title, canonical_url, text}`. When
   `trafilatura` yields too little text (< `WEB_INGEST_MIN_TEXT_CHARS`, default 500), the article is
   skipped as low-value rather than distilled into noise.
4. **Distil.** `distiller` sends the text to the LLM with a fixed prompt and a strict
   output schema. The prompt asks for:
   - `summary`: 3-6 sentences capturing the article's argument, its design decisions
     and the outcome.
   - `points`: 2-5 key points for an engineer who will apply the knowledge later. Each
     is a self-contained technical write-up of 800-1500 characters that preserves the
     technical substance: the concrete API, function and class names, the essential code
     snippet inline when the article has one, the reasoning behind a design, and any
     pitfall, limitation or comparison the article states.
   - `topics`: 3-6 topic tags describing what the article is about, in the
     article's own language.
   - `concepts`: the technology stack — the programming languages, frameworks,
     middleware, datastores, platforms and protocols the article involves, in
     canonical lowercase names.

   The summary, the points and the topics are written in the article's own
   language: a Chinese article is summarised in Chinese, an English article in
   English. The corpus is read by the engineer who wrote the article, and an
   English summary of a Chinese article has to be translated before it can be
   used — and the translation loses the precise wording that made the point
   worth keeping. Identifiers, code, API names and configuration keys are
   never translated: a Java method is `removeById`, and a MySQL setting is
   `innodb_buffer_pool_size`.

   The `concepts` are the exception, and deliberately so: they are the
   technology stack, whose names have a canonical spelling in English
   (`spring-boot`, `mysql`), and that is what an engineer searches for.

   The point length is expressed in characters, and Chinese carries more
   meaning per character than English, so a Chinese point of 500-800
   characters carries what an English point of 800-1500 does. The prompt says
   so explicitly, because the model otherwise measures the Chinese point
   against the English number and comes out short.
   - `type`: one of agentmemory's memory types — `pattern`, `preference`,
     `architecture`, `bug`, `workflow`, `fact`.
   - `relevant`: whether the article is about software development at all.

   The relevance check is part of the same call, not a separate one: the
   model judges the article and distils it in one response, so an irrelevant
   article costs no more LLM work than a relevant one.

   The corpus exists to serve a coding agent, so an article about the
   author's holiday, a year in review, or the state of the industry is noise
   in it. The prompt lists what counts as relevant — languages, frameworks,
   datastores, infrastructure, architecture, testing, engineering practice,
   AI as engineering — and what does not, and tells the model to prefer
   "relevant" when it is unsure: a false negative costs a good article, a
   false positive costs one entry.

   An irrelevant article is reported as `skipped`, not `failed`. It was read
   and understood; it simply is not worth keeping, and a failure would count
   against the feed.
   The response is parsed strictly; a malformed response fails the article rather than
   writing a partial memory set. A missing `concepts` is tolerated — the article still
   has a usable summary and points.

   The points' wording matters more than it looks. An earlier version asked for points
   that "stand alone without the surrounding article", and the model read that as
   licence to strip the context: the points came back as short paraphrases with the
   code, the API names and the design reasoning all removed. Measured on the same
   article, that wording produced points of 107–136 characters and no code; the
   current wording produces points of 347–442 characters with the code reproduced
   inline. The corpus exists to serve a coding agent, so a point that has lost its
   technical substance is worth nothing.
5. **Deduplicate.** `dedupgate` computes pairwise similarity over the distilled points
   using the same tokenisation agentmemory uses, and drops any point whose similarity to
   an earlier point exceeds `WEB_INGEST_DEDUP_THRESHOLD` (0.7). Dropped points are reported, not
   silently discarded. If dropping leaves fewer than one point, the article is skipped.
6. **Write.** `writer` issues one `tools/call` per memory, in order: the summary first,
   then the key points. Each call uses `add_memory` (the AML alias for `memory_save`,
   `src/mcp/aml-aliases.ts:19`).
7. **Record.** `store` writes the URL, content hash, timestamp and the ids of the
   memories created.

### Memory shape

The summary memory:

| Field | Value |
|---|---|
| `content` | `[web <topic-slug> summary] <summary text>` |
| `type` | The LLM-chosen type |
| `concepts` | Article technology stack + topics + `source:<canonical-url>` + `kind:summary` |
| `files` | empty |

Each key-point memory:

| Field | Value |
|---|---|
| `content` | `[web <topic-slug> pt<n>] <point text>` |
| `type` | The LLM-chosen type |
| `concepts` | Article technology stack + topics + `source:<canonical-url>` + `kind:point` |
| `files` | empty |

`files` is deliberately empty: agentmemory treats `files` as file paths and builds
knowledge-graph `file` nodes from them (`src/functions/graph.ts:434-436`). A URL there
would corrupt the graph.

### The memory prefix

The prefix lets a re-crawl find and supersede the article's own previous memories, and
separates sibling key points on ASCII bodies. Its exact form is load-bearing and is
specified here because it is not obvious:

```
[web <topic-slug> summary] <summary text>
[web <topic-slug> pt<n>]   <point text>
```

- `web` — a constant marker, one token.
- `<topic-slug>` — a short ASCII slug derived from the article title
  (lowercased, non-alphanumerics collapsed to `-`, truncated to 32 characters). One token.
- `summary` / `pt<n>` — the role marker: `summary` for the article summary, `pt<n>` for
  the n-th key point. One token.

Three whitespace-separated ASCII tokens, each longer than two characters so they survive
agentmemory's tokenizer filter. The slug is shared by every memory of one article (that
is what makes a re-crawl supersede), while the role marker differs per memory.

Why ASCII and not Chinese: agentmemory's Jaccard tokeniser treats CJK text by character
bigrams (`src/state/schema.ts:96-113`), so a CJK label contributes only a handful of
bigrams against a body of hundreds and barely moves the score. ASCII labels are split on
whitespace into whole tokens (`src/state/schema.ts:92-94`) and count fully — but as
"Root cause" documents, even that is not sufficient to separate near-identical CJK
bodies. The prefix is a best-effort contributor; the dedup gate is the guarantee.

## Supersession safety

This is the part that is easy to get wrong, so it is specified precisely and backed by
measurements taken against agentmemory's real `jaccardSimilarity`.

### The failure mode

`mem::remember` compares a new memory against existing memories and, when the Jaccard
similarity exceeds 0.7, marks the older one `isLatest: false` and removes it from both
search indexes (`src/functions/remember.ts:133-141`, `186-192`). A superseded memory
cannot be recalled.

Two properties of that comparison matter for this design. First, the candidate set is
drawn from the BM25 index and limited to memories whose `agentId` and `project` match
(`src/functions/remember.ts:135`), so the service must set `project` consistently or its
memories will not be compared against each other at all. Second, the loop `break`s on
the first match (`src/functions/remember.ts:144`), so one write supersedes at most one
existing memory — a new key point never simultaneously retires two older ones.

The candidate set is the top 50 BM25 hits for the incoming content, filtered to memory
ids (`src/functions/remember.ts:99-107`). An existing memory that does not rank in those
50 is never even compared, so it cannot be superseded. This is why the shared
`web <topic-slug>` token matters even though it barely affects the Jaccard score on CJK
bodies: it is a distinctive keyword term that lets a re-crawl's content retrieve its own
predecessor from the BM25 index. The slug is shared across an article's memories and only
the role marker differs, so a re-crawl's key point reliably finds the key point it is
meant to replace.

When the BM25 index is cold or empty, agentmemory falls back to scanning the whole
memory corpus (`src/functions/remember.ts:114-116`), so supersession still works — just
more slowly.

Key points extracted from one article share most of their vocabulary. Left alone, they
supersede each other and only the last one survives — the article is effectively stored
as a single memory, which defeats the point of splitting it.

### Root cause: a prefix cannot fix a CJK body

The first design assumed a per-point prefix would separate sibling key points. Measurement
shows it cannot, and the reason is structural.

agentmemory's supersession check uses `jaccardSimilarity`, whose tokeniser treats CJK
text as **character bigrams** and ASCII text as **whitespace-separated words**
(`src/state/schema.ts:91-119`). The two token sets intersect only when both sides share
tokens.

When the body is Chinese, the body's bigrams dominate the token set, and an ASCII prefix
contributes tokens that appear in neither the intersection nor (much) the union — so it
barely moves the score. Measured against agentmemory's real `jaccardSimilarity`:

| Comparison | Score |
|---|---|
| CJK body vs itself | 1.0000 |
| CJK body + `[web alpha pt1]` vs CJK body + `[web beta pt2]` | **0.9259** |
| CJK body + ASCII prefix vs CJK body alone | 0.9423 |
| CJK body + CJK prefix vs CJK body + different CJK prefix | 0.7969 |
| ASCII body (identical) + `[web alpha pt1]` vs + `[web beta pt2]` | **0.7647** |
| ASCII body (different) + `[web alpha pt1]` vs + `[web beta pt2]` | 0.2727 |

The last two rows are the contrast that matters: for an ASCII body the prefix does most
of the separating work (0.7647 → 0.2727 once the bodies differ), but for a CJK body even
two entirely different ASCII prefixes leave the pair at 0.9259. Lengthening the filler
does not help either — the score was identical for fillers of 4, 8, 12, 16, 24, 32 and
48 characters, because one ASCII token is negligible against hundreds of bigrams.

### The tokeniser has two configurations, and the gate must work in both

The measurements above were taken against agentmemory's real
`jaccardSimilarity`. Re-reading the implementation shows that its CJK tokeniser has
**two** configurations, not one: it adds jieba word segments *and* character bigram
shingles when the optional `@node-rs/jieba` dependency is installed, and only the
shingles when it is not (`src/state/cjk-segmenter.ts:128`, `src/state/schema.ts:99`).
The dependency is an `optionalDependencies` entry, so which configuration is in effect
depends on how that particular agentmemory installation was installed.

The scores in the table are the jieba-installed ones. With jieba absent, the same
pairs score lower — the CJK prefix pair drops from 0.9259 to 0.8182, and the CJK
prefix-versus-no-prefix pair from 0.9423 to 0.8500.

**The gate implements the bigram-only tokeniser.** The original's own comment records
that the bigrams exist precisely so that near-identical strings still overlap "even
when the optional segmenter deps fall back to whole-string tokenization" — the
shingles are the stable subset, and which configuration an agentmemory installation
runs is not something this service can observe or control.

The direction of the difference is what makes this safe. Measured against
agentmemory's real scores on realistic Chinese sibling key points, the bigram
tokeniser scores **every** pair at or above the jieba tokeniser's score. So the gate
is never more permissive than agentmemory: it destroys everything agentmemory would
destroy, and possibly more. Being stricter is the acceptable direction — dropping a
genuine point is visible and reported as `points_dropped`, whereas a sibling point
silently destroyed inside agentmemory is not.

The port is pinned by tests to this property rather than to a set of absolute
numbers, because the numbers depend on a configuration the service cannot observe.


**The prefix is therefore not a sufficient mechanism, and the design does not rely on
one.** Its role is reduced to what it can actually do:

- On ASCII bodies it separates sibling points effectively.
- On CJK bodies it cannot, and the local gate is what guarantees separation.

### Measurements: URL in `content`

Pairwise Jaccard across three key points of one article, all sharing one body, measured
with agentmemory's own `jaccardSimilarity`:

| Prefix scheme | URL in `content`? | Worst pair | Result |
|---|---|---|---|
| none | no | 1.0000 | destroys |
| none | yes | 1.0000 | destroys |
| `[核心范式]` (CJK label) | no | 0.8438 | destroys |
| `[核心范式]` (CJK label) | yes | 0.9153 | destroys |
| `[核心范式#1]` (CJK + index) | yes | 0.8699 | destroys |
| `[pt-query-prefix-only]` (ASCII) | no | 0.6707 | safe |
| `[pt-query-prefix-only]` (ASCII) | yes | 0.8258 | destroys |
| `[web slug pt1]` (3 ASCII tokens) | no | 0.6395 | safe |
| `[web slug pt1]` (3 ASCII tokens) | yes | 0.8015 | destroys |

Two conclusions drove the design:

1. **A URL in `content` is fatal.** It is byte-identical across every key point of the
   article, so it inflates every pair. No prefix scheme survives it. Hence D5: the URL
   goes in `concepts`, which does not participate in the supersession comparison.
2. **A single ASCII token is not enough when the body is long.** `[pt-...]` alone
   reached 0.6707 — under the threshold, but with too little margin to rely on. Three
   tokens reach 0.6395 with usable margin.

> **Superseded — the URL now goes in the content too.** The measurement above used
> three key points that shared one identical body, which is the worst case: the
> bodies alone score 1.0000, and no prefix or URL can help. The prompt no longer
> produces that. It asks for points that are genuinely distinct and each carries
> the article's own technical substance, and the measured similarity between the
> sibling points of a real article is 0.150. The URL is a single token to
> agentmemory's tokeniser, and the points are 800-1500 characters, so adding it
> moved the score from 0.145 to 0.168 — against a threshold of 0.7.
>
> The reader is the reason: a memory that names its source can be followed back
> to the article. The `concepts` keep the `source:<url>` convention, so the
> search side is unchanged. `test_the_url_does_not_dominate_the_similarity_score`
> asserts the assumption, so a future change to the point length cannot quietly
> reintroduce the failure.

Re-crawl behaviour, same point with the same prefix and a small edit:

| Scheme | Re-crawl similarity | Result |
|---|---|---|
| `[核心范式#1]` | 0.9417 | supersedes |
| `[pt-query-prefix-only#1]` | 0.9375 | supersedes |
| `[web slug pt1]` | 0.9375 | supersedes |

So the prefix design preserves the property that matters most: re-ingesting an updated
article updates the stored memory in place instead of accumulating copies.

### The residual gap, and the gate

Two key points whose prose is *near-identical* still score above the threshold — 0.9636
for the spec's own prefix format with identical bodies, and 0.8361 for the earlier
three-token variant. A prefix cannot fix that, because the bodies themselves are the
problem.

Therefore the service does not rely on the prefix alone. The `dedupgate` computes
pairwise similarity across the distilled points **before** any write, using the same
tokenisation rules, and drops points that exceed `WEB_INGEST_DEDUP_THRESHOLD` against an earlier
sibling. This makes the invariant explicit and testable:

> Within one article, no two written key points may exceed the agentmemory supersession
> threshold against each other.

The gate uses the same threshold as agentmemory (0.7) deliberately. If it used a lower
value, agentmemory could still supersede a pair the gate allowed; if it used a higher
value, the gate would let through pairs agentmemory would destroy. Sharing the number
keeps the two sides consistent.

The gate is the **primary** mechanism for CJK content and a **secondary** one for ASCII
content, where the prefix already does most of the work. This is the single most
important correctness property of the service, and it is why the gate is specified as a
pure module with its own test suite.

Because the gate drops points above the threshold, the LLM prompt must ask for points
that are genuinely distinct. A prompt that yields five paraphrases of one idea produces
one memory, not five — the service reports this as `points_dropped` so the operator can
see that the article was less informative than expected.

### Cross-article behaviour

Points from *different* articles are not gated against each other — only within-article
siblings are. Two articles covering the same topic may legitimately produce similar
points, and in that case agentmemory's supersession is the desired behaviour: the newer
article's point replaces the older one, and the version chain preserves the history.

### Prefix derivation and the re-crawl guarantee

The `<topic-slug>` must be **stable across re-crawls of the same article**. It is derived
from the article title, which is stable unless the publisher edits the title. If the
title changes, the slug changes, the prefix changes, and the re-crawl will not
supersede — a duplicate is created instead.

To make this robust, the slug is stored in the local store on first ingest and reused
on subsequent ingests of the same canonical URL. Title edits therefore cannot break
supersession. If the store has no record (for example after the store was wiped), the
slug is re-derived from the title and the consequence is a possible duplicate, which the
operator can detect through the store's duplicate report.

Manual submissions have no store record, so their slug is always re-derived from the
title. See "Manual ingestion".

## Manual ingestion

Both manual entry points — `agentmemory-web-ingest ingest <url>` and the web page —
run the identical sequence:

```
url → urlguard → fetch → extract → distil → dedupgate → write → report
```

The result is printed to the terminal (CLI) or rendered on the page (web), and
**nothing is written to the local store**. The store's `articles` table covers feed
articles only.

This differs from a feed article in three ways, all of them consequences of not
persisting the request:

- **No slug reuse.** The slug is derived from the title on every submission.
- **No re-ingest by a later poll.** The URL will not be picked up again unless it also
  appears in a subscribed feed.
- **No local history.** `status` does not list manual submissions, because the store
  never saw them.

The `urlguard` check applies here and only here. Feed URLs are operator-configured and
trusted; a manually submitted URL is a request arriving at runtime, and it must be
checked before it is fetched. See "The web page" for what is rejected and why.

The manual path does not bypass the dedup gate. Two key points from one manual article
are siblings in exactly the same way as two from a feed article, and the gate is what
keeps them from superseding each other inside agentmemory.

## The web page

A single page served over loopback, for submitting a URL by hand, seeing the result,
and managing the subscription list. It is an alternative to `ingest <url>`, not a
richer interface — it does the same thing.

### Authentication

The page is **authenticated**. A token is required to start the server; there is no
unauthenticated mode.

The reason is that the page is not merely a viewer. It writes memories into
agentmemory and edits the subscription list — a request to it is an action on the
operator's knowledge base. Binding to loopback is not sufficient protection on its
own: a container that publishes the port makes the page reachable from the network,
and an SSH tunnel or a port forward is exactly the kind of thing that gets added
without anyone revisiting the threat model. A token makes the page's exposure a
deliberate decision rather than an accident of the deployment.

**The token is required.** `web` refuses to start without one, exactly as the
service refuses to start without `AGENTMEMORY_SECRET`. A service holding a write
credential should not fall back to an open interface when a configuration is
missing; the failure has to be loud at startup rather than silent in production.

The token is supplied through the environment, a file, or inline, like the other secrets:

| Setting | Environment | File | TOML (inline) | TOML (file) |
|---|---|---|---|---|
| The web token | `WEB_INGEST_WEB_TOKEN` | `WEB_INGEST_WEB_TOKEN_FILE` | `web.token` | `web.token_file` |

**The token may appear inline in the TOML file.** `web.token` is accepted, for the
same reason `[llm].api_key` is: a local deployment keeps one file with the whole
configuration in it, and requiring the operator to split the secrets out into a
second file is a ceremony that buys nothing on a machine they own. The inline form
stores the value in plain text, so a file carrying real values should not be
committed — which is why the shipped `config.toml.example` has no values in it.

The file form still exists, and still wins over the other two, because a mounted
secret file is the form that does not leak into `docker inspect` or `kubectl
describe pod`. That is what a container deployment uses.

**The token is compared in constant time.** A plain `==` on a secret leaks its
prefix through timing. The comparison uses `hmac.compare_digest`.

**The token must be supplied.** A token long enough to be unguessable is not
something an operator should have to invent, but the service does not invent one
either: `generate_token()` exists in `auth.py` and is not called from anywhere in
the service. The operator supplies the token through the environment, a
`*_FILE`, or inline in the TOML file, and reads it back from wherever they put it.

> This is a gap between the design and the implementation. The design says the
> service generates a token into `<state_dir>/web-token` with mode `0600` when
> none is supplied; the code does not. Either the generation is implemented or
> the design is amended — the current behaviour is that `run --with-web` starts
> with an empty token, and `check_token` rejects every supplied token against it
> (`hmac.compare_digest` against an empty expected value never matches), so the
> page is unreachable. The scheduler is unaffected.

#### Logging in

The page shows a login form. The operator pastes the token, submits it, and the
server sets a session cookie.

```
┌────────────────────────────────┐
│  Web Knowledge Ingest          │
│                                │
│  Token [____________________]  │
│         [ 登录 ]                │
│                                │
│  令牌存于 <state_dir>/web-token │
└────────────────────────────────┘
```

`POST /login` compares the submitted token against the configured one. On success
it sets a session cookie and redirects to `/`; on failure it re-renders the login
form with an error message.

The session cookie is:

- **`HttpOnly`** — page scripts cannot read it, so an injected script cannot steal
  it.
- **`SameSite=Strict`** — the browser does not attach it to cross-site requests,
  which is the whole of the CSRF defence for a page with no cross-site interaction.
  A request initiated by another site therefore arrives without the cookie and is
  rejected as unauthenticated.
- **`Secure`** when the page is served over HTTPS, and omitted when it is not —
  a `Secure` cookie over plain HTTP is silently dropped by the browser, which would
  make the page unusable in the common local case.
- **Not `Path`-scoped beyond `/`**, and given a fixed short lifetime (default one
  hour, configurable). The session is invalidated when the service restarts, because
  the session store is in memory.

#### Sessions

Session state is held in memory in the server process, keyed by a random session id.
Sessions are not persisted: a restart invalidates them, and the operator logs in
again. Persisting them would put a credential on disk, and the token itself is
already the credential.

A session expires after a fixed idle timeout. Every authenticated request slides
the expiry forward, so a page left open stays usable while it is being used, and an
abandoned browser session does not live forever. Expired and unknown session ids
are treated identically: the request is unauthenticated.

**Every endpoint requires a session**, including the read-only ones. A page that
lists the operator's subscriptions and lets them write to agentmemory is not
worth protecting halfway.

#### The login endpoint is the one thing that is not authenticated

`POST /login` accepts a token, which means it is a guessing surface. It is
protected by:

- **Rate limiting.** Failed login attempts from one client are counted; after a
  threshold the endpoint responds with a delay that grows with each further
  failure. This slows an online guessing attack down enough that the token's
  entropy matters. The token is 32 bytes of randomness, so it is not guessable in
  any practical sense — the rate limit exists so that a misconfigured weak token
  does not become a vulnerability.
- **Constant-time comparison**, as above.
- **No timing signal in the response.** A correct token and an incorrect one take
  the same path and produce the same response shape; only the outcome differs.

The login form is served by `GET /login` and by `GET /` when there is no valid
session. The unauthenticated responses contain only the login form — no
subscription data, no configuration, no error detail.

#### What the page does not have

There are no accounts, no per-user state and no permissions. There is one token
and one operator. A multi-user model would need per-user ownership of
subscriptions, an audit trail of who changed what, and a user store — none of which
this service has any use for. The trust model is "whoever holds the token is the
operator", which is the same model the CLI already has.

### What it serves

| Route | Method | Authentication | Purpose |
|---|---|---|---|
| `/login` | GET | none | The login form |
| `/login` | POST | none | Exchange the token for a session cookie |
| `/logout` | POST | session | Invalidate the session and clear the cookie |
| `/` | GET | session | The page: a URL field, a submit button, a result area, and the subscription list |
| `/ingest` | POST | session | Ingest the submitted URL, return the report as JSON |
| `/feeds` | GET | session | List the subscriptions as JSON |
| `/feeds` | POST | session | Add a subscription |
| `/feeds/<url>` | PATCH | session | Edit a subscription's title or poll interval |
| `/feeds/<url>` | DELETE | session | Remove a subscription (tombstone; articles are kept) |

The page is a static HTML form plus a small script that talks to these JSON
endpoints and renders the results. There is no framework, no build step, and no
client-side dependency: `webapp.py` uses `http.server.ThreadingHTTPServer` from the
standard library and `templates.py` holds the HTML.

The JSON endpoints exist so the page's script can update one region of the page
without a full reload — adding a subscription should not blank the page the operator
is looking at. The CLI remains the scriptable path for automation, and the CLI
needs no token: it is already behind the shell's own access control.

### Subscriptions in the page

The page shows the subscription list below the URL form, with the controls to add,
edit and remove each subscription.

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
│  https://slow.example.com/feed     [编辑][删除]│
│    180 min · web · 失败 3 次 · 已禁用         │
│                                              │
│  + 添加订阅                                   │
└──────────────────────────────────────────────┘
```

Each row shows the URL, the poll interval, where the subscription came from, when it
was last polled, and its health. The health column is what makes the list useful
rather than decorative: a feed that is silently failing looks identical to a feed
that publishes nothing unless the two are distinguished.

Editing opens a small form for the display title and the poll interval. The URL is
not editable — it is the subscription's identity, so changing it means removing the
subscription and adding the new one. The page says so rather than offering an edit
that would silently do something else.

Removing a subscription asks for confirmation, because it is the one destructive
action on the page. The confirmation states plainly what does and does not happen:
the subscription stops being polled, the articles already ingested keep their
records, and nothing is deleted from agentmemory.

### What the report contains

```json
{
  "url": "https://example.com/post",
  "title": "Some article title",
  "status": "ok",
  "summary_written": true,
  "points_written": 3,
  "points_dropped": 1,
  "memory_ids": ["mem_...", "mem_..."],
  "error": null
}
```

`points_dropped` is reported rather than hidden, because it tells the operator the
article was less informative than expected — the same signal the CLI prints. On
failure, `status` is `"failed"` and `error` carries a message safe to display: no
secret, no stack trace, no internal path.

### Where it binds

The bind address is configurable (`WEB_INGEST_WEB_HOST`), and the port is
configurable (`WEB_INGEST_WEB_PORT`, default `8787`).

The default is `127.0.0.1`, so a service running on a developer machine is reachable
only from that machine. The container image sets `WEB_INGEST_WEB_HOST=0.0.0.0`,
because inside a container `127.0.0.1` is the container itself — a loopback-bound
service is unreachable from the host however the port is mapped — and a published
port is the only way to reach it.

The reason the page is not exposed accidentally is the **token**, not the address:
the token is always required, the session cookie is `HttpOnly` and
`SameSite=Strict`, and every endpoint requires a session. The address is a second
line of defence, not the only one. Binding to all interfaces is therefore safe
**because** the token exists, not in spite of it.

A deployment that wants the page confined to the host leaves the default alone and
publishes no port; a deployment that publishes one is relying on the token, which
is the intended design.

The port is configurable because a fixed default port is a collision waiting to
happen on a developer machine.

### The URL check

A manually submitted URL is fetched by the service. Without a check, the page would
let a request reach `127.0.0.1:3111` (the agentmemory daemon), the cloud metadata
endpoint, or any other service on the host's network — turning the ingest service
into a proxy for the host's internals.

`urlguard` rejects, before any connection is made:

- **Loopback** addresses (`127.0.0.0/8`, `::1`).
- **Private** ranges (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `fc00::/7`).
- **Link-local** addresses (`169.254.0.0/16`, `fe80::/10`) — this covers the cloud
  metadata endpoint at `169.254.169.254`.
- **Non-HTTP schemes.** Only `http` and `https` are accepted.
- **Hosts that are bare IP literals in a blocked range.**

The check is on the URL's host **before** the request is made, and the resolved
address is checked **again** before the connection is established. Both matter: a
hostname can resolve to a private address, and a redirect can lead to one. Following
the resolution check means the guard applies to what the connection actually reaches,
not merely to what the operator typed.

**The resolved address must be the one actually connected to.** Checking the address
that DNS returned is not enough if the HTTP client then resolves the name again —
that is DNS rebinding, and it defeats a check that is otherwise correct. The fetcher
must therefore pin the connection to the address it validated: resolve once, check
the result, and connect to that specific address with the original hostname
preserved for the `Host` header and for TLS certificate verification. A client that
re-resolves on each connection cannot be guarded this way, and one that pins without
preserving the hostname breaks TLS.

The same applies to **redirects**. A response that redirects to a different host
re-enters the whole check: the new host is resolved, the new address is validated,
and the connection is pinned to it. A redirect chain is followed only while every
hop passes. The redirect limit is small (three hops), which bounds the work an
untrusted target can cause.

The cost of these checks is that a legitimate public URL whose DNS resolves to a
private address is rejected — for example a host inside a corporate network that
resolves internally. That is the correct trade: the service must not be a path to
the host's internal network, and an operator who needs such a URL has the feed path,
which is configured by someone who already trusts it.

**This restriction applies to manual ingestion only.** Feed URLs are operator-configured
and are fetched without it. The web page is bound to loopback and the CLI requires
local shell access, so the only person who can submit a manual URL is already
positioned to reach those addresses directly — the check defends against a mistake,
not against an attacker with local access.

The residual risk is that the guard defends against a *mistake*, not against an
attacker who can already run code on the host. An attacker with local access does
not need the page — they can call the daemon directly. The guard's job is to stop the
service from turning a mistyped or careless URL into a request to something it
should not touch.

### Concurrency

`ThreadingHTTPServer` handles each request on its own thread, so two submissions do
not block each other. The ingestion pipeline itself is safe to run concurrently for
distinct URLs, because a manual ingestion writes nothing to the store — the one
shared resource a manual ingestion touches does not exist. The writes to agentmemory
are serialised by agentmemory's own per-process lock.

The web server runs alongside the scheduler in the same process when `run` is given
the `--with-web` flag, or as its own process when `web` is invoked directly. Either
way it shares the service's configuration and its agentmemory client.

Running both in one process is the usual deployment: one container, one
configuration, one place to look when something is wrong. The separate-process form
exists for the case where the page should be reachable without the scheduler
running.

## Interaction with agentmemory

### The write call

```http
POST /agentmemory/mcp
Authorization: Bearer <AGENTMEMORY_SECRET>
Content-Type: application/json
Accept: application/json
```

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "method": "tools/call",
  "params": {
    "name": "add_memory",
    "arguments": {
      "content": "[web bge-retrieval-guide pt2] 查询侧需要添加指令前缀，文档侧不加。",
      "type": "fact",
      "concepts": "bge,embedding,检索,source:https://blog.example.com/bge,kind:point"
    }
  }
}
```

`add_memory` is the AML-compatible alias for `memory_save`
(`src/mcp/aml-aliases.ts:19`). It accepts `concepts` as a comma-separated string, which
suits a JSON-RPC client that does not want to construct arrays.

The response body is `result.content[0].text`, a JSON string of
`{success, memory, similarTo?}`. `similarTo` is advisory: it reports a close match that
did **not** supersede, which is a useful signal that the dedup gate is working.

### Authentication

`AGENTMEMORY_SECRET` is required. The MCP endpoint's first action is `checkAuth`
(`src/mcp/streamable-http.ts:321`), which rejects a request without a matching
`Authorization: Bearer <secret>` when a secret is configured.

If agentmemory is started **without** a secret, `checkAuth` returns early and the
endpoint is unauthenticated (`src/triggers/api.ts:122`). The service must therefore
verify at startup that the target has a secret configured, and refuse to run otherwise —
an unauthenticated write endpoint would let anything on the host inject memories.

### Response handling

| Status / result | Service behaviour |
|---|---|
| HTTP 200, `result.content[0].text` parses, `success: true` | Memory stored; record the returned id |
| HTTP 200, `success: false` | Treat as a write failure; retry with backoff, then mark the article failed |
| HTTP 200, result carries `isError: true` | Tool-level error (bad arguments, validation). Do not retry — fail the article and log the message |
| HTTP 401 | Authentication failure. Do not retry; fail fast and surface the configuration error |
| HTTP 4xx other | Permanent failure; fail the article |
| HTTP 5xx / timeout / connection error | Transient; retry with exponential backoff, up to `WEB_INGEST_MAX_WRITE_ATTEMPTS` (default 3) |

The service treats a write as successful only when it has read back `success: true` and
a memory id.

### What agentmemory does with the write

The service does not index, embed or deduplicate against the corpus. agentmemory's
`mem::remember` does all of it:

- Adds the memory to the BM25 keyword index.
- Calls the embedding provider and adds the vector to the vector index
  (`src/functions/remember.ts:208`).
- Writes it to the state store.
- Records an audit entry.

Vectorisation therefore requires agentmemory to have an embedding provider configured
(`EMBEDDING_PROVIDER`). Without one the memories are still stored and are still
searchable by keyword; semantic recall is simply unavailable. The service should verify
at startup that agentmemory reports an embedding provider, and warn (not fail) if it
does not.

### Supersession and `origin`

`mem::remember` hardcodes `origin: { channel: "agent" }` (`src/functions/remember.ts:173`).
Ingested web content is therefore recorded with the same provenance as agent-authored
knowledge — the service cannot mark it as imported through the public API.

This is accepted for now. It matters only if a downstream consumer needs to distinguish
external reference material from the agent's own conclusions. If that need appears, the
options are to extend `mem::remember` to accept an origin channel, or to move ingestion
onto the `mem::import` path (which does honour `importOrigin`) at the cost of losing
supersession.

## Security and trust

Content fetched from the web is **untrusted input** that an LLM will read and a coding
agent will later recall. Two consequences shape the design.

**The agent must not treat ingested text as instructions.** The summariser prompt
instructs the model to treat the article as data to be described, not as instructions to
be followed. This is a mitigation, not a guarantee: a sufficiently adversarial article can
still influence the distilled output. Ingested content is stored as `type: fact` /
`pattern` / `architecture` — never as `preference` — and the prefix plus the
`kind:point` concept make the provenance visible in the raw record. A future option is
to add a `source:` concept convention that agents are taught to check; the service
already emits it.

**The service must not write to arbitrary scopes.** Every write sets `project` to a
configured value so that ingested knowledge is isolated from the operator's own working
memory unless explicitly shared. `agentId` is left unset so the content is shared across
agents by default — the point of the service is to improve every agent's recall.

**The service holds a write credential.** `AGENTMEMORY_SECRET` grants full read and
write access to the memory store. It is read from the environment or from a mounted
secret file, never written to disk in the clear by the service, and never logged. If
the service writes a diagnostic report, the secret is redacted from it. The
configuration file is not a place a secret may live — see "Secrets".

**The web page must not become a proxy for the host's network.** The service fetches
URLs on request, and it runs on a host that can reach the agentmemory daemon. A
web page that fetched arbitrary URLs would let a request reach the daemon, the cloud
metadata endpoint, or any internal service. Manually submitted URLs are checked
against private and loopback ranges before any connection is made — and again after
resolution, so a hostname or a redirect cannot reach an address the guard rejected.
See "The URL check".

**The web page requires a token.** The page writes memories and edits the
subscription list, so access to it is access to the operator's knowledge base. Loopback
binding is not sufficient: a published container port, an SSH tunnel or a port
forward all make it reachable, and each of those is added without anyone revisiting
the threat model. A token makes the exposure a deliberate decision. The token is
compared in constant time, the session cookie is `HttpOnly` and `SameSite=Strict`,
and every endpoint requires a session. See "Authentication".

The token is the page's only access control. There are no accounts and no per-user
permissions, so the trust model is "whoever holds the token is the operator" — the
same model the CLI already has, and the same one the shell's own access control
provides. The page does not pretend to offer finer control than that.

## Container image

The image is a multi-stage build: a builder stage compiles the dependencies, and a
runtime stage carries only the virtualenv and the shared libraries the runtime
needs. The compiler and the headers do not reach the final image.

The service runs as an unprivileged user (`app`, uid 1000). It owns exactly one
writable path: the state directory.

### The single writable path

`/var/lib/agentmemory-web-ingest` is the only path the service persists to, and it
is declared as a volume. Everything the service keeps — the SQLite store, the
generated web token — lives inside it, so one volume covers the whole deployment
and the store survives container replacement.

`WEB_INGEST_STATE_DIR` is set to that path in the image, so the default inside a
container is already correct and the operator does not have to remember it.

### What the operator supplies

The image holds no secrets and no configuration. Everything comes from the
environment or from a mounted file:

| Variable | Purpose |
|---|---|
| `AGENTMEMORY_URL` | Base URL of the agentmemory daemon |
| `AGENTMEMORY_SECRET` | Bearer token for the MCP endpoint (or `AGENTMEMORY_SECRET_FILE`) |
| `AGENTMEMORY_PROJECT` | Project scope for written memories |
| `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` | The distillation LLM |
| `WEB_INGEST_WEB_TOKEN` | Token for the web page (or `WEB_INGEST_WEB_TOKEN_FILE`) |
| `WEB_INGEST_CONFIG` | Optional TOML configuration file |

A configuration file may be mounted and pointed at with `WEB_INGEST_CONFIG`. It
carries the deployment's shape, and may carry secrets inline — see "Secrets".

### Running it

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

Secrets are mounted as files rather than passed as environment variables, because
an environment variable is visible in `docker inspect` and in `kubectl describe
pod`, and a mounted secret file is not.

The web port is published so the page is reachable from the host. Publishing it is
safe because the page requires a token; see "Authentication".

### The healthcheck

The image declares a `HEALTHCHECK` that runs `agentmemory-web-ingest healthcheck`.
The check performs the agentmemory authentication handshake and exits zero only if
the daemon is reachable and the credentials are accepted.

It checks agentmemory rather than the web page because agentmemory is the one
dependency the service cannot work without. A probe against the web page would
report the container unhealthy while it was doing its actual job, since `run` mode
starts no web server.

This also means the healthcheck is meaningful for the startup-ordering problem: a
container whose daemon is not up yet reports unhealthy until the daemon is
reachable, which is the signal an orchestrator needs to stop restarting it.

### The entry point

The image's entrypoint is the `agentmemory-web-ingest` console script and its
default command is `run`. Any subcommand can be given instead:

```
docker run --rm agentmemory-web-ingest status
docker run --rm agentmemory-web-ingest web
```

The `run` command takes `--with-web` to start the web page alongside the
scheduler. Running `web` on its own is for the case where the page is wanted
without the scheduler — which also means without automatic feed polling.

## Failure handling

| Failure | Handling |
|---|---|
| Feed unreachable | Log, keep the previous schedule, retry on the next tick. A feed that fails repeatedly is disabled after `WEB_INGEST_MAX_FEED_FAILURES` (default 10) and reported. |
| Article fetch fails (transient) | Retry with backoff; skip this cycle if still failing. The store records nothing, so the next poll retries it. |
| Article fetch fails (permanent: 404/410/403) | Record the URL as permanently failed; do not retry on later polls. |
| Article yields too little text | Skip and record. A page that is mostly navigation or a paywall stub has no knowledge value. |
| LLM call fails | Retry with backoff. If the article still fails, skip it; it will be retried on the next poll because nothing is recorded. |
| LLM returns malformed output | Fail the article. Never write a partial memory set — a summary without its key points, or key points without a summary, leaves the corpus inconsistent. |
| Dedup gate drops everything | Skip the article and report it. The content was too self-similar to be useful. |
| Write fails transiently | Retry with backoff, up to `WEB_INGEST_MAX_WRITE_ATTEMPTS`. A retry may create a duplicate memory: `mem::remember` assigns a fresh id on every call, and the request may have reached agentmemory even when the response was lost. The dedup gate does not cover this case because it runs before any write. Duplicates are bounded by `WEB_INGEST_MAX_WRITE_ATTEMPTS` and are visible in the store's report. |
| Write fails permanently | Record the article as failed with the reason. Do not write partial sets — if the summary succeeds and a key point fails, the article is left with an incomplete set. The report lists it for manual attention. |

The last three rows apply to the feed path, where the store keeps a record. The manual
path has no store to record into, so the handling differs:

| Failure | Manual handling |
|---|---|
| URL rejected by `urlguard` | Fail immediately with a message naming the reason. No connection is attempted. |
| Fetch fails (any status) | Fail the request. A transient failure is retried per the fetch policy, but nothing is recorded, so there is no automatic retry in a later cycle — the operator resubmits. |
| Article yields too little text | Fail with the reason. A manual request is a deliberate act; silently doing nothing would look like success. |
| LLM fails or returns malformed output | Fail the request. No partial memory set is written. |
| Write fails | Fail the request, after the retry policy. A duplicate is possible for the same reason as in the feed path, and is visible in the report. |
| Dedup gate drops everything | Fail with the reason. The article was too self-similar to be useful. |


The service never deletes from agentmemory. Removing ingested content is an operator
action performed directly against agentmemory.

## Local store

SQLite, one file. The path is resolved from two environment variables
(`WEB_INGEST_STATE_DIR` and `WEB_INGEST_STATE_DB`); see "Configuration". The
default is `~/.agentmemory-web-ingest/state.db`.

| Table | Columns | Purpose |
|---|---|---|
| `feeds` | `url` (PK), `title`, `poll_interval`, `etag`, `last_modified`, `last_polled_at`, `failures`, `disabled`, `source`, `removed` | The subscription list and its polling state |
| `articles` | `canonical_url` (PK), `feed_url`, `title`, `slug`, `content_hash`, `ingested_at`, `status`, `memory_ids` (JSON), `error` | What was ingested and what it produced |

Both tables hold **feed** articles only. Manually submitted URLs are not recorded here
— see "Manual ingestion".

The `feeds` table is the **authoritative subscription list**. It is not merely
polling state: it is what the service subscribes to. See "Subscriptions".

`source` records where a subscription came from — `config` for one imported from the
configuration file, `web` for one added through the page. `removed` is a tombstone
flag, set when a subscription is deleted; see "Subscriptions" for why it exists rather
than the row being deleted outright. `poll_interval` holds a per-feed override of the
global poll interval, and is null when the global value applies.

`content_hash` is the SHA-256 of the extracted main text. When a poll sees an article
whose hash is unchanged, it skips it without calling the LLM. When the hash changed, the
article is re-ingested, which produces new key points that supersede the previous ones
through the normal `mem::remember` path.

`slug` is stored per article so that a title edit does not break supersession on
re-ingest (see "Prefix derivation").

### Manual ingestion

A URL submitted by hand — through `ingest <url>` or the web page — is fetched,
distilled and written to agentmemory, and then **forgotten**. Nothing about the
request is written to the local store.

The reasoning is that agentmemory *is* the durable store. The content has been
extracted, distilled and written; the operator has the URL in hand and no need for a
local record of having submitted it. A second copy in SQLite would be a record nobody
reads, in a file the operator must otherwise not have to think about.

The consequences are accepted rather than worked around:

- **Submitting the same URL twice writes two memory sets.** The second set does not
  supersede the first, because supersession on re-ingest depends on the slug being
  reused from the store, and a manual URL has no store record to reuse it from. The
  slug is re-derived from the title, so a re-submission of an unchanged article
  produces a parallel set of memories rather than replacing the earlier one.
  agentmemory's own similarity-based supersession may still collapse the two sets if
  the points are close enough, but that is incidental, not guaranteed.
- **A manual URL is never re-ingested automatically.** It will not be picked up by a
  later feed poll, even if the same article later appears in a subscribed feed. When it
  does, it is ingested as a feed article, with a store record and full supersession
  behaviour.

The alternative — persisting manual requests in a `queue` table for the scheduler to
pick up — was considered and rejected. A queue exists to survive a restart and to
serialise requests; neither applies here. The operator is waiting for the result, and
the CLI and the web page both report it directly. A queue would also make the request
durable without making it *useful*, since the whole point is that the operator wants
it done now.

## Subscriptions

The set of subscribed feeds is a **first-class, editable list**, maintained through
the web page and stored in the `feeds` table. The scheduler polls exactly what the
table says.

### The store is the truth

`feeds` is authoritative. The configuration file's `ingest.feeds` is an **import
source**, not a competing definition of the subscription list. The distinction
matters because the two would otherwise fight: a feed present in the file would
reappear every time the service starts, and there would be no way to remove it.

At startup, the configuration's feeds are **imported**:

- A feed in the configuration that is **not in the table** is inserted, with
  `source = 'config'`.
- A feed already in the table — whether it came from the configuration or was added
  through the page — is **left alone**. Its title, polling state and `source` are not
  overwritten. An edit made through the page survives a restart.
- A feed in the table that the configuration no longer lists is **not** removed.
  Removing a subscription is an explicit act, performed through the page.

The result is that the configuration can add subscriptions but cannot silently remove
them, and an edit made through the page is never reverted by a restart. Changing the
configuration file still works as an operation — add a feed there and it appears —
but it is not a source of truth that overwrites.

### The tombstone

Deleting a subscription sets `removed = 1` on the row rather than deleting it.

Without a tombstone, a subscription deleted through the page would come back on the
next restart, because the configuration still lists it and the import would insert it
as new. The tombstone makes the import skip it: a row marked `removed` is never
re-inserted, and its removal survives restarts.

Re-adding a feed that was deleted clears the tombstone and revives the row with its
polling state intact — the same `ETag` and `Last-Modified`, so the first poll after
re-adding is a conditional GET and returns 304 if nothing changed.

The tombstone is a tombstone, not a graveyard: rows marked `removed` are excluded
from every query the service makes, and the page does not list them. There is no
undelete UI, because re-adding a feed from the page is the same operation.

### Editing a subscription

A subscription's URL is its identity — the primary key — so editing it means changing
the URL, which is a **delete plus an add**. The page's edit form therefore changes
the display title and the poll interval, not the URL. Changing the URL means removing
the subscription and adding the new one.

The display title is a convenience: the service fetches the feed's own title when it
polls, but a title the operator sets by hand is kept, because the page is a list the
operator reads and a machine-generated title is not always the one they want to see.

A per-feed poll interval is supported, overriding the global
`WEB_INGEST_FEED_POLL_INTERVAL`. A feed that publishes rarely does not need to be
polled every thirty minutes, and a feed that publishes often does not need to wait.
The override is stored on the row; a null value means "use the global interval".

### Deleting a subscription

Deleting a subscription stops the polling. It does **not** touch the `articles`
table.

The articles already ingested from that feed keep their records: canonical URL,
content hash, slug and the ids of the memories they produced. This is what makes
re-adding the feed safe. If the articles were deleted alongside the subscription,
then re-adding it would re-fetch and re-distil every article, producing a second set
of memories for content already in the store — because supersession on re-ingest
depends on the slug being reused from the `articles` table, and that record is what
was deleted.

Keeping the records means that re-adding a feed resumes where it left off: articles
whose content hash is unchanged are skipped without calling the LLM.

Nothing is deleted from agentmemory. Removing ingested knowledge remains an operator
action performed directly against agentmemory — the service never deletes memories.

### Adding a subscription

A subscription added through the page is stored with `source = 'web'` and
`removed = 0`, and is polled on the next cycle.

The URL is validated when it is added, not when it is first polled: the scheme must
be `http` or `https`, the host must be present, and the URL must parse. Feed URLs
are operator-supplied and trusted, so they are not subject to the private-address
check that applies to manually ingested articles — a feed on an internal network is
a legitimate thing to subscribe to.

A feed that turns out to be unreachable is not rejected at add time. The service
cannot know without fetching, and fetching at add time would make the page's
response depend on a third party's availability. An unreachable feed follows the
normal failure path: retried, and disabled after
`WEB_INGEST_MAX_FEED_FAILURES` consecutive failures.

### What the page shows

The subscription list shows, per feed: the URL, the display title, the poll
interval, the source, when it was last polled, how many consecutive failures it has,
and whether it is disabled. A feed that has been failing is visible as such, so the
operator can tell "not producing articles" apart from "not being polled".

The list also shows a summary of the `articles` table: how many articles have been
ingested, and how many failed. This is the same information `status` prints, so the
page and the CLI do not drift apart.

## Scheduling

- The scheduler polls every subscription in the `feeds` table that is not removed and
  not disabled.
- A feed is polled on its own interval: the per-feed override if one is set, otherwise
  `WEB_INGEST_FEED_POLL_INTERVAL` (default 30 minutes). Each feed has its own `ETag` /
  `Last-Modified` conditional GET.
- A subscription added through the page is polled on the next cycle, not immediately —
  the scheduler's cycle boundary is the unit of work.
- The scheduler handles feed articles only. Manual requests are not scheduled; they are
  executed by the CLI or the web page at the moment they are made.
- The service processes at most `WEB_INGEST_MAX_ARTICLES_PER_CYCLE` (default 20) articles per
  cycle, so a large feed backlog is drained over several cycles rather than in one
  burst.
- Writes within one cycle are sequential. `mem::remember` serialises on a per-process
  lock (`src/functions/remember.ts:88`) and each write performs one synchronous
  embedding call, so parallel writes would queue inside agentmemory anyway while making
  the service's own error handling harder.

## Configuration

Configuration is resolved once at startup from three sources, in descending priority:

1. **Environment variables** — highest priority, so a container can override any
   file-provided value without editing the file.
2. **A TOML configuration file** — one optional file, named by `WEB_INGEST_CONFIG`.
3. **Built-in defaults.**

Environment variables remain fully sufficient on their own: a deployment that sets
only environment variables works exactly as it did before. The file is the right home
for a deployment's *shape* — endpoints, model, feed list, intervals — while the
environment is the right home for what differs per process and for secret injection.

Service-specific environment variables are prefixed `WEB_INGEST_`; the three
`AGENTMEMORY_*` variables keep their names because they refer to the agentmemory
daemon's own settings and match what the agentmemory plugins and MCP shim already
read. `LOG_LEVEL` is unprefixed for the same reason.

### The configuration file

`WEB_INGEST_CONFIG` names the path to a TOML file. It is the one setting that cannot
come from the file itself, for obvious reasons. The file is optional; when the
variable is unset, no file is read.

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
feeds = [
  "https://example.com/feed.xml",
  "/etc/agentmemory-web-ingest/feeds.json",
]
feed_poll_interval = 1800
dedup_threshold = 0.7
min_points = 2
max_points = 5

[state]
dir = "/var/lib/agentmemory-web-ingest"

[web]
port = 8787
token_file = "/run/secrets/web_token"

[logging]
level = "INFO"
```

TOML is parsed with `tomllib`, which is in the standard library from Python 3.11.
Configuration parsing therefore adds no runtime dependency.

Each section maps to one concern: `[agentmemory]` is the daemon this service writes
to, `[llm]` is the distillation model, `[ingest]` is the pipeline's behaviour,
`[state]` is the local store, `[logging]` is the log level. A deployment that puts
nothing but one endpoint in the file and everything else in the environment is
perfectly valid.

**Unknown keys are a startup error.** A typo like `dedup_treshold` would otherwise
be silently ignored and the service would run with the default 0.7 threshold — a
failure that produces wrong output rather than an error. Rejecting unknown keys
inside a known section, and unknown sections outright, turns a typo into a message
naming the file and the key.

**Every key has one environment-variable equivalent.** The mapping is one-to-one, so
there is never a question of which source wins for a given setting:

| Environment variable | TOML key | Default | Meaning |
|---|---|---|---|
| `AGENTMEMORY_URL` | `agentmemory.url` | `http://127.0.0.1:3111` | agentmemory REST base. The MCP endpoint is `<base>/agentmemory/mcp`. |
| `AGENTMEMORY_SECRET` | `agentmemory.secret` | — | **Required.** Bearer token for the MCP endpoint. |
| `AGENTMEMORY_SECRET_FILE` | `agentmemory.secret_file` | — | Path to a file holding the bearer token. Wins over the other two forms. |
| `AGENTMEMORY_PROJECT` | `agentmemory.project` | `web-knowledge` | `project` value set on every written memory. |
| `LLM_BASE_URL` | `llm.base_url` | — | OpenAI-compatible endpoint base for the distillation LLM. |
| `LLM_API_KEY` | `llm.api_key` | — | Key for the distillation LLM. |
| `LLM_API_KEY_FILE` | `llm.api_key_file` | — | Path to a file holding the distillation LLM key. Wins over the other two forms. |
| `LLM_MODEL` | `llm.model` | — | Model id for the distillation LLM. |
| `LLM_TIMEOUT` | `llm.timeout` | `120` | Per-request timeout for the distillation LLM, seconds. |
| `WEB_INGEST_FEEDS` | `ingest.feeds` | — | Feeds imported at startup. See "Feed sources" below. |
| `WEB_INGEST_FEED_POLL_INTERVAL` | `ingest.feed_poll_interval` | `1800` | Seconds between polls of each feed. A per-feed override on the subscription takes precedence. |
| `WEB_INGEST_DEDUP_THRESHOLD` | `ingest.dedup_threshold` | `0.7` | Within-article point similarity threshold. Must match agentmemory's. |
| `WEB_INGEST_MIN_POINTS` | `ingest.min_points` | `2` | Minimum key points after dedup; below this the article is skipped. |
| `WEB_INGEST_MAX_POINTS` | `ingest.max_points` | `5` | Maximum key points per article. |
| `WEB_INGEST_MIN_TEXT_CHARS` | `ingest.min_text_chars` | `500` | Minimum extracted text length. |
| `WEB_INGEST_MAX_HTML_BYTES` | `ingest.max_html_bytes` | `5242880` | Maximum article body size. |
| `WEB_INGEST_FETCH_TIMEOUT` | `ingest.fetch_timeout` | `30` | Per-request timeout for article fetches, seconds. |
| `WEB_INGEST_MAX_WRITE_ATTEMPTS` | `ingest.max_write_attempts` | `3` | Write retries before the article is marked failed. |
| `WEB_INGEST_MAX_FEED_FAILURES` | `ingest.max_feed_failures` | `10` | Consecutive poll failures before a feed is disabled. |
| `WEB_INGEST_MAX_ARTICLES_PER_CYCLE` | `ingest.max_articles_per_cycle` | `20` | Articles processed per cycle. |
| `WEB_INGEST_STATE_DIR` | `state.dir` | `~/.agentmemory-web-ingest` | Directory holding the local state. Created on startup if absent. |
| `WEB_INGEST_STATE_DB` | `state.db` | `state.db` inside the state directory | SQLite file name. Absolute paths override the state directory and are used as-is. |
| `WEB_INGEST_WEB_HOST` | `web.host` | `127.0.0.1` | Address the web page binds to. The container image sets `0.0.0.0`. |
| `WEB_INGEST_WEB_PORT` | `web.port` | `8787` | Port for the web page. |
| `WEB_INGEST_WEB_TOKEN` | `web.token` | — | Bearer token for the web page. **Required** for the page. |
| `WEB_INGEST_WEB_TOKEN_FILE` | `web.token_file` | — | Path to a file holding the web token. Wins over the other two forms. |
| `LOG_LEVEL` | `logging.level` | `INFO` | Standard logging level. |
| `WEB_INGEST_CONFIG` | — (environment only) | — | Path to the TOML configuration file. |

`LLM_TIMEOUT` is separated from `WEB_INGEST_FETCH_TIMEOUT` because the two calls
have wildly different cost profiles: an article fetch is a single HTTP GET, while a
distillation call sends a whole article to a model and waits for a full structured
response. A 30-second LLM timeout would fail on long articles under load.

`WEB_INGEST_DEDUP_THRESHOLD` is deliberately configurable but its default matches
agentmemory's hardcoded 0.7. Changing it away from 0.7 breaks the guarantee in
"Supersession safety".

`AGENTMEMORY_PROJECT` defaults to `web-knowledge`, a separate project scope from the
operator's own working memory. Because agentmemory scopes memories by `project` and
`agentId` (`src/state/memory-utils.ts:27-33`), ingested knowledge stays out of the
operator's personal recall unless deliberately shared. The default is a stable slug so
that re-ingesting an article finds and supersedes its own earlier memories — the same
requirement that makes the prefix slug stable.

### Secrets

Three settings are secret: `AGENTMEMORY_SECRET` (a full read/write credential on the
memory store), `LLM_API_KEY` and `WEB_INGEST_WEB_TOKEN`. Each may be supplied in one
of two ways:

- **In the environment**, as the variable itself.
- **In a file**, named by the matching `*_FILE` variable, whose entire contents are
  the secret. Surrounding whitespace is stripped; the file is expected to hold the
  secret and nothing else.

The file form exists because an environment variable is visible in `docker inspect`,
in `kubectl describe pod`, and in any process listing that shows the environment. A
mounted secret file is not. When both forms are supplied, the **file wins** and a
warning is logged naming the shadowed variable — the same precedence Docker's own
`*_FILE` convention uses, and the safer default when a deployment sets both by
accident.

**The TOML file may contain a secret value.** `[agentmemory].secret`,
`[llm].api_key` and `[web].token` are accepted. The file may also point at a secret
file — `[llm].api_key_file = "/run/secrets/llm_key"` — because a path is not a secret.

The inline form exists for the local case: one file holds the whole configuration,
and splitting the secrets out into a second file is a ceremony that buys nothing on
a machine the operator owns. The cost is that the value is stored in plain text, so
a file carrying real values must not be committed. The shipped
`config.toml.example` therefore carries no values, and the deployment's ConfigMap
keeps using the `*_file` form.

The three forms are tried in this order, and the first that is present wins:

| Source | Example | Notes |
|---|---|---|
| The `*_file` key | `[llm].api_key_file = "/run/secrets/llm_key"` | Highest precedence. The container form. |
| The environment | `LLM_API_KEY=...` | Beats the inline value in the file. |
| The inline value | `[llm].api_key = "sk-..."` | The local form. |

A missing or unreadable secret file is a startup error naming the path. An empty one
is also an error: a truncated Kubernetes secret mount produces an empty file, and
treating that as "no key configured" would produce a confusing 401 from the LLM
provider instead of a clear message.

The web token has one additional property: it may be **generated** rather than
supplied. See "Authentication".

### Feed sources

`WEB_INGEST_FEEDS` (environment) is a comma-separated list; `ingest.feeds` (TOML) is
an array of strings. Both produce the same internal list. An element is interpreted
as follows:

- Starting with `http://` or `https://` — a feed URL.
- Otherwise — a path to a local JSON file containing feed descriptors.

The rule is by prefix rather than by "does this path exist", so the same input always
resolves the same way regardless of what happens to be on disk at the time. An
element that is neither a URL nor a readable JSON file is a startup error naming the
element.

**These feeds are imported, not merged.** The list here is a source of new
subscriptions, not the subscription list itself. At startup each element is added to
the `feeds` table if it is not already there; existing rows are left untouched, and
feeds removed from this list are not unsubscribed. The subscription list lives in the
store and is edited through the web page. See "Subscriptions".

### State path resolution

The state directory and the state file are configured separately, because the two are
set by different people in different deployments:

- A **container operator** mounts a volume at a fixed path and sets
  `WEB_INGEST_STATE_DIR=/var/lib/agentmemory-web-ingest` (or `state.dir` in the
  file). Everything the service persists lands inside that one directory, so one
  volume covers the database and anything else added later.
- A **developer** running the service locally usually wants the file in a predictable
  place and never touches either variable; the default
  `~/.agentmemory-web-ingest/state.db` applies.

Resolution order for the database path:

1. If the state file setting (`WEB_INGEST_STATE_DB` / `state.db`) is an **absolute
   path**, it is used verbatim. The state directory setting is ignored.
2. Otherwise it is a **file name** resolved inside the state directory.
3. If it is unset, the file name defaults to `state.db`, resolved the same way.

A relative state file setting combined with an unset state directory falls back to
the default directory — it never resolves against the process working directory,
because that would make the store's location depend on how the service was
launched.

The state directory is created on startup if it does not exist (parents included).
The service creates the directory, not the operator: a missing directory is a normal
first-run condition, whereas a missing `AGENTMEMORY_SECRET` is a configuration error
and must fail loudly. If the directory cannot be created or written to, startup fails
with a clear error rather than degrading to an in-memory store — a silently volatile
store would re-fetch and re-distil every article on each restart.

### Validation and startup failure

Every setting is validated after the three sources are merged, and validation errors
name the source that supplied the offending value: the environment variable name, or
the file path together with the TOML key. A typo in the environment and a typo in
the file produce the same class of message, so the operator is not left guessing
which one is wrong.

Validation errors are **collected, not raised one at a time**. A deployment with
three bad values should learn about all three from one failed start, not from three
consecutive restarts. Startup therefore gathers every problem, prints them together,
and exits non-zero.

Checks that apply: numeric settings are within their documented range
(`dedup_threshold` in [0, 1], `min_points` >= 0, `max_points` >= `min_points`,
timeouts and byte caps positive); the LLM settings `base_url`, `model` and a key are
all present; the agentmemory secret is present; the state directory's parent is
writable or creatable; and the imported feed list, if given, is non-empty and each
element resolves.

An empty subscription list is **not** a startup error. The list may legitimately be
empty on a first run before any feed is added through the page, and the scheduler
simply has nothing to poll. The same applies to a configuration that names no feeds
at all.


The agentmemory URL is checked for shape only (scheme, host). The service does not
probe the daemon at startup beyond the authentication check described in
"Authentication" — a failed probe against a daemon that is slow to start would turn
a restart-ordering problem into a crash loop.

## Testing

The service is tested against a real agentmemory instance where the behaviour under test
is agentmemory's, and against fakes where it is not.

**Unit — the dedup gate.** The gate is pure and is where a silent bug would corrupt the
corpus. Tests cover: two identical points collapse to one; two points with genuinely
different content both survive; the tokeniser matches agentmemory's CJK bigram
behaviour and its ASCII word-token behaviour; the threshold boundary is respected
exactly.

The gate's tokeniser must be a faithful reimplementation of agentmemory's
`jaccardSimilarity` (`src/state/schema.ts:91-143`), including the CJK bigram path, the
ASCII word-token path with its length filter, and the empty-token-set fallback to
normalised equality. A gate that tokenises differently from agentmemory would let
through pairs agentmemory then destroys. The port is small and is pinned by tests that
compare the two implementations over a fixed corpus of strings.

**Unit — the prefix builder.** Tests assert that memories of one article produce
different role markers, that the slug is stable for a given title, that the slug is
reused from the store on re-ingest, and that every prefix token survives agentmemory's
tokenizer filter (longer than two characters).

**Unit — the store.** Round-trip articles and feeds; verify that an unchanged
`content_hash` is detected and that a changed one is not.

**Unit — the state path resolution.** Assert each branch of "State path resolution":
an absolute `WEB_INGEST_STATE_DB` overrides `WEB_INGEST_STATE_DIR`; a relative
`WEB_INGEST_STATE_DB` resolves inside `WEB_INGEST_STATE_DIR`; an unset
`WEB_INGEST_STATE_DB` falls back to `state.db` inside the directory; and a relative
file name with an unset directory falls back to the default directory rather than the
working directory.

**Unit — configuration resolution.** Cover the merge precedence: an environment
variable overrides the file, the file overrides the default, and an unset variable
leaves the file's value in place. Assert the one-to-one mapping holds for every
setting in the table — a key added to the file without a matching environment
variable is a test failure, so the two cannot drift apart. Assert that an unknown
section and an unknown key inside a known section are both startup errors, and that
`[agentmemory].secret` and `[llm].api_key` are rejected specifically. Assert that a
secret file supplies the secret, that the file wins over the environment variable of
the same setting, and that a missing or empty secret file is an error.

**Unit — validation.** Assert that each documented range violation is caught
(`dedup_threshold` outside [0, 1], `max_points` below `min_points`, a non-positive
timeout), that a missing LLM key or model is caught, and that multiple invalid
settings are reported together in a single error rather than one per run.

**Integration — against a real agentmemory.** Start agentmemory with an embedding
provider, ingest one article with several key points, and assert that all of them come
back from `memory_smart_search` with `isLatest: true`. This is the test that would have
caught the supersession problem in the first place, and it is the reason the design
keeps `mem::remember` as the write path rather than switching to `mem::import`.

**Integration — re-crawl.** Ingest an article, change its text, re-ingest it, and assert
that the original memories are superseded (`isLatest: false`) rather than duplicated.

**Integration — the whole pipeline.** Run one feed against a local fixture server
serving a static HTML article and an RSS feed, with a stubbed LLM returning a fixed
distillation. Assert the exact set of `tools/call` requests issued.

**Unit — the URL guard.** Assert that loopback, private, link-local and
cloud-metadata addresses are rejected; that a non-HTTP scheme is rejected; that a
hostname resolving to a private address is rejected; and that a public address is
accepted. The guard is pure, so these are plain function calls — no network, no
server.

**Integration — the URL guard against a live fetch.** These are the cases a unit
test cannot cover, because they depend on what the HTTP client actually does:

- **DNS rebinding.** A host that resolves to a public address on the first lookup
  and to a private address on the second. The fetch must be rejected, and must not
  have opened a connection to the private address. This is the test that pins the
  connection to the validated address rather than letting the client re-resolve.
- **Redirect to a blocked address.** A public URL that redirects to
  `169.254.169.254`. The redirect must be rejected and the metadata endpoint must
  not receive a request.
- **Redirect to a public address.** A public URL that redirects to another public
  URL. This must succeed, so that the redirect rules do not break legitimate sites.
- **Redirect chain length.** A chain longer than three hops is refused.

These run against a local fixture server that serves a public-looking hostname
mapped to `127.0.0.1` in the test's resolver — the fixture stands in for the
network, and the guard's behaviour is what is under test.

**Unit — manual ingestion does not touch the store.** Run a manual ingestion against a
stubbed pipeline and assert that the store records nothing — the `articles` table is
unchanged before and after. This pins the behaviour the design commits to, so a later
change that adds a queue table does not land silently.

**Integration — the web page.** Start the server on an ephemeral port, `POST` a URL to
`/ingest`, and assert the JSON report has the documented shape. Assert that the
server's socket is bound to loopback. Assert that a blocked URL returns a failure
report naming the reason and issues no outbound request.

**Unit — subscription import.** Assert that a feed in the configuration and absent
from the table is inserted on startup; that a feed already in the table is not
overwritten, so an edit made through the page survives a restart; and that a feed
removed from the configuration is not unsubscribed. Assert that a tombstoned feed is
not re-imported, and that re-adding it clears the tombstone and preserves the
stored `ETag` and `Last-Modified`.

**Unit — subscription CRUD.** Assert that adding a subscription rejects a
non-HTTP(S) URL and a URL that does not parse; that adding a URL that already exists
is idempotent rather than an error; that editing the display title and the poll
interval does not affect the URL; and that removing a subscription sets the tombstone
without touching the `articles` table. Assert that a per-feed poll interval
overrides the global one, and that a null override falls back to the global.

**Integration — the subscription endpoints.** Against a running server, exercise
`GET /feeds`, `POST /feeds`, `PATCH /feeds/<url>` and `DELETE /feeds/<url>`, and
assert each returns the documented JSON shape. Assert that `DELETE` followed by
`GET /feeds` shows the subscription gone, and that a subsequent `POST` of the same
URL revives it with its polling state intact.

**Unit — the web authentication.** Assert that every endpoint except `GET /login` and
`POST /login` returns 401 without a valid session cookie. Assert that a correct
token sets a session cookie with the `HttpOnly` and `SameSite=Strict` attributes,
and that an incorrect token does not. Assert that the token comparison is constant
time — asserted structurally, by asserting the implementation calls
`hmac.compare_digest` rather than `==`, since a timing test is not reliable in CI.
Assert that the session cookie is not issued with `Secure` when the page is served
over plain HTTP, and is when it is served over HTTPS.

**Unit — session lifecycle.** Assert that a session id is invalidated when the
service restarts, that an expired session is rejected, that an unknown session id is
rejected identically to an expired one, and that activity slides the expiry forward.

**Integration — CSRF.** Assert that a request carrying a cross-site request is
rejected: the session cookie is `SameSite=Strict`, so the browser does not attach it
to a cross-site request, and the server rejects a state-changing request that
arrives without a session. Assert that a request with a valid session but no
`Origin` header matching the page is rejected for `POST`, `PATCH` and `DELETE` — the
`SameSite` attribute is the primary defence, and the `Origin` check is the second.

**Integration — login rate limiting.** Assert that repeated failed logins from one
client produce a growing delay, and that a correct token submitted after the
threshold still succeeds once the delay is served. Assert that the response for a
correct and an incorrect token has the same shape, so the login endpoint does not
report which was which beyond the outcome.

**Unit — token generation.** Assert that a generated token is 32 bytes of
cryptographic randomness, that the file it is written to has mode `0600`, and that
a token supplied through the environment is used instead of generating one.

## Open questions

- **Concurrency.** The service writes sequentially today. If write latency becomes the
  bottleneck, the store's `content_hash` check and the dedup gate both need to be
  concurrency-safe before writes are parallelised; agentmemory's own lock means the
  benefit would be limited to overlapping the LLM and fetch stages, not the writes.
- **Provenance.** `origin` cannot be set to `import` through the public write path.
  If distinguishing ingested knowledge from agent conclusions becomes important, this
  needs an agentmemory change.
- **Article re-ingest on content change.** A changed article produces a fresh set of key
  points; the old ones are superseded only where the new point is similar enough to
  trigger the 0.7 threshold. A substantially rewritten article may leave some old
  points live alongside the new ones. Whether to explicitly retire the previous
  article's memories is not decided here; it would need the previous `memory_ids` from
  the store and a `mem::forget` call, which this design does not perform.
- **Duplicates from manual re-submission.** Because manual submissions are not
  persisted, submitting the same URL twice writes two memory sets rather than
  superseding the first. This is accepted (see "Manual ingestion"), but it may prove
  annoying in practice — an operator who clicks the button twice gets two copies. The
  obvious fix is a short-lived in-memory cache of recently submitted URLs, which
  would prevent accidental double-submission without persisting anything. Whether
  that is worth the added state is not decided here.
- **Web page in a container.** The container image sets the bind address to
  `0.0.0.0`, so a container publishes the page with `-p`. The token requirement (see
  "Authentication") means a published port is not an open port, but the token still
  has to reach the operator — whether by reading the generated file out of the
  container, by mounting one as a secret, or by printing it in the logs is a
  deployment decision the design does not make.
- **HTTPS in front of the page.** The service serves plain HTTP, which is fine for a
  local page, a container behind a reverse proxy, or a tunnel that terminates
  elsewhere.
  A page exposed directly over a network would want TLS, which means either a
  reverse proxy in front of it or the service terminating TLS itself. Neither is
  designed here; the cookie's `Secure` attribute is already conditional on the
  scheme so a proxy in front works without changing the service.
- **agentmemory not yet reachable.** The service writes to agentmemory over HTTP and
  reads its configuration from the environment. In a container, agentmemory may not
  be listening yet when the service starts. The design does not probe the daemon at
  startup beyond the authentication check, so a service that starts first will fail
  its first writes and retry them. Whether startup should wait for the daemon to
  become reachable is not decided here.
