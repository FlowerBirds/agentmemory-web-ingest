# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 推送前规则

每次 `git push` 之前，把 `pyproject.toml` 里的 `version` 加一（语义化版本，补丁位 +1 或按改动大小升 minor），并把改动一起提交。CI 校验 release tag 与 `pyproject.toml` 版本一致，版本不一致的发版会失败。

## 项目定位

`agentmemory-web-ingest` 是 agentmemory 的**生产者**服务：抓取 RSS/Atom 订阅或手动提交的 URL，把文章变成记忆，通过 MCP Streamable HTTP（`POST <agentmemory>/agentmemory/mcp`，`tools/call` → `add_memory`）写入 agentmemory。它是独立 Python 包，只通过 HTTP 与 agentmemory 交互，不修改 agentmemory 仓库。

## 常用命令

```bash
# 安装（开发）
python -m pip install -e ".[dev]"

# 跑全部测试（无需 agentmemory 守护进程；test_end_to_end 仅在设置 AGENTMEMORY_URL/SECRET 时运行）
python -m pytest -q

# 跑单个测试文件 / 单个测试
python -m pytest tests/test_pipeline.py
python -m pytest tests/test_pipeline.py -k chunk

# Lint
python -m ruff check src tests

# 运行
agentmemory-web-ingest run [--with-web]     # 调度器循环（可带网页）
agentmemory-web-ingest ingest <url>         # 手动抓取单篇
agentmemory-web-ingest web                  # 只起网页
agentmemory-web-ingest feeds list|add|remove|config|status|healthcheck
```

pytest 的 `--basetemp=.pytest-tmp` 已配置在 `pyproject.toml`（Windows 上系统临时目录被杀毒扫描会很慢，不要去掉）。

## 架构要点

流水线固定为：`feedreader → fetcher → extractor → chunker/distiller → dedupgate → writer`，`scheduler` 与 `webapp` 都只调用 `pipeline.ingest_url()`，**不要**把流程步骤写进任一路径。

- **流水线**（`pipeline.py`）：`fetch → extract → 按 distill_mode 分流 → 写 agentmemory`。`IngestReport` 是契约，`ingest_url` 永不抛异常。
- **蒸馏模式**（`config.Settings.distill_mode`，默认 `chunk`）：
  - `chunk`：`chunker.chunk_text` 本地按段/句切块（每块约 `chunk_chars` 字符），每块一条记忆，不调 LLM；不受 `min_points`/`max_points` 约束，不做相关性过滤。
  - `llm`：`distiller.distil` 调 OpenAI 兼容接口返回 summary + 2-5 条要点 + topics + concepts 技术栈 + relevant；此模式下 `LLM_BASE_URL/API_KEY/MODEL` 才必填。
- **前缀与 supersession**（`prefix.py`）：每条记忆形如 `[web <slug> summary|pt<n>] <正文> 原文: <url>`。slug 由标题生成，同一篇文章所有记忆共享 slug，重抓时才能 supersede 旧条；URL 同时放 content 与 `source:<url>` concept。
- **去重门**（`dedupgate.py` + `jaccard.py`）：写入前用与 agentmemory 相同的分词（CJK 双字 bigram、ASCII 按空白）算 Jaccard，超过 `dedup_threshold`（默认 0.7，必须与 agentmemory 的硬编码一致）的同类要点丢弃，保证同文章的要点不会在 agentmemory 里互相 supersede。这是最重要的正确性不变量。
- **本地 store**（`store.py`，SQLite 两张表）：`feeds` 是订阅列表的唯一真相，配置文件里的 `ingest.feeds` 只是启动时的导入源（已存在的行不覆盖，删除用 `removed=1` 墓碑）；`articles` 只记 feed 文章（canonical_url、slug、content_hash、status、memory_ids）。手动提交（CLI `ingest` / 网页）**不写 store**。
- **调度器**（`scheduler.py`）：按 feed 的 `poll_interval` 轮询，URL 在 store 中已存在即跳过；每轮最多 `max_articles_per_cycle` 篇。
- **抓取安全**（`fetcher.py` + `urlguard.py`）：解析 DNS 后校验地址（拒 loopback/私网/链路本地、非 http(s)），并把连接钉在已校验的 IP 上防 DNS rebinding；最多 3 次重定向且每跳重校验。
- **配置**（`config.py`）：优先级 环境变量 > TOML 文件（`WEB_INGEST_CONFIG`）> 默认值；每个 TOML 键恰有一个等价环境变量（见 `ENV_BY_KEY`）；未知 section/key 直接启动报错。三个 secret（`AGENTMEMORY_SECRET`、`LLM_API_KEY`、`WEB_INGEST_WEB_TOKEN`）各自支持 `*_FILE` 文件形式且优先级最高。只有 `config.py` 读环境变量。
- **网页**（`webapp.py` + `templates.py` + `auth.py`）：标准库 `ThreadingHTTPServer`，除 `/login` 外全部要求内存会话（`HttpOnly` + `SameSite=Strict`），token 恒定时间比较，登录失败有递增延迟；变更类请求校验 `Origin`。

设计契约文档在 `docs/superpowers/specs/2026-12-02-web-knowledge-ingest-design.md`，改代码前先读；仓库里存在设计与实现的已知偏差（如 slug 复用、内容 hash 变更重抓、feed 自动禁用未实现），修改相关逻辑时注意。

## 发布与 CI

- 每次 push 到 `main` 触发 `ci` workflow：Python 3.11/3.12 测试、ruff、Docker 镜像构建与非 root 校验。
- 发版：版本 tag 即版本号，`git tag v0.3.0 && git push origin main --tags` 触发 `release` workflow（wheel + sdist + GHCR 镜像 + GitHub Release），tag 必须与 `pyproject.toml` 一致，不一致会失败。tag 也可在 Actions 页用 `workflow_dispatch` 手动触发。
