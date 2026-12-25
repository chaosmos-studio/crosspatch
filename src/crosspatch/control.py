"""What the control room shows, worked out from the files: message rows with states, member health and who leads whom.

Everything here only reads. The command line's `state` and the web page share these rows.
"""

from __future__ import annotations

import contextlib
import hashlib
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from crosspatch import events, messages, transcripts
from crosspatch.agreement import Agreement
from crosspatch.project import Project
from crosspatch.registry import Member, Thread, list_threads, load_members

# A member is busy while its chat file changed this recently, and stuck when a message sits unseen this long.
BUSY_SECONDS = 120
UNSEEN_STUCK_SECONDS = 15 * 60
URGENT_STUCK_SECONDS = 2 * 60
# The stations of a message's journey, in order, and the states that reach each one.
STATIONS = ("posted", "sent", "shown", "read", "working", "done")
STATION_OF = {"posted": 0, "failed": 1, "queued": 1, "delivered": 1, "announced": 2, "read": 3, "working": 4, "done": 5}


def thread_rows(project: Project, agreement: Agreement, thread: Thread) -> list[dict[str, Any]]:
    """Every message of a thread with its state and steps for each member it reaches."""
    listed = messages.list_messages(project, thread.name)
    entries = events.load(project, thread.name)
    gone = messages.withdrawn(listed, agreement)
    rows = []
    for message in listed:
        recipients = {}
        for name in messages.reached(thread, message):
            found = messages.steps_for(project, thread, message, name, listed, entries, gone)
            now = events.current(found)
            recipients[name] = {"state": now.state, "at": now.at, "detail": now.detail, "steps": [s.to_json() for s in found]}
        rows.append({
            "thread": thread.name, "id": message.id, "kind": message.kind, "from": message.sender, "to": message.to,
            "created": message.created, "priority": message.priority, "reply_to": message.reply_to,
            "supersedes": message.supersedes, "cancels": message.cancels,
            "expects_reply": messages.expects_reply(message, agreement), "recipients": recipients,
        })
    return rows


def in_flight(row: dict[str, Any], name: str | None = None) -> bool:
    """Someone still has to act on the message: not settled when it expects a reply, not yet shown to its reader otherwise."""
    finished = events.RANK[events.SETTLED] if row["expects_reply"] else events.RANK["announced"]
    reached = row["recipients"]
    return any(events.RANK[r["state"]] < finished for n, r in reached.items() if name is None or n == name)


def seconds_since(at: str) -> float | None:
    try:
        return max(0.0, (datetime.now().astimezone() - datetime.fromisoformat(at)).total_seconds())
    except (ValueError, TypeError):
        return None


def stations(row: dict[str, Any], name: str) -> list[dict[str, str]]:
    """The journey of one message to one member as fixed stations: which were reached, when, and where it stands now.

    A message that expects no reply ends at read. One that was taken back ends in a station that says so.
    """
    reached = row["recipients"][name]
    last = 5 if row["expects_reply"] else 3
    names = list(STATIONS[: last + 1])
    stops = [{"name": n, "label": n, "at": "", "detail": "", "mark": "off"} for n in names]
    furthest = 0
    ended: dict[str, str] | None = None
    for step in reached["steps"]:
        if step["state"] in ("superseded", "cancelled"):
            ended = {"name": step["state"], "label": f"{step['state']} {step['detail']}".strip(), "at": step["at"], "detail": "", "mark": "end"}
            continue
        index = min(STATION_OF.get(step["state"], 0), last)
        stop = stops[index]
        stop.update(at=step["at"], detail=step["detail"])
        if index == 1:
            stop["label"] = step["state"]
        furthest = max(furthest, index)
        stop["mark"] = "bad" if step["state"] == "failed" else "on"
    for index, stop in enumerate(stops):
        if index < furthest and stop["mark"] == "off":
            stop["mark"] = "passed"
    if ended and reached["state"] in ("superseded", "cancelled"):
        stops = stops[: furthest + 1] + [ended]
    elif stops[furthest]["mark"] != "bad":
        stops[furthest]["mark"] = "now" if furthest < last else "on"
    return stops


@dataclass(frozen=True)
class Health:
    label: str  # busy, idle, stuck, waiting on you, or no chat found
    lamp: str  # go, wait, stop or none
    reason: str
    active: float  # when its chat last changed, 0 when unknown


def member_health(member: Member | None, name: str, human: str, rows: list[dict[str, Any]]) -> Health:
    """How one member is doing, from what waits for it and how recently its own chat moved."""
    waiting = [row for row in rows if name in row["recipients"] and in_flight(row, name)]
    if name == human:
        if not waiting:
            return Health("nothing waits", "go", "", 0.0)
        oldest = waiting[0]
        age = events.age(oldest["created"])
        return Health("waiting on you", "wait", f"{len(waiting)} to answer, the oldest is {oldest['thread']} {oldest['id']} from {age} ago", 0.0)
    active = transcripts.updated(member) if member else 0.0
    quiet = time.time() - active if active else None
    # A message the member never saw, in a thread where it has since seen a newer one, was passed over. It is not what holds the member up.
    newest_seen: dict[str, str] = {}
    for row in rows:
        reached = row["recipients"].get(name)
        if reached and events.RANK[reached["state"]] >= events.RANK["announced"]:
            newest_seen[row["thread"]] = max(newest_seen.get(row["thread"], ""), row["id"])
    for row in waiting:
        state = row["recipients"][name]["state"]
        if events.RANK[state] >= events.RANK["announced"] or row["id"] < newest_seen.get(row["thread"], ""):
            continue
        age = seconds_since(row["created"])
        limit = URGENT_STUCK_SECONDS if row["priority"] == messages.URGENT else UNSEEN_STUCK_SECONDS
        if age is not None and age > limit:
            what = "urgent " if row["priority"] == messages.URGENT else ""
            return Health("stuck", "stop", f"{what}{row['thread']} {row['id']} has waited {events.age(row['created'])} unseen ({state})", active)
    if quiet is not None and quiet < BUSY_SECONDS:
        return Health("busy", "go", "its chat is moving", active)
    if member is not None and member.session and member.platform in ("claude-code", "codex") and not active:
        return Health("no chat found", "none", "crosspatch cannot find this member's chat file", active)
    if waiting:
        return Health("idle", "wait", f"{len(waiting)} open, the oldest is {waiting[0]['thread']} {waiting[0]['id']}", active)
    return Health("idle", "go", "", active)


def links(threads: list[Thread], human: str) -> list[tuple[str, str, str]]:
    """Who leads whom: (lead, member, thread) for every open thread, the human left out."""
    found = []
    for thread in threads:
        if thread.status != "open":
            continue
        leads = thread.roles.get("lead", [])
        for lead in leads:
            for other in thread.members:
                if other != lead and other != human and other not in leads:
                    found.append((lead, other, thread.name))
    return found


def stamp(projects: list[Project], with_chats: bool = False) -> str:
    """A short value that changes whenever anything the page shows changes on disk, and with the members' chats if asked."""
    digest = hashlib.sha256()

    def touch(path: Any) -> None:
        with contextlib.suppress(OSError):
            info = path.stat()
            digest.update(f"{path}:{info.st_mtime_ns}:{info.st_size};".encode())

    for project in projects:
        touch(project.members_path)
        touch(project.agreement_path)
        with contextlib.suppress(Exception):
            for thread in list_threads(project):
                touch(project.thread_dir(thread.name))
                touch(project.thread_dir(thread.name) / "thread.json")
                touch(events.log_path(project, thread.name))
            for member in load_members(project).values() if with_chats else ():
                path = transcripts.find(member)
                if path is not None:
                    touch(path)
    return digest.hexdigest()[:20]
