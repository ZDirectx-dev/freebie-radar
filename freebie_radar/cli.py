from __future__ import annotations

import argparse
import re
import sys
from datetime import date
from pathlib import Path

from . import __version__
from .core import (
    LEVEL_ORDER,
    Resource,
    assess_all,
    atomic_write_text,
    config_lock,
    filter_by_level,
    level_summary,
    load_resources,
    sanitize_inline,
    save_resources,
)
from .report import (
    deadline_text,
    html_report,
    json_report,
    markdown_report,
    terminal_report,
)

DEFAULT_CONFIG = "freebies.json"
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _real_today() -> date:
    """真实今天；独立函数便于测试打桩。"""
    return date.today()


def _translate_argparse_error(message: str) -> str:
    """把 argparse 的英文报错翻成中文（覆盖常见情形，其余保留原文）。"""
    patterns = [
        (r"^the following arguments are required: (.+)$", r"缺少必填参数：\1"),
        (r"^unrecognized arguments: (.+)$", r"无法识别的参数：\1"),
        (
            r"^argument (.+): invalid float value: (.+)$",
            r"参数 \1 的值不是有效数字：\2",
        ),
        (
            r"^argument (.+): invalid int value: (.+)$",
            r"参数 \1 的值不是有效整数：\2",
        ),
        (
            r"^argument (.+): invalid choice: (.+) \(choose from (.+)\)$",
            r"参数 \1 的值无效：\2（可选：\3）",
        ),
        (r"^argument (.+): expected one argument$", r"参数 \1 缺少取值"),
        (r"^argument (.+): (.+)$", r"参数 \1：\2"),
    ]
    for pattern, replacement in patterns:
        translated, count = re.subn(pattern, replacement, message)
        if count:
            return translated
    return message


class ChineseArgumentParser(argparse.ArgumentParser):
    """参数错误统一中文报错并退出 1；退出码 2 只表示 scan 有紧急资源。"""

    def error(self, message: str) -> None:  # type: ignore[override]
        self.print_usage(sys.stderr)
        print(f"错误：{sanitize_inline(_translate_argparse_error(message))}", file=sys.stderr)
        raise SystemExit(1)


def _parse_date_arg(value: str) -> date:
    if not _DATE_RE.match(value):
        raise argparse.ArgumentTypeError(f"日期必须是 YYYY-MM-DD 格式：{value!r}")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"不是有效日期：{value!r}") from None


def _add_global_options(
    parser: argparse.ArgumentParser, *, allow_today: bool = True
) -> None:
    # default=SUPPRESS：让 -c/--today 放在子命令前后都生效，后出现的值优先
    parser.add_argument(
        "-c",
        "--config",
        default=argparse.SUPPRESS,
        help=f"配置文件路径（默认 {DEFAULT_CONFIG}；可放在子命令前后）",
    )
    # 写命令 add/touch：--today 仍注册以便中文拒绝，但 help 不展示，
    # 避免帮助里出现一个必然报错的选项
    parser.add_argument(
        "--today",
        type=_parse_date_arg,
        default=argparse.SUPPRESS,
        metavar="YYYY-MM-DD",
        help=(
            "基准日，默认今天（只读命令专用）"
            if allow_today
            else argparse.SUPPRESS
        ),
    )


def build_parser() -> argparse.ArgumentParser:
    parser = ChineseArgumentParser(
        prog="freebie-radar", description="追踪免费云、存储与 AI 额度的到期和闲置风险"
    )
    parser.add_argument(
        "--version", action="version", version=f"freebie-radar {__version__}"
    )
    _add_global_options(parser)
    sub = parser.add_subparsers(
        dest="command", required=True, parser_class=ChineseArgumentParser
    )

    scan = sub.add_parser("scan", help="扫描并按风险排序（有紧急资源时退出码 2）")
    _add_global_options(scan)
    scan.add_argument(
        "--json", action="store_true", help="输出机器可读的 JSON（schema_version 1）"
    )
    scan.add_argument(
        "--min-level",
        choices=LEVEL_ORDER,
        default="ok",
        help="只输出不低于该风险等级的资源（默认 ok，即全部）",
    )
    listing = sub.add_parser("list", help="列出全部资源")
    _add_global_options(listing)

    add = sub.add_parser("add", help="添加一个免费资源（会覆盖写回配置文件）")
    _add_global_options(add, allow_today=False)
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
    add.add_argument(
        "--reset-every-days", type=int, metavar="N",
        help="每 N 天重置一次额度（与 --reset-anchor-on 成对）",
    )
    add.add_argument(
        "--reset-anchor-on", metavar="YYYY-MM-DD",
        help="重置锚点：上次重置日或开通日（与 --reset-every-days 成对）",
    )
    add.add_argument("--url", default="", help="控制台链接（仅 http/https）")
    add.add_argument("--notes", default="", help="备注（不要写密码/Token/Cookie）")

    touch = sub.add_parser("touch", help="记录资源被真实使用过（默认今天）")
    _add_global_options(touch, allow_today=False)
    touch.add_argument("name", help="资源名称")
    touch.add_argument(
        "--date",
        type=_parse_date_arg,
        metavar="YYYY-MM-DD",
        help="补录真实使用日期（不能晚于今天；早于已记录日期需加 --force）",
    )
    touch.add_argument(
        "--force",
        action="store_true",
        help="允许把上次使用日期改到更早（默认拒绝，避免闲置删除日被误提前）",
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
            f"找不到配置文件：{sanitize_inline(path)}（先用 add 添加资源，或用 -c 指定路径）"
        )
    return load_resources(path)


def _do_add(args: argparse.Namespace, config: str) -> int:
    # 先校验新资源再加锁，参数错误时不创建锁文件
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
            "reset_every_days": args.reset_every_days,
            "reset_anchor_on": args.reset_anchor_on,
            "url": args.url,
            "notes": args.notes,
        }
    )
    # 配置内容也在锁外先校验（含重名预检）：加锁前校验失败不创建
    # 锁文件；锁内重读并复检防并发改动，复检失败时锁文件按设计保留
    existing = _load_or_empty(config)
    if any(r.name.casefold() == item.name.casefold() for r in existing):
        raise ValueError(f"资源已存在：{sanitize_inline(item.name)}")
    with config_lock(config):
        resources = _load_or_empty(config)
        if any(r.name.casefold() == item.name.casefold() for r in resources):
            raise ValueError(f"资源已存在：{sanitize_inline(item.name)}")
        resources.append(item)
        save_resources(config, resources)
    print(f"已加入雷达：{sanitize_inline(item.name)}")
    return 0


def _check_touch_target(
    resources: list[Resource], name: str, used_on: date, force: bool
) -> None:
    """校验 touch 目标存在且日期不倒退（锁外预检与锁内复检共用）。"""
    for item in resources:
        if item.name.casefold() == name.casefold():
            if (
                item.last_used_on is not None
                and used_on < item.last_used_on
                and not force
            ):
                raise ValueError(
                    f"拒绝把上次使用日期倒退：已记录 {item.last_used_on.isoformat()}，"
                    f"新日期 {used_on.isoformat()} 更早；确需修改请加 --force"
                )
            return
    raise ValueError(f"找不到资源：{sanitize_inline(name)}")


def _do_touch(args: argparse.Namespace, config: str) -> int:
    today = _real_today()
    used_on = args.date or today
    if used_on > today:
        raise ValueError(
            f"补录日期不能晚于今天：{used_on.isoformat()} > {today.isoformat()}"
        )
    # 配置内容与目标也在锁外先校验：加锁前校验失败不创建锁文件；
    # 锁内重读并复检防并发改动，复检失败时锁文件按设计保留
    _check_touch_target(
        _load_required(config), args.name, used_on, args.force
    )
    with config_lock(config):
        resources = _load_required(config)
        _check_touch_target(resources, args.name, used_on, args.force)
        updated: list[Resource] = []
        found: Resource | None = None
        for item in resources:
            if item.name.casefold() == args.name.casefold():
                data = item.to_dict()
                data["last_used_on"] = used_on.isoformat()
                item = Resource.from_dict(data)
                found = item
            updated.append(item)
        if found is None:  # pragma: no cover - 上面复检已保证存在
            raise ValueError(f"找不到资源：{sanitize_inline(args.name)}")
        save_resources(config, updated)
    message = f"已记录真实使用：{sanitize_inline(found.name)}（{used_on.isoformat()}）"
    idle_deadline = found.effective_idle_deadline
    if idle_deadline is not None:
        message += f"；闲置删除日为 {idle_deadline.isoformat()}"
    print(message)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config: str = getattr(args, "config", DEFAULT_CONFIG)
    baseline: date | None = getattr(args, "today", None)
    try:
        if args.command in ("add", "touch"):
            if baseline is not None:
                raise ValueError(
                    "--today 只适用于只读命令 scan/list/report，"
                    f"{args.command} 是写操作，不接受 --today"
                )
            if args.command == "add":
                return _do_add(args, config)
            return _do_touch(args, config)

        today = baseline or _real_today()
        resources = _load_required(config)
        if args.command == "list":
            if not resources:
                print("雷达里还没有资源。先用 add 命令加一个吧。")
            for item in resources:
                assessed_item = assess_all([item], today)[0]
                deadline = deadline_text(assessed_item)
                parts = [
                    f"- {sanitize_inline(item.name)} [{sanitize_inline(item.category)}]"
                ]
                if item.quota:
                    parts.append(sanitize_inline(item.quota))
                if deadline:
                    parts.append(f"最近期限 {sanitize_inline(deadline)}")
                if assessed_item.next_reset_on is not None:
                    parts.append(
                        f"下次重置 {assessed_item.next_reset_on.isoformat()}"
                    )
                print(" · ".join(parts))
            return 0

        assessed = assess_all(resources, today)
        if args.command == "scan":
            shown = filter_by_level(assessed, args.min_level)
            if args.json:
                print(json_report(shown, today, level_summary(assessed)), end="")
            elif shown or not assessed:
                print(terminal_report(shown))
            else:
                print(f"没有达到 {args.min_level} 及以上风险的资源。")
            # 退出码按全部资源判定，过滤不改变语义
            return 2 if any(item.level == "critical" for item in assessed) else 0
        # report
        content = (
            html_report(assessed, today)
            if args.format == "html"
            else markdown_report(assessed, today)
        )
        if args.output:
            atomic_write_text(args.output, content, mode=0o600)
            print(f"报告已写入：{sanitize_inline(args.output)}")
        else:
            print(content, end="" if content.endswith("\n") else "\n")
        return 0
    except FileNotFoundError as exc:
        if exc.filename:
            print(f"错误：找不到文件：{sanitize_inline(str(exc.filename))}", file=sys.stderr)
        else:  # 原子写等已带目标路径的中文信息
            print(f"错误：{sanitize_inline(str(exc))}", file=sys.stderr)
        return 1
    except OverflowError:
        print("错误：数值或日期超出可处理范围，请检查配置", file=sys.stderr)
        return 1
    except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
        print(f"错误：{sanitize_inline(str(exc))}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
