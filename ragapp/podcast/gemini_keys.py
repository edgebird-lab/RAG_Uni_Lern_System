"""Two Gemini keys for the podcast voice: the free one (daily limit) and a paid one (billed per use, no daily limit).

The keys live only in files under data/ (never in the repository): ``data/gemini.key`` (free) and
``data/gemini-paid.key`` (paid). Which one is used is stored in ``data/podcasts/gemini_key.json``.
The environment variable GEMINI_API_KEY still overrides both (for tests and one-off runs).
"""
from __future__ import annotations

import json
import os
from pathlib import Path

FILES = {"free": "gemini.key", "paid": "gemini-paid.key"}
LABELS = {"free": "Kostenlos (Tageslimit)", "paid": "Bezahlt (ohne Tageslimit)"}
DEFAULT = "free"


class KeyChoiceError(ValueError):
    """Unknown key slot or the file for it is missing."""


def _data() -> Path:
    from ..config import DATA_DIR          # own package (relative: works without an installed ragapp)
    return Path(DATA_DIR)


def key_file(slot: str) -> Path:
    return _data() / FILES[slot]


def _choice_file() -> Path:
    return _data() / "podcasts" / "gemini_key.json"


def read(slot: str) -> str:
    try:
        return key_file(slot).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return ""


def chosen() -> str:
    """The slot in use; falls back to the free key when the paid one has no file."""
    try:
        slot = json.loads(_choice_file().read_text(encoding="utf-8")).get("use", DEFAULT)
    except (OSError, ValueError, AttributeError):
        slot = DEFAULT
    if slot not in FILES or not read(slot):
        return DEFAULT
    return slot


def choose(slot: str) -> None:
    if slot not in FILES:
        raise KeyChoiceError(f"Unbekannter Schlüssel „{slot}“. Möglich: {', '.join(FILES)}.")
    if not read(slot):
        raise KeyChoiceError(f"Für „{LABELS[slot]}“ ist kein Schlüssel gespeichert ({key_file(slot)}).")
    path = _choice_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps({"use": slot}), encoding="utf-8")
    temporary.replace(path)


def current_key() -> str:
    """The key for the next request ("" if none)."""
    return os.environ.get("GEMINI_API_KEY", "").strip() or read(chosen())


def is_paid() -> bool:
    """Paid key in use: no daily limit is counted."""
    return not os.environ.get("GEMINI_API_KEY", "").strip() and chosen() == "paid"


def listing() -> dict:
    """For the UI: which slot is used and which slots have a key (never the key itself)."""
    return {"use": chosen(), "slots": [{"key": s, "label": LABELS[s], "ready": bool(read(s))} for s in FILES]}
