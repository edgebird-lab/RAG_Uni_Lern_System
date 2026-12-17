"""Counts Gemini requests per day, so the page can show what is left.

Google counts requests per project and model and starts again at midnight in California.
Only requests of this app are known here. If Google reports the limit, its number wins.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("America/Los_Angeles")


@dataclass(frozen=True)
class Status:
    used: int
    limit: int                # 0 = unlimited
    reset: datetime           # local time
    confirmed: bool = False   # Google itself reported the limit today

    @property
    def left(self) -> Optional[int]:
        return None if not self.limit else max(0, self.limit - self.used)


def _file() -> Path:
    from ragapp.config import DATA_DIR
    return DATA_DIR / "podcasts" / "gemini_usage.json"


def _now() -> datetime:
    return datetime.now(ZONE)


def _load(model: str) -> dict:
    """Today's entry of this model; a damaged or old file counts as empty."""
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
        entry = data.get(model) if isinstance(data, dict) else None
        if not isinstance(entry, dict):
            return {}
        known = {"limit": int(entry.get("limit") or 0)}
        if entry.get("day") == _now().date().isoformat():
            known.update(used=max(0, int(entry.get("used") or 0)), confirmed=bool(entry.get("confirmed")))
        return known
    except (OSError, ValueError, TypeError):
        return {}


def _save(model: str, entry: dict) -> None:
    """Counting must never stop a recording, so write errors are ignored."""
    path = _file()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data[model] = {"day": _now().date().isoformat(), **entry}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data), encoding="utf-8")
        temporary.replace(path)
    except OSError:
        return


def status(model: str) -> Status:
    from ragapp.config import settings
    from ragapp.podcast import gemini_keys
    entry = _load(model)
    configured = 0 if gemini_keys.is_paid() else max(0, int(settings.PODCAST_GEMINI_DAILY_LIMIT))   # paid: no limit
    limit = (entry.get("limit") or configured) if configured else 0
    midnight = datetime.combine(_now().date() + timedelta(days=1), time(), ZONE)
    return Status(entry.get("used", 0), limit, midnight.astimezone(), entry.get("confirmed", False))


def count(model: str) -> None:
    from ragapp.podcast import gemini_keys
    if gemini_keys.is_paid():                 # the daily count belongs to the free key only
        return
    entry = _load(model)
    _save(model, {**entry, "used": entry.get("used", 0) + 1})


def daily_limit(text: str) -> Optional[int]:
    """Google's own number if this error is about the daily limit."""
    if not re.search(r"per ?day", text, re.IGNORECASE):
        return None
    match = re.search(r'"quotaValue":\s*"(\d+)"', text) or re.search(r"limit: (\d+)", text)
    return int(match.group(1)) if match else 0


def reached(model: str, limit: int) -> None:
    """Google says: nothing left today (only recorded for the free key)."""
    from ragapp.podcast import gemini_keys
    if gemini_keys.is_paid():
        return
    known = limit or status(model).limit
    _save(model, {"limit": limit, "used": max(known, _load(model).get("used", 0)), "confirmed": True})


def describe_reset(moment: datetime) -> str:
    today = datetime.now().astimezone().date()
    days = {today: "heute", today + timedelta(days=1): "morgen"}
    return f"{days.get(moment.date(), moment.strftime('%d.%m.'))} um {moment.strftime('%H:%M')} Uhr"
