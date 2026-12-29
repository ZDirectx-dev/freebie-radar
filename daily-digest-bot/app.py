#!/usr/bin/env python3
"""Daily digest bot: new arXiv papers + releases of starred GitHub repos.

Stdlib only. Serves:
  /            HTML digest page
  /digest.json structured digest for automation
  /refresh     force a refresh (GET)
  /health      liveness

Refreshes on startup and daily at REFRESH_HOUR_CST (default 07:30 Asia/Shanghai).
"""
import concurrent.futures
import html
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CST = timezone(timedelta(hours=8))
PORT = int(os.environ.get("PORT", "3000"))
GITHUB_USER = os.environ.get("GITHUB_USER", "ZDirectx-dev")
ARXIV_QUERY = os.environ.get(
    "ARXIV_QUERY", "cat:cs.AI OR cat:cs.CL OR cat:cs.LG OR cat:cs.CV"
)
ARXIV_MAX = int(os.environ.get("ARXIV_MAX", "15"))
WINDOW_HOURS = int(os.environ.get("WINDOW_HOURS", "72"))
REFRESH_HOUR = int(os.environ.get("REFRESH_HOUR_CST", "7"))
REFRESH_MINUTE = int(os.environ.get("REFRESH_MINUTE_CST", "30"))
UA = {"User-Agent": "daily-digest-bot/1.0 (+https://github.com/ZDirectx-dev)"}

_state = {"digest": None, "refreshing": False}
_lock = threading.Lock()


def fetch(url, timeout=20):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def parse_dt(s):
    if not s:
        return None
    s = s.strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


def fetch_papers(since):
    q = urllib.parse.urlencode(
        {
            "search_query": ARXIV_QUERY,
            "start": 0,
            "max_results": ARXIV_MAX * 2,
            "sortBy": "submittedDate",
            "sortOrder": "descending",
        }
    )
    root = ET.fromstring(fetch(f"https://export.arxiv.org/api/query?{q}", 30))
    ns = {"a": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
    papers = []
    for e in root.findall("a:entry", ns):
        published = parse_dt(e.findtext("a:published", "", ns))
        if published and published < since:
            continue
        title = re.sub(r"\s+", " ", e.findtext("a:title", "", ns)).strip()
        summary = re.sub(r"\s+", " ", e.findtext("a:summary", "", ns)).strip()
        authors = [a.findtext("a:name", "", ns) for a in e.findall("a:author", ns)]
        cats = [c.get("term") for c in e.findall("a:category", ns)]
        papers.append(
            {
                "title": title,
                "url": e.findtext("a:id", "", ns),
                "published": published.isoformat() if published else None,
                "authors": authors[:6],
                "categories": cats,
                "abstract": summary[:600],
            }
        )
        if len(papers) >= ARXIV_MAX:
            break
    return papers


def starred_repos():
    repos, page = [], 1
    while True:
        url = (
            f"https://api.github.com/users/{GITHUB_USER}/starred"
            f"?per_page=100&page={page}"
        )
        batch = json.loads(fetch(url, 30))
        if not batch:
            break
        repos.extend(r["full_name"] for r in batch)
        if len(batch) < 100:
            break
        page += 1
    return repos


def repo_releases(full_name, since):
    try:
        root = ET.fromstring(
            fetch(f"https://github.com/{full_name}/releases.atom", 15)
        )
    except Exception:
        return []
    ns = {"a": "http://www.w3.org/2005/Atom"}
    out = []
    for e in root.findall("a:entry", ns)[:3]:
        updated = parse_dt(e.findtext("a:updated", "", ns))
        if not updated or updated < since:
            continue
        link = e.find("a:link", ns)
        content = re.sub(r"<[^>]+>", " ", e.findtext("a:content", "", ns) or "")
        out.append(
            {
                "repo": full_name,
                "title": (e.findtext("a:title", "", ns) or "").strip(),
                "url": link.get("href") if link is not None else "",
                "updated": updated.isoformat(),
                "notes": re.sub(r"\s+", " ", html.unescape(content)).strip()[:500],
            }
        )
    return out


def fetch_releases(since):
    repos = starred_repos()
    releases = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
        for batch in ex.map(lambda r: repo_releases(r, since), repos):
            releases.extend(batch)
    releases.sort(key=lambda r: r["updated"], reverse=True)
    return repos, releases

def translate_zh(text):
    """Best-effort en->zh-CN via public Google Translate endpoints."""
    if not text:
        return ""
    text = text[:1500]
    try:
        q = urllib.parse.urlencode(
            {"client": "dict-chrome-ex", "sl": "en", "tl": "zh-CN", "q": text}
        )
        data = json.loads(fetch(f"https://clients5.google.com/translate_a/t?{q}", 15))
        if isinstance(data, list) and data and isinstance(data[0], str):
            return data[0].strip()
    except Exception:
        pass
    try:
        q = urllib.parse.urlencode(
            {"client": "gtx", "sl": "en", "tl": "zh-CN", "dt": "t", "q": text}
        )
        data = json.loads(fetch(f"https://translate.google.com/translate_a/single?{q}", 15))
        return "".join(seg[0] for seg in data[0] if seg and seg[0]).strip()
    except Exception:
        return ""


def translate_papers(papers):
    def one(paper):
        paper["title_zh"] = translate_zh(paper["title"])
        paper["abstract_zh"] = translate_zh(paper["abstract"])
        return paper
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
        return list(ex.map(one, papers))


def refresh():
    while True:
        with _lock:
            if not _state["refreshing"]:
                _state["refreshing"] = True
                break
        time.sleep(1)
    try:
        now = datetime.now(timezone.utc)
        since = now - timedelta(hours=WINDOW_HOURS)
        errors = []
        papers, repos, releases = [], [], []
        try:
            papers = translate_papers(fetch_papers(since))
        except Exception as exc:  # keep serving the other half
            errors.append(f"arxiv: {exc}")
        try:
            repos, releases = fetch_releases(since)
        except Exception as exc:
            errors.append(f"github: {exc}")
        digest = {
            "generated_at": now.astimezone(CST).isoformat(),
            "window_hours": WINDOW_HOURS,
            "arxiv_query": ARXIV_QUERY,
            "github_user": GITHUB_USER,
            "starred_count": len(repos),
            "papers": papers,
            "releases": releases,
            "errors": errors,
        }
        with _lock:
            _state["digest"] = digest
        return digest
    finally:
        with _lock:
            _state["refreshing"] = False


def scheduler():
    while True:
        now = datetime.now(CST)
        target = now.replace(
            hour=REFRESH_HOUR, minute=REFRESH_MINUTE, second=0, microsecond=0
        )
        if target <= now:
            target += timedelta(days=1)
        time.sleep(max(60, (target - now).total_seconds()))
        try:
            refresh()
        except Exception:
            pass


def render_html(d):
    if not d:
        return ("<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
                "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
                "<title>每日速递</title></head><body style=\"font-family:system-ui;"
                "padding:2rem 1rem\"><h1>每日速递</h1><p>正在生成，稍后刷新。</p>"
                "</body></html>")
    esc = html.escape

    def paper_card(p):
        title_zh = p.get("title_zh") or p["title"]
        abstract_zh = p.get("abstract_zh") or p["abstract"]
        return f"""<article class="card">
<a class="title" href="{esc(p["url"])}">{esc(title_zh)}</a>
<div class="en">{esc(p["title"])}</div>
<div class="meta">{esc(" · ".join(p["categories"]))}</div>
<p>{esc(abstract_zh)}</p>
<details><summary>英文摘要</summary><p class="en">{esc(p["abstract"])}</p></details>
</article>"""

    def release_card(r):
        return f"""<article class="card">
<a class="title" href="{esc(r["url"])}">{esc(r["repo"])}</a>
<div class="ver">{esc(r["title"])}</div>
<div class="meta">{esc(r["updated"][:16].replace("T", " "))}</div>
<p>{esc(r["notes"])}</p>
</article>"""

    papers = "".join(paper_card(p) for p in d["papers"]) or \
        '<article class="card">窗口内没有新论文。</article>'
    releases = "".join(release_card(r) for r in d["releases"]) or \
        '<article class="card">窗口内 star 仓库没有新 release。</article>'
    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>每日速递</title><style>
*{{box-sizing:border-box}}
:root{{--bg:#f6f7f9;--card:#fff;--text:#1a1a1a;--muted:#8a8f98;--accent:#2563eb;--border:#e6e8ec}}
@media (prefers-color-scheme:dark){{:root{{--bg:#111318;--card:#1b1e24;--text:#eceef1;--muted:#9aa1ab;--accent:#6ea8fe;--border:#2a2e36}}}}
body{{margin:0;background:var(--bg);color:var(--text);font-family:system-ui,-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;font-size:16px;line-height:1.65;-webkit-text-size-adjust:100%}}
header{{position:sticky;top:0;background:var(--bg);padding:.9rem 1rem .5rem;border-bottom:1px solid var(--border);z-index:10}}
h1{{font-size:1.35rem;margin:0}}
.sub{{color:var(--muted);font-size:.82rem;margin-top:.2rem}}
nav{{display:flex;gap:.5rem;margin-top:.6rem}}
nav a{{flex:1;text-align:center;padding:.55rem 0;border:1px solid var(--border);border-radius:999px;background:var(--card);color:var(--text);text-decoration:none;font-size:.92rem}}
main{{max-width:760px;margin:0 auto;padding:.8rem .8rem 3rem}}
h2{{font-size:1.1rem;margin:1.4rem .2rem .7rem}}
.card{{background:var(--card);border:1px solid var(--border);border-radius:14px;padding:1rem;margin-bottom:.8rem;overflow-wrap:anywhere}}
.title{{display:block;font-size:1.05rem;font-weight:650;color:var(--text);text-decoration:none;line-height:1.45}}
.title:active{{color:var(--accent)}}
.en{{color:var(--muted);font-size:.86rem;margin-top:.25rem;line-height:1.5}}
.ver{{color:var(--accent);font-weight:600;margin-top:.2rem}}
.meta{{color:var(--muted);font-size:.8rem;margin-top:.35rem}}
.card p{{margin:.6rem 0 0;font-size:.95rem}}
details{{margin-top:.6rem}}
summary{{color:var(--accent);font-size:.88rem;padding:.3rem 0;cursor:pointer}}
footer{{text-align:center;color:var(--muted);font-size:.82rem;padding:1rem}}
footer a{{color:var(--accent)}}
</style></head><body>
<header><h1>每日速递</h1>
<div class="sub">{esc(d["generated_at"][:16].replace("T", " "))} 生成 · 窗口 {d["window_hours"]} 小时 · star {d["starred_count"]} 个仓库</div>
<nav><a href="#papers">新论文 {len(d["papers"])}</a><a href="#releases">新 Release {len(d["releases"])}</a><a href="/refresh">刷新</a></nav>
</header>
<main>
<h2 id="papers">新论文</h2>{papers}
<h2 id="releases">Star 仓库新 Release</h2>{releases}
</main>
<footer><a href="/digest.json">JSON 数据</a></footer>
</body></html>"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        if path == "/health":
            body, ctype = b'{"ok":true}', "application/json"
        elif path == "/refresh":
            d = refresh()
            body = json.dumps(d, ensure_ascii=False).encode()
            ctype = "application/json; charset=utf-8"
        elif path == "/digest.json":
            d = _state["digest"] or refresh()
            body = json.dumps(d, ensure_ascii=False).encode()
            ctype = "application/json; charset=utf-8"
        elif path == "/":
            body = render_html(_state["digest"]).encode()
            ctype = "text/html; charset=utf-8"
        else:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    threading.Thread(target=refresh, daemon=True).start()
    threading.Thread(target=scheduler, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
