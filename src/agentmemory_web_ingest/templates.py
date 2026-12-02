"""The page's HTML.

Assembled by string replacement rather than by str.format: the CSS contains
braces, and format would try to interpret them as field names. That is
acceptable at this size — one page, one form, one list — and it keeps the
service free of a template engine and of any client-side dependency.
"""

from __future__ import annotations

LOGIN_PAGE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Web Knowledge Ingest</title>
<style>
  body { font-family: system-ui, sans-serif; margin: 2rem auto; max-width: 48rem;
         padding: 0 1rem; color: #222; }
  h1 { font-size: 1.4rem; }
  h2 { font-size: 1.1rem; margin-top: 2rem; }
  input[type=url], input[type=password] { padding: .4rem; width: 22rem; }
  button { padding: .4rem .8rem; cursor: pointer; }
  .feed { border-top: 1px solid #ddd; padding: .6rem 0; }
  .meta { color: #666; font-size: .85rem; }
  .error { color: #b00; }
  .ok { color: #070; }
  .muted { color: #888; font-size: .85rem; }
</style>
</head>
<body>
<h1>Web Knowledge Ingest</h1>
<div class="error">{error}</div>
<form method="post" action="/login">
  <p><input type="password" name="token" placeholder="Token" autofocus></p>
  <p><button type="submit">登录</button></p>
</form>
</body>
</html>
"""

PAGE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Web Knowledge Ingest</title>
<style>
  body { font-family: system-ui, sans-serif; margin: 2rem auto; max-width: 48rem;
         padding: 0 1rem; color: #222; }
  h1 { font-size: 1.4rem; }
  h2 { font-size: 1.1rem; margin-top: 2rem; }
  input[type=url] { padding: .4rem; width: 22rem; }
  button { padding: .4rem .8rem; cursor: pointer; }
  .feed { border-top: 1px solid #ddd; padding: .6rem 0; }
  .meta { color: #666; font-size: .85rem; }
  .error { color: #b00; }
  .ok { color: #070; }
  .muted { color: #888; font-size: .85rem; }
</style>
</head>
<body>
<h1>Web Knowledge Ingest</h1>

<form id="ingest-form">
  <p><input type="url" id="url" placeholder="https://example.com/post" required>
     <button type="submit">抓取</button></p>
</form>
<div id="result"></div>

<h2>订阅 (<span id="feed-count">0</span>)</h2>
<div id="feeds"></div>

<form id="add-feed-form">
  <p><input type="url" id="feed-url" placeholder="https://example.com/feed.xml" required>
     <button type="submit">添加订阅</button></p>
</form>

<script>
const feedsEl = document.getElementById('feeds');
const countEl = document.getElementById('feed-count');

function escapeHtml(value) {
  return String(value === undefined || value === null ? '' : value)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

async function loadFeeds() {
  const response = await fetch('/feeds');
  if (response.status === 401) { window.location = '/login'; return; }
  const feeds = await response.json();
  countEl.textContent = feeds.length;
  feedsEl.innerHTML = feeds.map(feed => {
    const health = feed.failures
      ? `失败 ${feed.failures} 次`
      : (feed.disabled ? '已禁用' : '正常');
    const interval = feed.poll_interval || '默认';
    return `<div class="feed">
      <div><strong>${escapeHtml(feed.title || feed.url)}</strong></div>
      <div class="meta">${escapeHtml(feed.url)} · ${escapeHtml(interval)} min ·
        ${escapeHtml(feed.source)} · ${escapeHtml(health)}</div>
      <button onclick="removeFeed('${encodeURIComponent(feed.url)}')">删除</button>
    </div>`;
  }).join('');
}

async function removeFeed(url) {
  await fetch('/feeds/' + url, { method: 'DELETE' });
  loadFeeds();
}

document.getElementById('ingest-form').addEventListener('submit', async event => {
  event.preventDefault();
  const result = document.getElementById('result');
  result.textContent = '抓取中…';
  const response = await fetch('/ingest', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({ url: document.getElementById('url').value })
  });
  const report = await response.json();
  result.innerHTML = report.status === 'ok'
    ? `<p class="ok">✓ 标题：${escapeHtml(report.title)}<br>` +
      `${report.points_written} 个要点已写入 agentmemory</p>`
    : `<p class="error">✗ ${escapeHtml(report.error)}</p>`;
});

document.getElementById('add-feed-form').addEventListener('submit', async event => {
  event.preventDefault();
  await fetch('/feeds', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({ url: document.getElementById('feed-url').value })
  });
  document.getElementById('feed-url').value = '';
  loadFeeds();
});

loadFeeds();
</script>
</body>
</html>
"""


def login_page(error_html: str = "") -> str:
    """The login form, with an optional error message above it."""
    return LOGIN_PAGE.replace("{error}", error_html)
