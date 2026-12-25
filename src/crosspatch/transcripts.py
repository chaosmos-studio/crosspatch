"""Read the end of a member's own chat, as Claude Code and Codex keep it on disk, for the control room.

Both formats are internal to their tools and change between versions. So this reads only the tail of
the file, takes the few record shapes it knows, skips everything else, and says so plainly when it
recognises nothing instead of failing. Nothing here writes to those files.
"""

from __future__ import annotations

import contextlib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from crosspatch.discovery import claude_home, codex_home
from crosspatch.registry import Member

TAIL_BYTES = 768 * 1024
TEXT_LIMIT = 1500
TOOL_LIMIT = 160
FIND_AGAIN_AFTER = 60.0
KNOWN_AS_OF = "December 2026"


@dataclass(frozen=True)
class Entry:
    who: str  # user, agent, tool or notice
    text: str
    at: str = ""


@dataclass
class Transcript:
    path: Path | None = None
    entries: list[Entry] = field(default_factory=list)
    problem: str = ""
    updated: float = 0.0


_found: dict[str, tuple[float, Path | None]] = {}


def _newest(paths: list[Path]) -> Path | None:
    best: tuple[float, Path] | None = None
    for path in paths:
        with contextlib.suppress(OSError):
            mtime = path.stat().st_mtime
            if best is None or mtime > best[0]:
                best = (mtime, path)
    return best[1] if best else None


def find(member: Member) -> Path | None:
    """The file that holds this member's chat, or None. The search is remembered for a minute."""
    prefix, _, session = member.session.partition(":")
    if not session or prefix not in ("claude", "codex") or any(c in session for c in "/*?[]\\"):
        return None
    key = f"{prefix}:{session}:{claude_home()}:{codex_home()}"
    cached = _found.get(key)
    if cached and time.monotonic() - cached[0] < FIND_AGAIN_AFTER and (cached[1] is None or cached[1].is_file()):
        return cached[1]
    if prefix == "claude":
        path = _newest(list((claude_home() / "projects").glob(f"*/{session}.jsonl")))
    else:
        path = _newest(list((codex_home() / "sessions").rglob(f"rollout-*{session}*.jsonl")))
    _found[key] = (time.monotonic(), path)
    return path


def updated(member: Member) -> float:
    """When the member's chat file last changed, or 0 when there is none."""
    path = find(member)
    if path is None:
        return 0.0
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _records(path: Path) -> list[dict[str, Any]]:
    size = path.stat().st_size
    with path.open("rb") as handle:
        handle.seek(max(0, size - TAIL_BYTES))
        data = handle.read(TAIL_BYTES)
    lines = data.split(b"\n")
    if size > TAIL_BYTES:
        lines = lines[1:]
    found = []
    for raw in lines:
        if not raw.startswith(b"{"):
            continue
        with contextlib.suppress(ValueError):
            value = json.loads(raw)
            if isinstance(value, dict):
                found.append(value)
    return found


def _clip(text: str, limit: int) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[:limit].rstrip() + " …"


def _said(who: str, text: str, at: str) -> Entry | None:
    if not text.strip():
        return None
    if who == "user" and text.lstrip().startswith("[crosspatch]"):
        who = "notice"
    return Entry(who, _clip(text, TEXT_LIMIT), at)


def _tool(name: Any, detail: Any, at: str) -> Entry:
    if isinstance(detail, dict):
        detail = next((detail[k] for k in ("description", "command", "file_path", "path", "pattern", "prompt", "query") if isinstance(detail.get(k), str)), "")
    return Entry("tool", _clip(f"{name}: {detail}" if detail else str(name), TOOL_LIMIT), at)


def _claude(records: list[dict[str, Any]]) -> list[Entry]:
    found: list[Entry | None] = []
    for record in records:
        if record.get("type") not in ("user", "assistant") or record.get("isSidechain") or record.get("isMeta"):
            continue
        message = record.get("message")
        if not isinstance(message, dict):
            continue
        who = "agent" if record["type"] == "assistant" else "user"
        at = str(record.get("timestamp") or "")
        content = message.get("content")
        if isinstance(content, str):
            found.append(_said(who, content, at))
            continue
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text" and isinstance(block.get("text"), str):
                found.append(_said(who, block["text"], at))
            elif block.get("type") == "tool_use":
                found.append(_tool(block.get("name", "tool"), block.get("input"), at))
    return [entry for entry in found if entry]


def _codex(records: list[dict[str, Any]]) -> list[Entry]:
    found: list[Entry | None] = []
    for record in records:
        payload = record.get("payload")
        if record.get("type") != "response_item" or not isinstance(payload, dict):
            continue
        at = str(record.get("timestamp") or "")
        kind = payload.get("type")
        if kind == "message" and payload.get("role") in ("user", "assistant"):
            who = "agent" if payload["role"] == "assistant" else "user"
            for block in payload.get("content") if isinstance(payload.get("content"), list) else []:
                if isinstance(block, dict) and block.get("type") in ("input_text", "output_text") and isinstance(block.get("text"), str):
                    found.append(_said(who, block["text"], at))
        elif kind == "function_call":
            found.append(_tool(payload.get("name", "tool"), payload.get("arguments"), at))
        elif kind == "custom_tool_call":
            found.append(_tool(payload.get("name", "tool"), payload.get("input"), at))
    return [entry for entry in found if entry]


def read(member: Member, limit: int = 60) -> Transcript:
    """The last `limit` things said or done in the member's chat. Never raises."""
    if member.platform not in ("claude-code", "codex"):
        return Transcript(problem="crosspatch reads the chats of Claude Code and Codex members only.")
    if not member.session:
        return Transcript(problem="This member has no session, so there is no chat to show.")
    path = find(member)
    if path is None:
        return Transcript(problem=f"No chat file found for {member.session} on this machine.")
    try:
        records = _records(path)
        mtime = path.stat().st_mtime
    except OSError as exc:
        return Transcript(path, problem=f"The chat file could not be read: {exc.strerror or exc}.")
    try:
        entries = _claude(records) if member.platform == "claude-code" else _codex(records)
    except Exception:  # noqa: BLE001 - an unknown shape must never take the page down
        entries = []
    problem = ""
    if not entries and records:
        tool = "Claude Code" if member.platform == "claude-code" else "Codex"
        problem = (
            f"Format not understood. The file has records, but none in a shape this crosspatch knows "
            f"({tool} transcripts as of {KNOWN_AS_OF}). The chat itself is not affected."
        )
    elif not entries:
        problem = "The end of the chat file holds nothing to show yet."
    return Transcript(path, entries[-limit:], problem, mtime)
