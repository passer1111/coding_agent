"""Session management — JSON file persistence for conversation history."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SESSION_DIR = Path.home() / ".mini-claude" / "sessions"
PREVIEW_LEN = 100

# The first user message carries CLAUDE.md + date in a <system-reminder>, which
# is noise when previewing a session in a list.
_REMINDER_RE = re.compile(r"<system-reminder>.*?</system-reminder>\s*", re.DOTALL)


def _ensure_dir() -> None:
    SESSION_DIR.mkdir(parents=True, exist_ok=True)


def save_session(session_id: str, data: dict[str, Any]) -> None:
    _ensure_dir()
    (SESSION_DIR / f"{session_id}.json").write_text(json.dumps(data, indent=2, default=str))


def load_session(session_id: str) -> dict[str, Any] | None:
    path = SESSION_DIR / f"{session_id}.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except Exception:
        return None


def _text_from_content(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(block.get("text", ""))
        return "\n".join(parts)
    return ""


def extract_preview(data: dict[str, Any], max_len: int = PREVIEW_LEN) -> str:
    """Return a one-line preview of the first user message in a session."""
    for key in ("anthropicMessages", "openaiMessages"):
        for msg in data.get(key) or []:
            if not isinstance(msg, dict) or msg.get("role") != "user":
                continue
            text = _REMINDER_RE.sub("", _text_from_content(msg.get("content"))).strip()
            if text:
                text = " ".join(text.split())
                return text[:max_len] + ("…" if len(text) > max_len else "")
    return ""


def format_session_time(timestamp: str | None) -> str:
    """Render a session's UTC startTime in the local timezone."""
    if not timestamp:
        return "time unknown"
    try:
        dt = datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        return dt.astimezone().strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return timestamp


def list_sessions() -> list[dict[str, Any]]:
    """Return session metadata, newest first, with a preview fallback for files
    written before previews were stored in metadata."""
    _ensure_dir()
    results = []
    for f in SESSION_DIR.glob("*.json"):
        try:
            data = json.loads(f.read_text())
        except Exception:
            continue
        metadata = data.get("metadata")
        if not isinstance(metadata, dict):
            continue
        metadata = dict(metadata)
        if not metadata.get("preview"):
            metadata["preview"] = extract_preview(data)
        results.append(metadata)
    results.sort(key=lambda s: s.get("startTime", ""), reverse=True)
    return results


def get_latest_session_id() -> str | None:
    sessions = list_sessions()
    if not sessions:
        return None
    return sessions[0].get("id")
