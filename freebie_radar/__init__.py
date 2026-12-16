"""Freebie Radar: track free quotas before they quietly expire."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("freebie-radar")
except PackageNotFoundError:  # 未安装、直接从源码运行时与 pyproject 保持一致
    __version__ = "0.2.3"
