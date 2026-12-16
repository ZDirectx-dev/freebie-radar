from __future__ import annotations

import argparse
import re
import sys
from datetime import date
from pathlib import Path

from . import __version__
from .core import (
    Resource,
    assess_all,
    atomic_write_text,
    load_resources,
    save_resources,
)
from .report import deadline_text, html_report, markdown_report, terminal_report

DEFAULT_CONFIG = "freebies.json"
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _parse_date_arg(value: str) -> date:
    if not _DATE_RE.match(value):
        raise argparse.ArgumentTypeError(f"日期必须是 YYYY-MM-DD 格式：{value!r}")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"不是有效日期：{value!r}") from None


def _add_global_options(parser: argparse.ArgumentParser) -> None:
    # default=SUPPRESS：让 -c/--today 放在子命令前后都生效，后出现的值优先
    parser.add_argument(
        "-c",
        "--config",
        default=argparse.SUPPRESS,
        help=f"配置文件路径（默认 {DEFAULT_CONFIG}；可放在子命令前后）",
    )
    parser.add_argument(
        "--today",
        type=_parse_date_arg,
        default=argparse.SUPPRESS,
        metavar="YYYY-MM-DD",
        help="以指定日期为基准日（默认今天；可放在子命令前后）",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="freebie-radar", description="追踪免费云、存储与 AI 额度的到期和闲置风险"
    )
    parser.add_argument(
        "--version", action="version", version=f"freebie-radar {__version__}"
    )
    _add_global_options(parser)
    sub = parser.add_subparsers(dest="command", required=True)

    scan = sub.add_parser("scan", help="扫描并按风险排序（有紧急资源时退出码 2）")
    _add_global_options(scan)
    listing = sub.add_parser("list", help="列出全部资源")
    _add_global_options(listing)

    add = sub.add_parser("add", help="添加一个免费资源（会覆盖写回配置文件）")
    _add_global_options(add)
    add.add_argument("name", help="资源名称（不能与已有资源重名）")
    add.add_argument("--category", default="other", help="分类（默认 other）")
    add.add_argument("--quota", default="", help="额度说明，如 '1 TB'")
    add.add_argument(
        "--used-percent", type=float, help="额度已用百分比，0–100 的数字"
    )
    add.add_argument("--expires-on", metavar="YYYY-MM-DD", help="到期日")
    add.add_argument("--idle-deadline", metavar="YYYY-MM-DD", help="固定闲置删除日")
    add.add_argument(
        "--idle-after-days",
        type=int,
        metavar="N",
        help="连续 N 天未使用即闲置删除（与上次使用日期联动，touch 后顺延）",
    )
    add.add_argument("--last-used-on", metavar="YYYY-MM-DD", help="上次真实使用日期")
    add.add_argument("--url", default="", help="控制台链接（仅 http/https）")
    add.add_argument("--notes", default="", help="备注（不要写密码/Token/Cookie）")

    touch = sub.add_parser("touch", help="记录资源被真实使用过（默认今天）")
    _add_global_options(touch)
    touch.add_argument("name", help="资源名称")
    touch.add_argument(
        "--date",
        type=_parse_date_arg,
        metavar="YYYY-MM-DD",
        help="补录真实使用日期（不能晚于基准日）",
    )

    report = sub.add_parser("report", help="导出 Markdown 或 HTML 报告")
    _add_global_options(report)
    report.add_argument("--format", choices=("markdown", "html"), default="markdown")
    report.add_argument("-o", "--output", help="输出文件；省略则打印到终端")
    return parser


def _load_or_empty(path: str) -> list[Resource]:
    return load_resources(path) if Path(path).exists() else []


def _load_required(path: str) -> list[Resource]:
    if not Path(path).exists():
        raise ValueError(
            f"找不到配置文件：{path}（先用 add 添加资源，或用 -c 指定路径）"
        )
    return load_resources(path)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config: str = getattr(args, "config", DEFAULT_CONFIG)
    today: date = getattr(args, "today", None) or date.today()
    try:
        if args.command == "add":
            resources = _load_or_empty(config)
            item = Resource.from_dict(
                {
                    "name": args.name,
                    "category": args.category,
                    "quota": args.quota,
                    "used_percent": args.used_percent,
                    "expires_on": args.expires_on,
                    "idle_deadline": args.idle_deadline,
                    "idle_after_days": args.idle_after_days,
                    "last_used_on": args.last_used_on,
                    "url": args.url,
                    "notes": args.notes,
                }
            )
            if any(r.name.casefold() == item.name.casefold() for r in resources):
                raise ValueError(f"资源已存在：{item.name}")
            resources.append(item)
            save_resources(config, resources)
            print(f"已加入雷达：{item.name}")
            return 0

        resources = _load_required(config)
        if args.command == "list":
            if not resources:
                print("雷达里还没有资源。先用 add 命令加一个吧。")
            for item in resources:
                deadline = deadline_text(assess_all([item], today)[0])
                suffix = f" · 最近期限 {deadline}" if deadline else ""
                print(f"- {item.name} [{item.category}] {item.quota}{suffix}".rstrip())
            return 0
        if args.command == "touch":
            used_on = args.date or today
            if used_on > today:
                raise ValueError(
                    f"补录日期不能晚于基准日：{used_on.isoformat()} > {today.isoformat()}"
                )
            updated: list[Resource] = []
            found: Resource | None = None
            for item in resources:
                if item.name.casefold() == args.name.casefold():
                    data = item.to_dict()
                    data["last_used_on"] = used_on.isoformat()
                    item = Resource.from_dict(data)
                    found = item
                updated.append(item)
            if found is None:
                raise ValueError(f"找不到资源：{args.name}")
            save_resources(config, updated)
            message = f"已记录真实使用：{found.name}（{used_on.isoformat()}）"
            idle_deadline = found.effective_idle_deadline
            if idle_deadline is not None:
                message += f"；闲置删除日为 {idle_deadline.isoformat()}"
            print(message)
            return 0

        assessed = assess_all(resources, today)
        if args.command == "scan":
            print(terminal_report(assessed))
            return 2 if any(item.level == "critical" for item in assessed) else 0
        if args.command == "report":
            content = (
                html_report(assessed, today)
                if args.format == "html"
                else markdown_report(assessed, today)
            )
            if args.output:
                atomic_write_text(args.output, content, mode=0o600)
                print(f"报告已写入：{args.output}")
            else:
                print(content, end="" if content.endswith("\n") else "\n")
            return 0
    except FileNotFoundError as exc:
        print(f"错误：找不到文件：{exc.filename or config}", file=sys.stderr)
        return 1
    except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
