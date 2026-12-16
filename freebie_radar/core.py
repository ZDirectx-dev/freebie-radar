from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable


@dataclass(frozen=True)
class Resource:
    name: str
    category: str = "other"
    quota: str = ""
    used_percent: float | None = None
    expires_on: date | None = None
    idle_deadline: date | None = None
    last_used_on: date | None = None
    url: str = ""
    notes: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Resource":
        def parse_date(key: str) -> date | None:
            value = data.get(key)
            if not value:
                return None
            return datetime.strptime(str(value), "%Y-%m-%d").date()

        used = data.get("used_percent")
        return cls(
            name=str(data["name"]).strip(),
            category=str(data.get("category", "other")).strip() or "other",
            quota=str(data.get("quota", "")).strip(),
            used_percent=None if used is None else float(used),
            expires_on=parse_date("expires_on"),
            idle_deadline=parse_date("idle_deadline"),
            last_used_on=parse_date("last_used_on"),
            url=str(data.get("url", "")).strip(),
            notes=str(data.get("notes", "")).strip(),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "category": self.category,
            "quota": self.quota,
            "used_percent": self.used_percent,
            "expires_on": self.expires_on.isoformat() if self.expires_on else None,
            "idle_deadline": self.idle_deadline.isoformat() if self.idle_deadline else None,
            "last_used_on": self.last_used_on.isoformat() if self.last_used_on else None,
            "url": self.url,
            "notes": self.notes,
        }


@dataclass(frozen=True)
class Assessment:
    resource: Resource
    score: int
    level: str
    reasons: tuple[str, ...]
    next_deadline: date | None
    days_left: int | None


def load_resources(path: str | Path) -> list[Resource]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    items = data.get("resources", data) if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise ValueError("config must be a list or an object with a 'resources' list")
    resources = [Resource.from_dict(item) for item in items]
    names = [item.name.casefold() for item in resources]
    if len(names) != len(set(names)):
        raise ValueError("resource names must be unique")
    return resources


def save_resources(path: str | Path, resources: Iterable[Resource]) -> None:
    payload = {"resources": [item.to_dict() for item in resources]}
    Path(path).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def assess(resource: Resource, today: date | None = None) -> Assessment:
    today = today or date.today()
    score = 0
    reasons: list[str] = []
    deadlines = [d for d in (resource.expires_on, resource.idle_deadline) if d]
    next_deadline = min(deadlines) if deadlines else None
    days_left = (next_deadline - today).days if next_deadline else None

    if days_left is not None:
        if days_left < 0:
            score += 100
            reasons.append(f"已过期 {-days_left} 天")
        elif days_left <= 3:
            score += 80
            reasons.append(f"{days_left} 天内到期/闲置删除")
        elif days_left <= 14:
            score += 55
            reasons.append(f"{days_left} 天内到期/闲置删除")
        elif days_left <= 45:
            score += 30
            reasons.append(f"{days_left} 天内到期/闲置删除")
        elif days_left <= 90:
            score += 12
            reasons.append(f"{days_left} 天后到期/闲置删除")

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

    if resource.last_used_on:
        idle_days = (today - resource.last_used_on).days
        if idle_days >= 60:
            score += 25
            reasons.append(f"已 {idle_days} 天未使用")
        elif idle_days >= 30:
            score += 12
            reasons.append(f"已 {idle_days} 天未使用")

    if not reasons:
        reasons.append("暂无明显风险")

    score = min(score, 100)
    if score >= 75:
        level = "critical"
    elif score >= 45:
        level = "warning"
    elif score >= 18:
        level = "watch"
    else:
        level = "ok"
    return Assessment(resource, score, level, tuple(reasons), next_deadline, days_left)


def assess_all(resources: Iterable[Resource], today: date | None = None) -> list[Assessment]:
    return sorted(
        (assess(item, today) for item in resources),
        key=lambda item: (-item.score, item.days_left if item.days_left is not None else 99999, item.resource.name),
    )
