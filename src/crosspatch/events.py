"""Message events: an append-only log per thread of what happened to each message, and the state it adds up to.

The log is a record beside the messages, never a condition for them. A failed write here is dropped,
so a full disk or a locked file cannot stop a message from being posted or read.
"""

from __future__ import annotations

import contextlib
import json
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from crosspatch import fsutil
from crosspatch.project import Project
from crosspatch.registry import now_iso

# A message climbs these states for each member it reaches. A later state never falls back to an earlier one.
STATES = ("posted", "failed", "queued", "delivered", "announced", "read", "working", "superseded", "cancelled", "done")
# From here up nobody has to act on the message any more.
SETTLED = "superseded"
RANK = {state: index for index, state in enumerate(STATES)}
WAKE_STATES = ("delivered", "queued", "failed")
# A reply of one of these kinds says the work goes on. A reply of any other kind closes the message.
OPEN_REPLY_KINDS = frozenset({"PLAN", "QUESTION", "BLOCKED"})
LEGACY = "marked seen by a version before 0.4.0, time not recorded"


@dataclass(frozen=True)
class Step:
    state: str
    at: str
    detail: str = ""

    def to_json(self) -> dict[str, str]:
        return {"state": self.state, "at": self.at, "detail": self.detail}


def log_path(project: Project, thread: str) -> Path:
    return project.state_dir / "events" / f"{thread}.jsonl"


def record(project: Project, thread: str, message_id: str, event: str, member: str = "", **detail: str) -> None:
    """Append one event. Each line is written whole, under a lock, so readers never see half of one."""
    entry: dict[str, Any] = {"at": now_iso(), "id": message_id, "event": event, "member": member}
    entry.update({key: value for key, value in detail.items() if value})
    line = (json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
    path = log_path(project, thread)
    with contextlib.suppress(OSError, TimeoutError):
        path.parent.mkdir(parents=True, exist_ok=True)
        with fsutil.locked(path.with_suffix(".lock")):
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
            try:
                os.write(fd, line)
            finally:
                os.close(fd)


def load(project: Project, thread: str) -> list[dict[str, Any]]:
    """Every event of a thread, oldest first. Lines that do not parse are skipped."""
    try:
        text = log_path(project, thread).read_text(encoding="utf-8")
    except OSError:
        return []
    found = []
    for line in text.splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and isinstance(entry.get("id"), str) and isinstance(entry.get("event"), str):
            found.append(entry)
    return found


def done_ids(entries: list[dict[str, Any]]) -> set[str]:
    return {entry["id"] for entry in entries if entry["event"] == "done"}


def steps(
    message_id: str,
    created: str,
    recipient: str,
    entries: list[dict[str, Any]],
    replies: list[tuple[str, str, str]],
    seen_before: bool = False,
) -> list[Step]:
    """What happened to one message for one member it reached, oldest first.

    `replies` holds (id, kind, created) of the recipient's own answers to the message.
    `seen_before` says the read cursor lists the message. With no recorded step beside it, a version
    before 0.4.0 set it, such as a watcher that was still running when the tool was updated.
    """
    found = [Step("posted", created)]
    recorded = False
    for entry in entries:
        if entry["id"] != message_id:
            continue
        event, member, at = entry["event"], str(entry.get("member", "")), str(entry.get("at", ""))
        if event == "wake" and member == recipient and entry.get("state") in WAKE_STATES:
            adapter, detail = str(entry.get("adapter", "")), str(entry.get("detail", ""))
            found.append(Step(str(entry["state"]), at, f"{adapter}: {detail}" if adapter and detail else adapter or detail))
        elif event in ("announced", "read") and member == recipient:
            recorded = True
            found.append(Step(event, at, str(entry.get("detail", ""))))
        elif event == "done":
            found.append(Step("done", at, f"marked done by {member}" if member else "marked done"))
    if seen_before and not recorded:
        # An old seen mark came from `read` or from a watcher's printout, so it proves no more than announced.
        found.append(Step("announced", "", LEGACY))
    for reply_id, kind, at in replies:
        state = "working" if kind.upper() in OPEN_REPLY_KINDS else "done"
        found.append(Step(state, at, f"answered with {reply_id} {kind}"))
    return found


def current(found: list[Step]) -> Step:
    """The furthest state reached, and the latest step that reached it."""
    best = found[0]
    for step in found[1:]:
        if RANK[step.state] >= RANK[best.state]:
            best = step
    return best


def clock(at: str) -> str:
    """A step's time for a person: the hour today, the date and hour on any other day."""
    try:
        when = datetime.fromisoformat(at)
    except ValueError:
        return ""
    now = datetime.now().astimezone()
    return when.strftime("%H:%M") if when.astimezone().date() == now.date() else when.strftime("%d %b %H:%M")


def age(at: str) -> str:
    try:
        seconds = (datetime.now().astimezone() - datetime.fromisoformat(at)).total_seconds()
    except (ValueError, TypeError):
        return ""
    seconds = max(0.0, seconds)
    if seconds < 90:
        return f"{int(seconds)} s"
    if seconds < 5400:
        return f"{int(seconds // 60)} min"
    if seconds < 172800:
        return f"{int(seconds // 3600)} h"
    return f"{int(seconds // 86400)} d"
