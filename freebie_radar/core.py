from __future__ import annotations

import contextlib
import errno
import json
import math
import os
import re
import tempfile
import unicodedata
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

try:  # Unix 文件锁；Windows 等无 fcntl 的平台降级为无锁（见 config_lock）
    import fcntl
except ImportError:  # pragma: no cover - 取决于平台
    fcntl = None  # type: ignore[assignment]

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MAX_IDLE_AFTER_DAYS = 36500  # 100 年，避免 timedelta 溢出
_KNOWN_FIELDS = {
    "name",
    "category",
    "quota",
    "used_percent",
    "expires_on",
    "idle_deadline",
    "idle_after_days",
    "last_used_on",
    "reset_every_days",
    "reset_anchor_on",
    "url",
    "notes",
}
_SAFE_URL_SCHEMES = {"http", "https"}


def is_safe_url(url: str) -> bool:
    """只允许 http/https 且带主机名的 URL。

    拒绝：空白与 Cc/Cf/Cs 类控制字符（含 Cf 类双向控制符）、netloc
    内嵌凭据（user:pass@host）、非法端口、非法 IPv6 等 urlparse 异常。
    私有使用区（Co）与未分配码位（Cn）不拒绝。
    """
    if not url or any(
        ch.isspace() or unicodedata.category(ch) in {"Cc", "Cf", "Cs"}
        for ch in url
    ):
        return False
    try:
        parsed = urlparse(url)
        # 访问 port/hostname 会对非法端口、非法 IPv6 抛 ValueError
        _ = parsed.port
        hostname = parsed.hostname
    except ValueError:
        return False
    if parsed.scheme.lower() not in _SAFE_URL_SCHEMES:
        return False
    if not parsed.netloc or not hostname:
        return False
    return "@" not in parsed.netloc and not parsed.username and not parsed.password


def sanitize_inline(text: str) -> str:
    """把控制字符转成可见转义，防止外部文本注入伪造行或终端控制序列。

    路径、symlink 目标、strerror、资源名、备注等外部文本可能含换行、
    ANSI 转义或双向控制符（Unix 文件名允许换行），直接拼进单行文案会
    伪造出假的第二行或篡改终端显示。错误文案、成功提示与三种报告统一
    使用本函数。与 is_safe_url 对齐，只转义 Cc/Cf/Cs 类字符，另加行/段
    分隔符 Zl/Zp（U+2028/U+2029，同样能断行）；私有使用区（Co）与
    未分配码位（Cn）原样保留，其余字符不变。
    """
    return "".join(
        repr(ch)[1:-1]
        if unicodedata.category(ch) in {"Cc", "Cf", "Cs", "Zl", "Zp"}
        else ch
        for ch in text
    )


# 兼容早期内部调用与既有测试中的私有名称
_sanitize_inline = sanitize_inline


@dataclass(frozen=True)
class Resource:
    name: str
    category: str = "other"
    quota: str = ""
    used_percent: float | None = None
    expires_on: date | None = None
    idle_deadline: date | None = None
    idle_after_days: int | None = None
    last_used_on: date | None = None
    reset_every_days: int | None = None
    reset_anchor_on: date | None = None
    url: str = ""
    notes: str = ""

    @property
    def effective_idle_deadline(self) -> date | None:
        """有效闲置删除日：固定 idle_deadline 与 last_used_on+idle_after_days 取较早者。"""
        candidates: list[date] = []
        if self.idle_deadline is not None:
            candidates.append(self.idle_deadline)
        if self.idle_after_days is not None and self.last_used_on is not None:
            try:
                candidates.append(
                    self.last_used_on + timedelta(days=self.idle_after_days)
                )
            except OverflowError:
                raise ValueError(
                    "字段 last_used_on 与 idle_after_days 组合超出日期范围："
                    f"{self.last_used_on.isoformat()} + {self.idle_after_days} 天"
                ) from None
        return min(candidates) if candidates else None

    def next_reset_on(self, today: date) -> date | None:
        """下次重置日：锚点在未来即锚点本身；否则锚点后第一个周期边界。

        重置日当天视为刚刷新，下次重置是一个周期后（days_left 不为 0）。
        """
        if self.reset_every_days is None or self.reset_anchor_on is None:
            return None
        anchor = self.reset_anchor_on
        if anchor > today:
            return anchor
        cycles = (today - anchor).days // self.reset_every_days + 1
        try:
            return anchor + timedelta(days=cycles * self.reset_every_days)
        except OverflowError:
            raise ValueError(
                "字段 reset_anchor_on 与 reset_every_days 组合超出日期范围："
                f"{anchor.isoformat()} 每 {self.reset_every_days} 天"
            ) from None

    @classmethod
    def from_dict(cls, data: Any, context: str = "") -> Resource:
        prefix = f"{context}：" if context else ""

        def fail(message: str) -> ValueError:
            return ValueError(prefix + message)

        if not isinstance(data, dict):
            raise fail(f"资源必须是 JSON 对象，实际是 {type(data).__name__}")
        unknown = sorted(str(key) for key in data if key not in _KNOWN_FIELDS)
        if unknown:
            raise fail(f"未知字段：{', '.join(sanitize_inline(k) for k in unknown)}")

        def text_field(key: str, default: str = "") -> str:
            if key not in data:
                return default
            value = data[key]
            if not isinstance(value, str):
                raise fail(f"字段 {key} 必须是字符串，实际是 {type(value).__name__}")
            return value.strip()

        if "name" not in data:
            raise fail("缺少必填字段 name")
        name = text_field("name")
        if not name:
            raise fail("字段 name 不能为空")
        category = text_field("category", "other")
        if not category:
            raise fail("字段 category 不能为空")
        quota = text_field("quota")
        url = text_field("url")
        if url and not is_safe_url(url):
            raise fail(f"字段 url 只允许 http/https 链接：{url!r}")
        notes = text_field("notes")

        used = data.get("used_percent")
        if used is not None:
            if isinstance(used, bool) or not isinstance(used, (int, float)):
                raise fail(
                    f"字段 used_percent 必须是 0–100 的数字，实际是 {type(used).__name__}"
                )
            # 先做范围检查再转 float，避免超大整数（如 10**400）溢出
            if isinstance(used, int):
                if not 0 <= used <= 100:
                    shown = str(used)
                    if len(shown) > 20:  # 超大整数不把整串数字刷进错误信息
                        shown = f"{shown[:20]}…（共 {len(shown)} 位）"
                    raise fail(
                        f"字段 used_percent 必须在 0–100 之间，实际是 {shown}"
                    )
            elif not math.isfinite(used) or not 0 <= used <= 100:
                raise fail(f"字段 used_percent 必须在 0–100 之间，实际是 {used:g}")
            used = float(used)

        idle_after = data.get("idle_after_days")
        if idle_after is not None:
            if isinstance(idle_after, bool) or not isinstance(idle_after, int):
                raise fail(
                    f"字段 idle_after_days 必须是正整数，实际是 {type(idle_after).__name__}"
                )
            if not 1 <= idle_after <= _MAX_IDLE_AFTER_DAYS:
                raise fail(
                    f"字段 idle_after_days 必须在 1–{_MAX_IDLE_AFTER_DAYS} 之间，"
                    f"实际是 {idle_after}"
                )

        def parse_date(key: str) -> date | None:
            value = data.get(key)
            if value is None:
                return None
            if not isinstance(value, str) or not _DATE_RE.match(value.strip()):
                raise fail(f"字段 {key} 必须是 YYYY-MM-DD 格式的日期，实际是 {value!r}")
            try:
                return date.fromisoformat(value.strip())
            except ValueError:
                raise fail(f"字段 {key} 不是有效日期：{value!r}") from None

        reset_every = data.get("reset_every_days")
        if reset_every is not None:
            if isinstance(reset_every, bool) or not isinstance(reset_every, int):
                raise fail(
                    f"字段 reset_every_days 必须是正整数，实际是 {type(reset_every).__name__}"
                )
            if not 1 <= reset_every <= _MAX_IDLE_AFTER_DAYS:
                raise fail(
                    f"字段 reset_every_days 必须在 1–{_MAX_IDLE_AFTER_DAYS} 之间，"
                    f"实际是 {reset_every}"
                )
        reset_anchor = parse_date("reset_anchor_on")
        if (reset_every is None) != (reset_anchor is None):
            missing = "reset_anchor_on" if reset_anchor is None else "reset_every_days"
            raise fail(f"重置周期字段必须成对出现，缺少 {missing}")

        resource = cls(
            name=name,
            category=category,
            quota=quota,
            used_percent=used,
            expires_on=parse_date("expires_on"),
            idle_deadline=parse_date("idle_deadline"),
            idle_after_days=idle_after,
            last_used_on=parse_date("last_used_on"),
            reset_every_days=reset_every,
            reset_anchor_on=reset_anchor,
            url=url,
            notes=notes,
        )
        try:  # 提前暴露日期组合溢出（闲置删除日 / 下次重置日）
            _ = resource.effective_idle_deadline
            if resource.reset_anchor_on is not None:
                _ = resource.next_reset_on(resource.reset_anchor_on)
        except ValueError as exc:
            raise fail(str(exc)) from None
        return resource

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "category": self.category,
            "quota": self.quota,
            "used_percent": self.used_percent,
            "expires_on": self.expires_on.isoformat() if self.expires_on else None,
            "idle_deadline": self.idle_deadline.isoformat() if self.idle_deadline else None,
            "idle_after_days": self.idle_after_days,
            "last_used_on": self.last_used_on.isoformat() if self.last_used_on else None,
            "reset_every_days": self.reset_every_days,
            "reset_anchor_on": (
                self.reset_anchor_on.isoformat() if self.reset_anchor_on else None
            ),
            "url": self.url,
            "notes": self.notes,
        }


@dataclass(frozen=True)
class Assessment:
    resource: Resource
    score: int  # 截断到 0–100 的展示分
    level: str
    reasons: tuple[str, ...]
    next_deadline: date | None
    days_left: int | None
    raw_score: int | None = None  # 未截断的原始分，用于排序保留区分度
    next_deadline_kind: str | None = None  # "expires" | "idle" | None
    next_reset_on: date | None = None
    reset_days_left: int | None = None

    def __post_init__(self) -> None:
        if self.raw_score is None:
            object.__setattr__(self, "raw_score", self.score)


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"配置文件 JSON 存在重复键：{key!r}")
        result[key] = value
    return result


def load_resources(path: str | Path) -> list[Resource]:
    target = Path(path)
    if target.is_dir():
        raise ValueError(f"配置文件路径是目录，不是文件：{sanitize_inline(str(path))}")
    raw = target.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(f"配置文件不是 UTF-8 文本：{sanitize_inline(str(path))}") from None
    try:
        data = json.loads(text, object_pairs_hook=_reject_duplicate_keys)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"配置文件不是有效 JSON（第 {exc.lineno} 行第 {exc.colno} 列）：{exc.msg}"
        ) from None
    if isinstance(data, dict):
        unknown = sorted(set(data) - {"resources"})
        if unknown:
            raise ValueError(
                f"配置顶层未知字段：{', '.join(sanitize_inline(k) for k in unknown)}"
            )
        items = data.get("resources")
        if items is None:
            raise ValueError("配置对象缺少 resources 列表")
    else:
        items = data
    if not isinstance(items, list):
        raise ValueError("配置必须是资源列表，或包含 resources 列表的对象")
    resources: list[Resource] = []
    for index, item in enumerate(items):
        context = f"第 {index + 1} 个资源（resources[{index}]）"
        if not isinstance(item, dict):
            raise ValueError(
                f"{context}必须是 JSON 对象，实际是 {type(item).__name__}：{item!r}"
            )
        resources.append(Resource.from_dict(item, context=context))
    seen: dict[str, str] = {}
    for item in resources:
        key = item.name.casefold()
        if key in seen:
            raise ValueError(f"资源名称重复：{sanitize_inline(item.name)}")
        seen[key] = item.name
    return resources


def _errno_or_eio(exc: OSError) -> int:
    """包装 OSError 时保留原 errno，仅在缺失/非法时兜底 EIO。

    fdopen 对 FIFO 等抛的 OSError 可能没有 errno（None），直接沿用会
    打印出 [Errno None]，故兜底 EIO；errno=0 表示「无错误码」，
    是调用方给出的明确值，原样保留、不改写成 EIO。errno 不是 int
    （如误传字符串 "weird"）同样兜底 EIO，避免打印 [Errno weird]。
    """
    return exc.errno if type(exc.errno) is int else errno.EIO


def _error_detail(exc: OSError) -> str:
    """取 OSError 的可读细节，净化控制字符，空细节给占位文案。

    OSError() 无 errno 也无 strerror 时细节为空串，直接拼会得到
    「（ ）」空括号，故占位为「未知原因」。
    """
    raw = exc.strerror or ""
    if not raw and exc.errno is None:
        raw = str(exc)
    raw = raw.strip()
    return sanitize_inline(raw) if raw else "未知原因"


def atomic_write_text(path: str | Path, content: str, mode: int = 0o600) -> None:
    """同目录临时文件 + fsync + os.replace 原子写，失败不截断原文件。

    OSError 的信息只提目标路径，不暴露内部临时文件名。清理临时文件
    时若被中断（Ctrl+C/断电），原文件完好，但同目录可能残留
    ``.<文件名>.xxxx.tmp``，可手动删除。
    """
    target = Path(path)
    parent = target.parent if str(target.parent) else Path(".")
    try:
        fd, tmp_name = tempfile.mkstemp(
            dir=parent, prefix=f".{target.name}.", suffix=".tmp"
        )
    except OSError as exc:
        raise OSError(
            _errno_or_eio(exc),
            f"无法写入文件：{sanitize_inline(str(target))}（{_error_detail(exc)}）",
        ) from None
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_name, mode)
        os.replace(tmp_name, target)
    except OSError as exc:
        with contextlib.suppress(BaseException):
            os.unlink(tmp_name)
        raise OSError(
            _errno_or_eio(exc),
            f"无法写入文件：{sanitize_inline(str(target))}（{_error_detail(exc)}）",
        ) from None
    except BaseException:
        with contextlib.suppress(BaseException):
            os.unlink(tmp_name)
        raise
    try:  # 尽量把目录项也刷盘；个别文件系统不支持则忽略
        dir_fd = os.open(parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        pass


def save_resources(path: str | Path, resources: Iterable[Resource]) -> None:
    payload = {"resources": [item.to_dict() for item in resources]}
    atomic_write_text(
        path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n", mode=0o600
    )


@contextlib.contextmanager
def config_lock(path: str | Path) -> Iterator[None]:
    """配置文件读-改-写互斥锁，防止并发 add/touch 丢更新。

    Unix 上用 fcntl.flock 锁住同目录的 ``<配置文件名>.lock``；
    无 fcntl 的平台（如 Windows）降级为无锁，原子写仍保证文件不损坏，
    但并发写可能丢更新。锁文件会保留在磁盘上（删除会引入竞态）：
    只有加锁前的校验失败才保证不新建锁文件；加锁后才发现的失败
    （如锁内复检发现并发加入的同名资源）会按设计保留已创建的锁文件。

    注意：本锁**不可重入**。flock 按打开的文件描述绑定，同一进程
    （含同一线程）嵌套获取同一配置的锁会阻塞死锁；调用方不要嵌套。
    """
    target = Path(path)
    # 先校验配置路径再创建锁文件：路径类失败不新建 .lock
    if target.is_dir():
        raise ValueError(f"配置文件路径是目录，不是文件：{sanitize_inline(str(path))}")
    parent = target.parent if str(target.parent) else Path(".")
    if not parent.is_dir():
        raise OSError(
            errno.ENOENT,
            f"无法写入文件：{sanitize_inline(str(target))}"
            f"（目录不存在：{sanitize_inline(str(parent))}）",
        )
    if fcntl is None:
        yield
        return
    lock_path = target.with_name(target.name + ".lock")
    # O_EXCL 区分「本次新建」与「他人已有」：初始化失败时只清理自己
    # 新建的锁文件，绝不删除已有锁（删锁会让等待者锁在孤儿 inode 上）
    created = False
    fd: int | None = None
    handle = None
    try:
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
            created = True
        except FileExistsError:
            fd = os.open(lock_path, os.O_RDWR)
        os.fchmod(fd, 0o600)  # 已存在的旧锁文件也统一权限
        handle = os.fdopen(fd, "a+", encoding="utf-8")
        fd = None  # 所有权已移交 handle
    except BaseException as exc:
        # OSError 与 KeyboardInterrupt 等非 OSError 都要关 fd、清理
        # 本次新建的锁；清理本身再抛任何异常（含 Ctrl+C 落在清理
        # 阶段）都只吞掉，绝不掩盖原异常
        if fd is not None:
            with contextlib.suppress(BaseException):
                os.close(fd)
        if created:
            with contextlib.suppress(BaseException):
                os.unlink(lock_path)
        if not isinstance(exc, OSError):
            raise
        detail = _error_detail(exc)
        if lock_path.is_symlink():  # 悬空 symlink 等场景指出真实目标
            # 相对目标相对于锁文件所在目录（不是 CWD），故同时给出
            # realpath 解析出的绝对路径，避免排查时找错基准。
            # readlink 与 realpath 各自独立 suppress：realpath 失败
            # 只放弃绝对路径，原始目标提示仍保留；任一失败（含非
            # OSError）都不掩盖原异常。目标文本净化控制字符，
            # 防止换行注入伪造错误行。
            link_target: str | None = None
            with contextlib.suppress(BaseException):
                link_target = os.readlink(lock_path)
            if link_target is not None:
                detail += (
                    f"；锁路径是符号链接，指向 {sanitize_inline(link_target)}"
                )
                resolved: str | None = None
                with contextlib.suppress(BaseException):
                    resolved = os.path.realpath(lock_path)
                if resolved is not None:
                    detail += (
                        f"（解析为绝对路径 {sanitize_inline(resolved)}）"
                    )
        raise OSError(
            _errno_or_eio(exc),
            f"无法创建锁文件：{sanitize_inline(str(lock_path))}（{detail}）",
        ) from None
    with handle:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        except OSError as exc:
            raise OSError(
                _errno_or_eio(exc),
                f"无法获取文件锁：{sanitize_inline(str(lock_path))}（{_error_detail(exc)}）",
            ) from None
        try:
            yield
        finally:
            # 解锁失败不掩盖临界区内的异常；handle 关闭时也会释放锁
            with contextlib.suppress(BaseException):
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def assess(resource: Resource, today: date | None = None) -> Assessment:
    today = today or date.today()
    score = 0
    reasons: list[str] = []

    deadlines: list[tuple[date, str, str]] = []
    if resource.expires_on is not None:
        deadlines.append((resource.expires_on, "expires", "到期"))
    idle_deadline = resource.effective_idle_deadline
    if idle_deadline is not None:
        deadlines.append((idle_deadline, "idle", "闲置删除"))
    next_deadline: date | None = None
    next_kind: str | None = None
    days_left: int | None = None
    if deadlines:
        next_deadline, next_kind, label = min(deadlines, key=lambda item: item[0])
        days_left = (next_deadline - today).days
        stamp = next_deadline.isoformat()
        if days_left < 0:
            score += 100
            reasons.append(f"已{label} {-days_left} 天（{stamp}）")
        elif days_left == 0:
            score += 80
            reasons.append(f"今天{label}（{stamp}）")
        elif days_left <= 3:
            score += 80
            reasons.append(f"{days_left} 天后{label}（{stamp}）")
        elif days_left <= 14:
            score += 55
            reasons.append(f"{days_left} 天后{label}（{stamp}）")
        elif days_left <= 45:
            score += 30
            reasons.append(f"{days_left} 天后{label}（{stamp}）")
        elif days_left <= 90:
            score += 12
            reasons.append(f"{days_left} 天后{label}（{stamp}）")

    if resource.used_percent is not None:
        if resource.used_percent >= 95:
            score += 45
            reasons.append(f"额度已用 {resource.used_percent:g}%")
        elif resource.used_percent >= 80:
            score += 28
            reasons.append(f"额度已用 {resource.used_percent:g}%")
        elif resource.used_percent >= 60:
            score += 12
            reasons.append(f"额度已用 {resource.used_percent:g}%")

    if resource.last_used_on is not None:
        idle_days = (today - resource.last_used_on).days
        if idle_days < 0:
            score += 18
            reasons.append(
                f"上次使用日期在未来（{resource.last_used_on.isoformat()}），请核对"
            )
        elif idle_days >= 60:
            score += 25
            reasons.append(f"已 {idle_days} 天未使用")
        elif idle_days >= 30:
            score += 12
            reasons.append(f"已 {idle_days} 天未使用")
    elif resource.idle_after_days is not None:
        score += 12
        reasons.append(
            f"已设置 {resource.idle_after_days} 天未使用即闲置删除，"
            "但未记录上次使用日期"
        )

    next_reset = resource.next_reset_on(today)
    reset_days_left = (next_reset - today).days if next_reset else None
    if next_reset is not None and reset_days_left is not None:
        used = resource.used_percent
        if used is None:
            if reset_days_left <= 14:
                reasons.append(
                    f"每 {resource.reset_every_days} 天重置，"
                    f"下次 {next_reset.isoformat()}；未记录用量"
                )
        else:
            waste = 0
            if reset_days_left <= 3 and used < 50:
                waste = 45
            elif reset_days_left <= 7 and used < 50:
                waste = 30
            elif reset_days_left <= 14 and used < 30:
                waste = 18
            if waste:
                score += waste
                reasons.append(
                    f"{reset_days_left} 天后重置，"
                    f"还剩 {100 - used:g}% 没用（清零）"
                )

    if not reasons:
        reasons.append("暂无明显风险")

    raw_score = score
    score = min(score, 100)
    if score >= 75:
        level = "critical"
    elif score >= 45:
        level = "warning"
    elif score >= 18:
        level = "watch"
    else:
        level = "ok"
    return Assessment(
        resource=resource,
        score=score,
        level=level,
        reasons=tuple(reasons),
        next_deadline=next_deadline,
        days_left=days_left,
        raw_score=raw_score,
        next_deadline_kind=next_kind,
        next_reset_on=next_reset,
        reset_days_left=reset_days_left,
    )


def assess_all(
    resources: Iterable[Resource], today: date | None = None
) -> list[Assessment]:
    return sorted(
        (assess(item, today) for item in resources),
        key=lambda item: (
            -(item.raw_score if item.raw_score is not None else item.score),
            item.days_left if item.days_left is not None else 99999,
            item.resource.name.casefold(),
        ),
    )


LEVEL_ORDER: tuple[str, ...] = ("ok", "watch", "warning", "critical")


def filter_by_level(items: list[Assessment], min_level: str) -> list[Assessment]:
    """保留等级不低于 min_level 的评估结果，顺序不变。"""
    if min_level not in LEVEL_ORDER:
        raise ValueError(f"未知风险等级：{sanitize_inline(min_level)}")
    threshold = LEVEL_ORDER.index(min_level)
    return [
        item
        for item in items
        if item.level in LEVEL_ORDER and LEVEL_ORDER.index(item.level) >= threshold
    ]


def level_summary(items: list[Assessment]) -> dict[str, int]:
    """全量等级统计（过滤前口径），键序固定。"""
    summary = {"total": len(items), "critical": 0, "warning": 0, "watch": 0, "ok": 0}
    for item in items:
        if item.level in summary and item.level != "total":
            summary[item.level] += 1
    return summary
