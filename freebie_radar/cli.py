from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from .core import Resource, assess_all, load_resources, save_resources
from .report import html_report, markdown_report, terminal_report

DEFAULT_CONFIG = "freebies.json"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="freebie-radar", description="追踪免费云、存储与 AI 额度的到期和闲置风险"
    )
    parser.add_argument("-c", "--config", default=DEFAULT_CONFIG, help="配置文件路径")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("scan", help="扫描并按风险排序")
    sub.add_parser("list", help="列出全部资源")

    add = sub.add_parser("add", help="添加一个免费资源")
    add.add_argument("name")
    add.add_argument("--category", default="other")
    add.add_argument("--quota", default="")
    add.add_argument("--used-percent", type=float)
    add.add_argument("--expires-on", help="YYYY-MM-DD")
    add.add_argument("--idle-deadline", help="YYYY-MM-DD")
    add.add_argument("--last-used-on", help="YYYY-MM-DD")
    add.add_argument("--url", default="")
    add.add_argument("--notes", default="")

    touch = sub.add_parser("touch", help="把资源标记为今天真实使用过")
    touch.add_argument("name")

    report = sub.add_parser("report", help="导出 Markdown 或 HTML 报告")
    report.add_argument("--format", choices=("markdown", "html"), default="markdown")
    report.add_argument("-o", "--output", help="输出文件；省略则打印")
    return parser


def _load_or_empty(path: str) -> list[Resource]:
    return load_resources(path) if Path(path).exists() else []


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "add":
            resources = _load_or_empty(args.config)
            item = Resource.from_dict(
                {
                    "name": args.name,
                    "category": args.category,
                    "quota": args.quota,
                    "used_percent": args.used_percent,
                    "expires_on": args.expires_on,
                    "idle_deadline": args.idle_deadline,
                    "last_used_on": args.last_used_on,
                    "url": args.url,
                    "notes": args.notes,
                }
            )
            if any(r.name.casefold() == item.name.casefold() for r in resources):
                raise ValueError(f"资源已存在：{item.name}")
            resources.append(item)
            save_resources(args.config, resources)
            print(f"已加入雷达：{item.name}")
            return 0

        resources = load_resources(args.config)
        if args.command == "list":
            for item in resources:
                print(f"- {item.name} [{item.category}] {item.quota}".rstrip())
            return 0
        if args.command == "touch":
            updated = []
            found = False
            for item in resources:
                if item.name.casefold() == args.name.casefold():
                    data = item.to_dict()
                    data["last_used_on"] = date.today().isoformat()
                    item = Resource.from_dict(data)
                    found = True
                updated.append(item)
            if not found:
                raise ValueError(f"找不到资源：{args.name}")
            save_resources(args.config, updated)
            print(f"已记录真实使用：{args.name}（{date.today().isoformat()}）")
            return 0

        assessed = assess_all(resources)
        if args.command == "scan":
            print(terminal_report(assessed))
            return 2 if any(item.level == "critical" for item in assessed) else 0
        if args.command == "report":
            content = html_report(assessed) if args.format == "html" else markdown_report(assessed)
            if args.output:
                Path(args.output).write_text(content, encoding="utf-8")
                print(f"报告已写入：{args.output}")
            else:
                print(content, end="")
            return 0
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
