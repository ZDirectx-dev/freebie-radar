from __future__ import annotations

import html
from datetime import date

from .core import Assessment

LEVEL_LABEL = {
    "critical": "🔴 紧急",
    "warning": "🟠 警告",
    "watch": "🟡 留意",
    "ok": "🟢 正常",
}


def terminal_report(items: list[Assessment]) -> str:
    if not items:
        return "雷达里还没有资源。先用 add 命令加一个吧。"
    lines = ["📡 Freebie Radar · 白嫖雷达", ""]
    for item in items:
        resource = item.resource
        quota = f" · {resource.quota}" if resource.quota else ""
        lines.append(
            f"{LEVEL_LABEL[item.level]}  {resource.name} [{resource.category}]{quota}  风险 {item.score}/100"
        )
        lines.append(f"   {'；'.join(item.reasons)}")
        if resource.url:
            lines.append(f"   {resource.url}")
    return "\n".join(lines)


def markdown_report(items: list[Assessment], today: date | None = None) -> str:
    today = today or date.today()
    lines = [f"# 📡 Freebie Radar · {today.isoformat()}", ""]
    if not items:
        return "\n".join(lines + ["暂无资源。", ""])
    lines += ["| 状态 | 资源 | 分类 | 额度 | 风险 | 原因 |", "|---|---|---|---|---:|---|"]
    for item in items:
        r = item.resource
        name = f"[{r.name}]({r.url})" if r.url else r.name
        lines.append(
            f"| {LEVEL_LABEL[item.level]} | {name} | {r.category} | {r.quota or '-'} | "
            f"{item.score} | {'；'.join(item.reasons)} |"
        )
    return "\n".join(lines) + "\n"


def html_report(items: list[Assessment], today: date | None = None) -> str:
    today = today or date.today()
    cards = []
    for item in items:
        r = item.resource
        title = html.escape(r.name)
        if r.url:
            title = f'<a href="{html.escape(r.url, quote=True)}">{title}</a>'
        cards.append(
            f"""<article class="card {item.level}">
  <div class="top"><h2>{title}</h2><span>{LEVEL_LABEL[item.level]}</span></div>
  <p class="meta">{html.escape(r.category)} · {html.escape(r.quota or '额度未填写')}</p>
  <div class="bar"><i style="width:{item.score}%"></i></div>
  <p>{html.escape('；'.join(item.reasons))}</p>
  <p class="score">风险 {item.score}/100</p>
</article>"""
        )
    body = "\n".join(cards) or "<p>暂无资源。</p>"
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Freebie Radar</title>
<style>
body{{font-family:system-ui,-apple-system,'Segoe UI',sans-serif;margin:0;background:#0f172a;color:#e2e8f0}}
main{{max-width:980px;margin:auto;padding:32px 18px}} h1{{margin-bottom:4px}} .date{{color:#94a3b8}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:16px;margin-top:24px}}
.card{{background:#1e293b;border:1px solid #334155;border-radius:18px;padding:18px}}
.top{{display:flex;justify-content:space-between;gap:12px;align-items:start}} h2{{font-size:19px;margin:0}}
a{{color:#7dd3fc;text-decoration:none}} .meta,.score{{color:#94a3b8}} .bar{{height:8px;background:#334155;border-radius:99px;overflow:hidden}}
.bar i{{display:block;height:100%;background:#38bdf8}} .critical .bar i{{background:#f87171}}
.warning .bar i{{background:#fb923c}} .watch .bar i{{background:#facc15}} .ok .bar i{{background:#4ade80}}
</style></head><body><main>
<h1>📡 Freebie Radar</h1><div class="date">白嫖雷达 · {today.isoformat()}</div>
<section class="grid">{body}</section>
</main></body></html>
"""
