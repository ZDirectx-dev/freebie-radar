from __future__ import annotations

import html
from datetime import date

from .core import Assessment, is_safe_url, sanitize_inline

LEVEL_LABEL = {
    "critical": "🔴 紧急",
    "warning": "🟠 警告",
    "watch": "🟡 留意",
    "ok": "🟢 正常",
}

_DEADLINE_LABEL = {"expires": "到期", "idle": "闲置删除"}


def _level_label(level: str) -> str:
    return LEVEL_LABEL.get(level, level)


def deadline_text(item: Assessment) -> str:
    """最近期限的具体日期 + 类型 + 相对天数；无期限返回空串。"""
    if item.next_deadline is None:
        return ""
    label = _DEADLINE_LABEL.get(item.next_deadline_kind or "", "期限")
    stamp = item.next_deadline.isoformat()
    if item.days_left is None:
        return f"{stamp} {label}"
    if item.days_left < 0:
        return f"{stamp} {label}（已过 {-item.days_left} 天）"
    if item.days_left == 0:
        return f"{stamp} {label}（就是今天）"
    return f"{stamp} {label}（{item.days_left} 天后）"


def _score_text(item: Assessment) -> str:
    raw = item.raw_score if item.raw_score is not None else item.score
    if raw > item.score:
        return f"{item.score}/100（原始分 {raw}）"
    return f"{item.score}/100"


def terminal_report(items: list[Assessment]) -> str:
    if not items:
        return "雷达里还没有资源。先用 add 命令加一个吧。"
    lines = ["📡 Freebie Radar · 白嫖雷达", ""]
    for item in items:
        resource = item.resource
        quota = (
            f" · {sanitize_inline(resource.quota)}" if resource.quota else ""
        )
        lines.append(
            f"{_level_label(item.level)}  {sanitize_inline(resource.name)}"
            f" [{sanitize_inline(resource.category)}]"
            f"{quota}  风险 {_score_text(item)}"
        )
        lines.append(f"   {sanitize_inline('；'.join(item.reasons))}")
        deadline = deadline_text(item)
        if deadline:
            lines.append(f"   最近期限：{sanitize_inline(deadline)}")
        if resource.notes:
            lines.append(f"   备注：{sanitize_inline(resource.notes)}")
        if resource.url:
            if is_safe_url(resource.url):
                lines.append(f"   {sanitize_inline(resource.url)}")
            else:
                lines.append("   （链接协议不安全，已隐藏）")
    return "\n".join(lines)


def _md_escape(text: str) -> str:
    """转义 Markdown 表格单元格，防止竖线/链接/HTML/控制符注入破坏表格。"""
    text = sanitize_inline(text)
    text = text.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    for ch in ("\\", "|", "[", "]", "`", "*", "_", "~"):
        text = text.replace(ch, "\\" + ch)
    return text


def _md_url(url: str) -> str:
    """链接目标用尖括号形式，并编码会破坏语法的字符。"""
    url = sanitize_inline(url)
    encoded = (
        url.replace("\\", "%5C")
        .replace("<", "%3C")
        .replace(">", "%3E")
        .replace("(", "%28")
        .replace(")", "%29")
        .replace("|", "%7C")
        .replace('"', "%22")
        .replace("'", "%27")
        .replace("`", "%60")
    )
    return f"<{encoded}>"


def markdown_report(items: list[Assessment], today: date | None = None) -> str:
    today = today or date.today()
    lines = [f"# 📡 Freebie Radar · {today.isoformat()}", ""]
    if not items:
        return "\n".join(lines + ["暂无资源。", ""])
    lines += [
        "| 状态 | 资源 | 分类 | 额度 | 最近期限 | 风险 | 原因 | 备注 |",
        "|---|---|---|---|---|---:|---|---|",
    ]
    for item in items:
        r = item.resource
        name = _md_escape(r.name)
        if r.url and is_safe_url(r.url):
            name = f"[{name}]({_md_url(r.url)})"
        deadline = deadline_text(item)
        lines.append(
            f"| {_level_label(item.level)} | {name} | {_md_escape(r.category)} | "
            f"{_md_escape(r.quota) or '-'} | {_md_escape(deadline) or '-'} | "
            f"{_score_text(item)} | {_md_escape('；'.join(item.reasons))} | "
            f"{_md_escape(r.notes) or '-'} |"
        )
    return "\n".join(lines) + "\n"


def _he(text: str, quote: bool = False) -> str:
    """HTML 转义前先净化控制字符，避免 ANSI/断行注入报告。"""
    return html.escape(sanitize_inline(text), quote=quote)


def html_report(items: list[Assessment], today: date | None = None) -> str:
    today = today or date.today()
    cards = []
    for item in items:
        r = item.resource
        title = _he(r.name)
        if r.url and is_safe_url(r.url):
            title = f'<a href="{_he(r.url, quote=True)}">{title}</a>'
        deadline = deadline_text(item)
        deadline_html = (
            f'<p class="deadline">最近期限：{_he(deadline)}</p>'
            if deadline
            else ""
        )
        notes_html = (
            f'<p class="notes">备注：{_he(r.notes)}</p>' if r.notes else ""
        )
        cards.append(
            f"""<article class="card {_he(item.level, quote=True)}">
  <div class="top"><h2>{title}</h2><span>{_he(_level_label(item.level))}</span></div>
  <p class="meta">{_he(r.category)} · {_he(r.quota or '额度未填写')}</p>
  <div class="bar"><i style="width:{item.score}%"></i></div>
  <p>{_he('；'.join(item.reasons))}</p>
  {deadline_html}
  {notes_html}
  <p class="score">风险 {_score_text(item)}</p>
</article>"""
        )
    body = "\n".join(cards) or "<p>暂无资源。</p>"
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Freebie Radar</title>
<style>
body{{font-family:system-ui,-apple-system,'Segoe UI',sans-serif;
margin:0;background:#0f172a;color:#e2e8f0}}
main{{max-width:980px;margin:auto;padding:32px 18px}} h1{{margin-bottom:4px}} .date{{color:#94a3b8}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:16px;margin-top:24px}}
.card{{background:#1e293b;border:1px solid #334155;border-radius:18px;padding:18px}}
.top{{display:flex;justify-content:space-between;gap:12px;align-items:start}}
h2{{font-size:19px;margin:0}}
a{{color:#7dd3fc;text-decoration:none}} .meta,.score,.deadline{{color:#94a3b8}}
.bar{{height:8px;background:#334155;border-radius:99px;overflow:hidden}}
.bar i{{display:block;height:100%;background:#38bdf8}} .critical .bar i{{background:#f87171}}
.warning .bar i{{background:#fb923c}} .watch .bar i{{background:#facc15}}
.ok .bar i{{background:#4ade80}}
</style></head><body><main>
<h1>📡 Freebie Radar</h1><div class="date">白嫖雷达 · {today.isoformat()}</div>
<section class="grid">{body}</section>
</main></body></html>
"""
