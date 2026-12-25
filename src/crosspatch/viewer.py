"""The control room: a read-only web page of members, threads, messages with their states, and each member's own chat.

It binds to 127.0.0.1 only, answers only requests whose Host is that address, and serves nothing outside a
random path printed at start, so other local users and web pages cannot browse it. It changes nothing on disk.
"""

from __future__ import annotations

import html
import mimetypes
import re
import secrets
from collections.abc import Callable
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, quote, unquote

from crosspatch import control, events, messages, transcripts
from crosspatch.agreement import Agreement, load_agreement
from crosspatch.errors import CrossError
from crosspatch.project import Project
from crosspatch.registry import Member, Thread, list_threads, load_members, load_thread

HOST = "127.0.0.1"
IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp", "image/svg+xml", "image/avif"}
PAGE_MESSAGES = 40
OVERVIEW_IN_FLIGHT = 12
MEMBER_MESSAGES = 14
VENDORS = {"claude-code": "Claude Code", "codex": "Codex", "human": "person", "tmux": "tmux pane", "other": "other agent"}
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


def content_security_policy(nonce: str = "") -> str:
    """Nothing loads from anywhere else. A page gets one script, named by a nonce, that may only ask this server."""
    script = f"script-src 'nonce-{nonce}'; connect-src 'self'; " if nonce else ""
    return f"default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; {script}base-uri 'none'; form-action 'none'"


STYLE = """
:root { color-scheme: light dark;
  --paper:#edf1ef; --panel:#fbfcfb; --ink:#13201c; --soft:#56645f; --rule:#cad3cf;
  --go:#1b7a57; --wait:#a5650c; --stop:#b3261e; --line:#2b5aa5; }
@media (prefers-color-scheme: dark) { :root {
  --paper:#0e1513; --panel:#151e1b; --ink:#e4ebe8; --soft:#93a19c; --rule:#2b3834;
  --go:#58c79c; --wait:#e2a549; --stop:#f1877f; --line:#8fb3ee; } }
* { box-sizing:border-box; }
html { -webkit-text-size-adjust:100%; }
body { margin:0; background:var(--paper); color:var(--ink);
  font:15px/1.5 Cantarell,"Adwaita Sans","Noto Sans",system-ui,sans-serif; font-variant-numeric:tabular-nums; }
a { color:var(--line); text-underline-offset:2px; }
a:focus-visible { outline:2px solid var(--line); outline-offset:2px; border-radius:3px; }
.top { display:flex; flex-wrap:wrap; align-items:baseline; gap:6px 22px; padding:14px 28px; border-bottom:1px solid var(--rule); background:var(--panel); }
.top .name { font-weight:800; font-size:17px; letter-spacing:-.01em; color:var(--ink); text-decoration:none; }
.top nav { display:flex; flex-wrap:wrap; gap:4px 18px; flex:1; }
.live { color:var(--go); font-size:13px; } .live.off { color:var(--stop); }
main { max-width:1180px; margin:0 auto; padding:26px 28px 80px; }
h1 { font-size:30px; line-height:1.15; font-weight:800; letter-spacing:-.02em; margin:0 0 6px; }
h2 { font-size:19px; font-weight:800; letter-spacing:-.01em; margin:40px 0 12px; }
.note { color:var(--soft); margin:0 0 4px; max-width:70ch; }
.small { color:var(--soft); font-size:13px; }
.lamp { display:inline-block; width:10px; height:10px; border-radius:50%; margin-right:8px; background:var(--soft); }
.lamp.go { background:var(--go); } .lamp.wait { background:var(--wait); } .lamp.stop { background:var(--stop); }
.lamp.none { background:transparent; border:1.5px solid var(--soft); }
table { width:100%; border-collapse:collapse; background:var(--panel); border:1px solid var(--rule); border-radius:8px; overflow:hidden; }
th { text-align:left; font-weight:600; color:var(--soft); font-size:13px; padding:9px 14px; border-bottom:1px solid var(--rule); }
td { padding:11px 14px; border-bottom:1px solid var(--rule); vertical-align:top; }
tr:last-child td { border-bottom:0; }
td.name a { font-weight:700; }
.stuck td { background:color-mix(in srgb, var(--stop) 7%, transparent); }
.scroll { overflow-x:auto; } .scroll table { min-width:720px; }
.map { background:var(--panel); border:1px solid var(--rule); border-radius:8px; padding:6px 10px; overflow-x:auto; }
.map svg { display:block; width:max(100%,700px); height:auto; }
.map text { fill:var(--ink); font:14px Cantarell,"Adwaita Sans",system-ui,sans-serif; }
.map .sub { fill:var(--soft); font-size:12px; } .map .on-line { fill:var(--line); font-size:12px; }
.map .wire { stroke:var(--soft); stroke-width:1.5; fill:none; } .map .wire.asks { stroke-dasharray:2 5; }
.map .dot.go { fill:var(--go); } .map .dot.wait { fill:var(--wait); } .map .dot.stop { fill:var(--stop); }
.map .dot.none { fill:var(--panel); stroke:var(--soft); stroke-width:1.5; }
.msg { background:var(--panel); border:1px solid var(--rule); border-radius:8px; margin:12px 0; overflow-wrap:anywhere; }
.msg > header, .msg .line { display:flex; flex-wrap:wrap; gap:4px 14px; align-items:baseline; padding:12px 18px 0; }
.msg .id { font-weight:800; font-size:17px; color:var(--ink); text-decoration:none; }
.msg .kind { font-weight:700; }
.msg .urgent { color:var(--stop); font-weight:800; }
.msg .body { padding:2px 18px 6px; max-width:78ch; }
.msg .body p { margin:8px 0; } .msg .body h3, .msg .body h4, .msg .body h5, .msg .body h6 { font-size:15px; margin:14px 0 4px; }
.msg.gone .body, .msg.gone .kind { color:var(--soft); } .msg.gone .id { text-decoration:line-through; }
.msg .taken { margin:8px 18px 0; color:var(--stop); font-weight:700; }
.journeys { border-top:1px solid var(--rule); padding:10px 18px 12px; display:grid; gap:10px; }
.msg.row .journeys { border-top:0; padding-top:6px; }
.journey { display:grid; grid-template-columns:minmax(90px,150px) 1fr; gap:6px 14px; align-items:start; }
.journey .who { font-weight:700; padding-top:13px; }
.track { list-style:none; margin:0; padding:0; display:flex; }
.track li { flex:1 1 0; min-width:0; position:relative; padding:20px 6px 0 0; font-size:13px; color:var(--soft); }
.track li::before { content:""; position:absolute; top:5px; left:0; width:10px; height:10px; border-radius:50%;
  border:2px solid var(--rule); background:var(--panel); z-index:1; }
.track li::after { content:""; position:absolute; top:9px; left:10px; right:0; height:2px; background:var(--rule); }
.track li:last-child { flex:0 0 auto; } .track li:last-child::after { display:none; }
.track li.on, .track li.passed, .track li.now { color:var(--ink); }
.track li.on::before, .track li.passed::before { background:var(--ink); border-color:var(--ink); }
.track li.passed::before { top:7px; left:2px; width:6px; height:6px; }
.track li.on::after, .track li.passed::after { background:var(--ink); }
.track li.now { font-weight:700; }
.track li.now::before { top:3px; left:-2px; width:14px; height:14px; border-width:4px; border-color:var(--line); }
.track li.now.is-queued, .track li.now.is-posted { color:var(--wait); }
.track li.now.is-queued::before, .track li.now.is-posted::before { border-color:var(--wait); }
.track li.on.is-done { color:var(--go); font-weight:700; } .track li.on.is-done::before { background:var(--go); border-color:var(--go); }
.track li.bad { color:var(--stop); font-weight:700; } .track li.bad::before { background:var(--stop); border-color:var(--stop); }
.track li.end { color:var(--stop); font-weight:700; }
.track li.end::before { border-radius:2px; background:var(--stop); border-color:var(--stop); }
.track time { display:block; font-weight:400; color:var(--soft); }
.att { display:block; max-width:min(100%,560px); height:auto; border:1px solid var(--rule); border-radius:6px; margin:10px 18px 4px; }
.attn { margin:0 18px 10px; }
pre { background:var(--paper); border:1px solid var(--rule); border-radius:6px; padding:10px; overflow-x:auto; }
code, pre, .tool { font-family:"Adwaita Mono",ui-monospace,Menlo,monospace; font-size:13px; }
.more { margin:18px 0; }
.split { display:grid; grid-template-columns:minmax(0,3fr) minmax(0,2fr); gap:28px; align-items:start; }
.split h2 { margin-top:28px; }
.chat { background:var(--panel); border:1px solid var(--rule); border-radius:8px; padding:4px 18px 14px; overflow-wrap:anywhere; }
.said { padding:12px 0 0; } .said + .said, .tool + .said { border-top:1px solid var(--rule); margin-top:12px; }
.said .by { font-weight:700; } .said p { margin:4px 0 0; white-space:pre-wrap; max-width:78ch; }
.said.agent .by { color:var(--line); } .said.notice .by { color:var(--wait); }
.tool { color:var(--soft); margin:6px 0 0; white-space:pre-wrap; }
.problem { background:var(--panel); border:1px solid var(--stop); border-radius:8px; padding:14px 18px; max-width:70ch; }
@media (max-width:900px) { .split { grid-template-columns:1fr; } .journey { grid-template-columns:1fr; } .journey .who { padding-top:0; }
  main { padding:20px 16px 64px; } .top { padding:12px 16px; } h1 { font-size:25px; } }
.track li { overflow-wrap:normal; }
.split .journey { grid-template-columns:1fr; gap:2px; } .split .journey .who { padding-top:0; }
.split .track li { font-size:12px; } .split .msg .line { padding-top:10px; }
"""

LIVE_SCRIPT = """
(() => {
  const key = 'crosspatch-scroll:' + location.pathname + location.search;
  const saved = sessionStorage.getItem(key);
  if (saved) { scrollTo(0, +saved); sessionStorage.removeItem(key); }
  const lamp = document.getElementById('live');
  const { stamp, value, every } = document.body.dataset;
  let missed = 0;
  setInterval(async () => {
    if (document.hidden) return;
    try {
      const answer = await fetch(stamp, { cache: 'no-store' });
      const now = await answer.text();
      missed = 0; lamp.textContent = 'Live'; lamp.className = 'live';
      if (answer.ok && now !== value) { sessionStorage.setItem(key, String(scrollY)); location.reload(); }
    } catch (error) {
      if (++missed > 1) { lamp.textContent = 'Not live: crosspatch view has stopped. Start it again and reload.'; lamp.className = 'live off'; }
    }
  }, (+every || 3) * 1000);
})();
"""


def render_markdown(text: str) -> str:
    """A deliberately small markdown subset. Everything is escaped first, so a message cannot inject HTML."""
    out: list[str] = []
    in_code = False
    in_list: str | None = None
    paragraph: list[str] = []

    def inline(raw: str) -> str:
        escaped = html.escape(raw)
        escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
        escaped = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)
        return re.sub(
            r"\[([^\]]+)\]\((https?://[^\s)]+)\)",
            lambda m: f'<a href="{m.group(2)}" rel="noopener noreferrer">{m.group(1)}</a>',
            escaped,
        )

    def flush_paragraph() -> None:
        if paragraph:
            out.append("<p>" + "<br>".join(inline(p) for p in paragraph) + "</p>")
            paragraph.clear()

    def close_list() -> None:
        nonlocal in_list
        if in_list:
            out.append(f"</{in_list}>")
            in_list = None

    for line in text.splitlines():
        if line.startswith("```"):
            flush_paragraph()
            close_list()
            out.append("</code></pre>" if in_code else "<pre><code>")
            in_code = not in_code
            continue
        if in_code:
            out.append(html.escape(line) + "\n")
            continue
        heading = re.match(r"^(#{1,4})\s+(.*)$", line)
        bullet = re.match(r"^\s*[-*]\s+(.*)$", line)
        number = re.match(r"^\s*\d+[.)]\s+(.*)$", line)
        if heading:
            flush_paragraph()
            close_list()
            level = min(6, len(heading.group(1)) + 2)
            out.append(f"<h{level}>{inline(heading.group(2))}</h{level}>")
        elif bullet or number:
            flush_paragraph()
            tag = "ul" if bullet else "ol"
            if in_list != tag:
                close_list()
                out.append(f"<{tag}>")
                in_list = tag
            out.append(f"<li>{inline((bullet or number).group(1))}</li>")
        elif not line.strip():
            flush_paragraph()
            close_list()
        else:
            close_list()
            paragraph.append(line)
    flush_paragraph()
    close_list()
    if in_code:
        out.append("</code></pre>")
    return "\n".join(out)


def esc(value: object) -> str:
    return html.escape(str(value))


def vendor(member: Member | None, name: str, human: str) -> str:
    if name == human:
        return VENDORS["human"]
    if member is None:
        return "left the bridge"
    return VENDORS.get(member.platform, member.platform)


def _newness(at: str) -> float:
    age = control.seconds_since(at)
    return -age if age is not None else float("-inf")


def _iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp).astimezone().isoformat(timespec="seconds")


def track(row: dict[str, Any], name: str) -> str:
    """One member's journey of one message, as a line of stations with the time under each one reached."""
    parts = []
    for stop in control.stations(row, name):
        when = events.clock(stop["at"]) if stop["at"] else ""
        time_tag = f"<time title='{esc(stop['at'])}'>{esc(when)}</time>" if when else ""
        title = f" title='{esc(stop['detail'])}'" if stop["detail"] else ""
        word = stop["label"].split(" ", 1)[0]
        parts.append(f"<li class='{stop['mark']} is-{esc(word)}'{title}>{esc(stop['label'])}{time_tag}</li>")
    return f"<ol class='track'>{''.join(parts)}</ol>"


def journeys(row: dict[str, Any], link_member: Callable[[str], str]) -> str:
    if not row["recipients"]:
        return "<div class='journeys small'>It reaches nobody who is in the thread now.</div>"
    lines = [
        f"<div class='journey'><span class='who'><a href='{link_member(name)}'>{esc(name)}</a></span>{track(row, name)}</div>"
        for name in row["recipients"]
    ]
    return f"<div class='journeys'>{''.join(lines)}</div>"


class Site:
    def __init__(self, projects: list[Project], token: str | None = None) -> None:
        self.projects = projects
        self.token = token or secrets.token_urlsafe(18)

    def base(self) -> str:
        return f"/{self.token}"

    def thread_url(self, number: int, thread: str, message_id: str = "", count: int = 0) -> str:
        query = f"?n={count}" if count else ""
        anchor = f"#m{message_id}" if message_id else ""
        return f"{self.base()}/p/{number}/{quote(thread)}{query}{anchor}"

    def member_url(self, number: int, name: str) -> str:
        return f"{self.base()}/m/{number}/{quote(name)}"

    def page(self, title: str, body: str, scope: str, nonce: str, every: int = 3) -> bytes:
        nav = [f"<a href='{self.base()}/'>Overview</a>"]
        for number, project in enumerate(self.projects):
            try:
                threads = [t for t in list_threads(project) if t.status == "open"]
            except CrossError:
                continue
            nav += [f"<a href='{self.thread_url(number, t.name)}'>{esc(t.name)}</a>" for t in threads]
        return (
            f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>{esc(title)}</title><style>{STYLE}</style></head>"
            f"<body data-stamp='{self.base()}/stamp/{esc(scope)}' data-value='{esc(self.stamp(scope))}' data-every='{every}'>"
            f"<div class='top'><a class='name' href='{self.base()}/'>crosspatch control room</a><nav>{''.join(nav)}</nav>"
            f"<span id='live' class='live' role='status'>Live</span></div>"
            f"<main>{body}</main><script nonce='{nonce}'>{LIVE_SCRIPT}</script></body></html>"
        ).encode()

    def stamp(self, scope: str) -> str:
        """The value a page compares to know it is out of date. A member's page also follows that member's chat."""
        return control.stamp(self.projects, with_chats=scope != "all")

    # Overview

    def _project_data(self, project: Project) -> tuple[Agreement, dict[str, Member], list[Thread], dict[str, list[dict[str, Any]]]]:
        agreement = load_agreement(project)
        threads = list_threads(project)
        rows = {t.name: control.thread_rows(project, agreement, t) for t in threads if t.status == "open"}
        return agreement, load_members(project), threads, rows

    def index(self, nonce: str = "") -> bytes:
        parts = [
            "<h1>Who is doing what</h1>",
            "<p class='note'>Every member, every thread and every message still in flight on this machine. "
            "This page only reads. Nothing here sends, wakes or changes anything.</p>",
        ]
        for number, project in enumerate(self.projects):
            if len(self.projects) > 1:
                parts.append(f"<h2>{esc(project.root.name)}</h2><p class='small'>{esc(project.root)}</p>")
            try:
                agreement, members, threads, rows = self._project_data(project)
            except CrossError as exc:
                parts.append(f"<p class='problem'>{esc(exc)}</p>")
                continue
            every = [row for found in rows.values() for row in found]
            names = list(dict.fromkeys(n for t in threads if t.status == "open" for n in t.members))
            names += [n for n in members if n not in names]
            health = {n: control.member_health(members.get(n), n, agreement.human, every) for n in names}
            parts.append(self._members_table(number, agreement, members, threads, health, every))
            parts.append(self._map(number, agreement, members, threads, health, rows))
            parts.append(self._in_flight(number, every))
            parts.append(self._threads_table(number, project, threads, rows))
        return self.page("crosspatch control room", "".join(parts), "all", nonce)

    def _members_table(
        self, number: int, agreement: Agreement, members: dict[str, Member], threads: list[Thread],
        health: dict[str, control.Health], every: list[dict[str, Any]],
    ) -> str:
        if not health:
            return "<h2>Members</h2><p class='note'>No members yet. Add one with <code>crosspatch join</code>.</p>"
        out = ["<h2>Members</h2><div class='scroll'><table><tr><th>Member</th><th>Runs on</th><th>Role</th><th>Now</th><th>Last message sent</th></tr>"]
        newest = sorted(every, key=lambda row: _newness(row["created"]), reverse=True)
        for name, state in health.items():
            roles = sorted({f"{t.role_of(name)} in {t.name}" for t in threads if t.status == "open" and name in t.members})
            last = next((row for row in newest if row["from"] == name), None)
            last_text = "none yet"
            if last:
                last_text = (
                    f"<a href='{self.thread_url(number, last['thread'], last['id'])}'>{esc(last['thread'])} {esc(last['id'])}</a> "
                    f"{esc(last['kind'])}, {esc(events.age(last['created']))} ago"
                )
            reason = f"<br><span class='small'>{esc(state.reason)}</span>" if state.reason else ""
            out.append(
                f"<tr class='{'stuck' if state.lamp == 'stop' else ''}'>"
                f"<td class='name'><a href='{self.member_url(number, name)}'>{esc(name)}</a></td>"
                f"<td>{esc(vendor(members.get(name), name, agreement.human))}</td>"
                f"<td>{esc(', '.join(roles) or 'in no open thread')}</td>"
                f"<td><span class='lamp {state.lamp}'></span>{esc(state.label)}{reason}</td><td>{last_text}</td></tr>"
            )
        out.append("</table></div>")
        return "".join(out)

    def _map(
        self, number: int, agreement: Agreement, members: dict[str, Member], threads: list[Thread],
        health: dict[str, control.Health], rows: dict[str, list[dict[str, Any]]],
    ) -> str:
        wires = control.links(threads, agreement.human)
        if not wires:
            return ""
        leads = list(dict.fromkeys(lead for lead, _, _ in wires))
        others = [n for n in dict.fromkeys(other for _, other, _ in wires) if n not in leads]
        asks = any(agreement.human in t.members for t in threads if t.status == "open")
        step, top = 64, 36
        height = top + step * (max(len(leads), len(others), 1) - 1) + 40
        x_human, x_lead, x_other = 20, 270, 600
        y_of = {n: top + step * i for i, n in enumerate(others)} | {n: top + step * i for i, n in enumerate(leads)}
        x_of = dict.fromkeys(others, x_other) | dict.fromkeys(leads, x_lead)
        subs = {n: f"{vendor(members.get(n), n, agreement.human)}, leads" for n in leads}
        for _, other, thread in wires:
            open_count = sum(1 for row in rows.get(thread, []) if control.in_flight(row))
            via = f"{thread} ({open_count} in flight)" if open_count else thread
            subs[other] = f"{subs[other]}, {via}" if other in subs else f"{vendor(members.get(other), other, agreement.human)}, in {via}"

        def after(name: str, sub: str) -> float:
            return 26 + max(len(name) * 8.6, len(sub) * 6.4)

        svg = [f"<svg viewBox='0 0 880 {height}' role='img' aria-label='Who leads whom, by thread'>"]
        if asks:
            y_human = top + step * (len(leads) - 1) / 2
            sub = "decides, and is asked"
            x1 = x_human + after(agreement.human, sub)
            for lead in leads:
                y = y_of[lead] - 4
                svg.append(f"<path class='wire asks' d='M{x1} {y_human - 4} C{x1 + 50} {y_human - 4} {x_lead - 60} {y} {x_lead - 12} {y}'/>")
            svg.append(self._node(number, agreement.human, sub, x_human, y_human, health.get(agreement.human)))
        for lead, other, _ in dict.fromkeys((lead, other, "") for lead, other, _ in wires):
            x1, y1, x2, y2 = x_of[lead] + after(lead, subs[lead]), y_of[lead] - 4, x_of[other] - 12, y_of[other] - 4
            middle = (x1 + x2) / 2
            svg.append(f"<path class='wire' d='M{x1} {y1} C{middle} {y1} {middle} {y2} {x2} {y2}'/>")
        for name in leads + others:
            svg.append(self._node(number, name, subs[name], x_of[name], y_of[name], health.get(name)))
        svg.append("</svg>")
        note = "A line runs from a lead to each member it briefs, in the thread named under that member."
        if asks:
            note += " Dotted lines carry what only the person decides."
        return f"<h2>Who leads whom</h2><div class='map'>{''.join(svg)}</div><p class='small'>{note}</p>"

    def _node(self, number: int, name: str, sub: str, x: float, y: float, state: control.Health | None) -> str:
        lamp = state.lamp if state else "none"
        return (
            f"<circle class='dot {lamp}' cx='{x}' cy='{y - 4}' r='6'/>"
            f"<a href='{self.member_url(number, name)}'><text x='{x + 14}' y='{y + 1}' font-weight='700'>{esc(name)}</text></a>"
            f"<text class='sub' x='{x + 14}' y='{y + 18}'>{esc(sub)}</text>"
        )

    def _row_line(self, number: int, row: dict[str, Any]) -> str:
        urgent = "<span class='urgent'>urgent</span>" if row["priority"] == messages.URGENT else ""
        return (
            f"<article class='msg row'><div class='line'>"
            f"<a class='id' href='{self.thread_url(number, row['thread'], row['id'])}'>{esc(row['thread'])} {esc(row['id'])}</a>"
            f"{urgent}<span class='kind'>{esc(row['kind'])}</span><span>{esc(row['from'])} to {esc(row['to'])}</span>"
            f"<span class='small'>{esc(events.age(row['created']))} ago</span></div>"
            f"{journeys(row, lambda name: self.member_url(number, name))}</article>"
        )

    def _in_flight(self, number: int, every: list[dict[str, Any]]) -> str:
        flying = [row for row in every if control.in_flight(row)]
        flying.sort(key=lambda row: (row["priority"] != messages.URGENT, -_newness(row["created"])))
        if not flying:
            return "<h2>In flight</h2><p class='note'>Nothing is waiting. Every message has been seen, and every ask answered.</p>"
        out = [
            "<h2>In flight</h2>",
            "<p class='note'>Messages someone still has to act on, newest first, urgent ones on top. Each line follows one message to one member.</p>",
        ]
        out += [self._row_line(number, row) for row in flying[:OVERVIEW_IN_FLIGHT]]
        if len(flying) > OVERVIEW_IN_FLIGHT:
            out.append(f"<p class='small'>And {len(flying) - OVERVIEW_IN_FLIGHT} older ones. Open a thread to see them in place.</p>")
        return "".join(out)

    def _threads_table(self, number: int, project: Project, threads: list[Thread], rows: dict[str, list[dict[str, Any]]]) -> str:
        if not threads:
            return "<h2>Threads</h2><p class='note'>No threads yet. Pair two members with <code>crosspatch link</code>.</p>"
        out = ["<h2>Threads</h2><div class='scroll'><table><tr><th>Thread</th><th>Members</th><th>Messages</th><th>In flight</th></tr>"]
        for thread in threads:
            found = rows.get(thread.name)
            count = len(found) if found is not None else len(messages.message_files(project.thread_dir(thread.name)))
            last = "closed" if thread.status != "open" else (f"last {events.age(found[-1]['created'])} ago" if found else "no messages yet")
            who = ", ".join(f"{esc(n)} ({esc(r)})" for r, ns in thread.roles.items() for n in ns)
            flying = sum(1 for row in found or [] if control.in_flight(row))
            out.append(
                f"<tr><td class='name'><a href='{self.thread_url(number, thread.name)}'>{esc(thread.name)}</a></td><td>{who}</td>"
                f"<td>{count}<br><span class='small'>{esc(last)}</span></td><td>{flying or 'none'}</td></tr>"
            )
        out.append("</table></div>")
        return "".join(out)

    # One thread

    def thread(self, number: int, name: str, count: int = PAGE_MESSAGES, nonce: str = "") -> bytes:
        project = self.projects[number]
        agreement = load_agreement(project)
        thread = load_thread(project, name)
        members = load_members(project)
        listed = messages.list_messages(project, name)
        rows = {row["id"]: row for row in control.thread_rows(project, agreement, thread)}
        gone = messages.withdrawn(listed, agreement)
        who = ", ".join(
            f"<a href='{self.member_url(number, n)}'>{esc(n)}</a> ({esc(r)}, {esc(vendor(members.get(n), n, agreement.human))})"
            for r, ns in thread.roles.items() for n in ns
        )
        closed = "" if thread.status == "open" else " This thread is closed."
        parts = [f"<h1>{esc(thread.name)}</h1><p class='note'>{who}.{closed}</p><p class='small'>{esc(project.root)}</p>"]
        if not listed:
            parts.append("<p class='note'>No messages yet. The first one appears here as soon as it is posted.</p>")
        shown = listed[-count:] if count > 0 else listed
        if len(shown) < len(listed):
            more = min(len(listed), len(shown) + PAGE_MESSAGES)
            parts.append(
                f"<p class='more'>Showing the newest {len(shown)} of {len(listed)}. "
                f"<a href='{self.thread_url(number, name, count=more)}'>Show {more - len(shown)} older</a> or "
                f"<a href='{self.thread_url(number, name, count=len(listed))}'>all of them</a>.</p>"
            )
        on_page = {m.id for m in shown}
        for message in shown:
            parts.append(self._message(number, project, name, message, rows[message.id], gone, on_page, len(listed)))
        return self.page(f"{thread.name}, crosspatch control room", "".join(parts), "all", nonce)

    def _message(
        self, number: int, project: Project, name: str, message: messages.Message, row: dict[str, Any],
        gone: dict[str, tuple[str, str]], on_page: set[str], total: int,
    ) -> str:
        def ref(message_id: str) -> str:
            url = f"#m{message_id}" if message_id in on_page else self.thread_url(number, name, message_id, total)
            return f"<a href='{url}'>{esc(message_id)}</a>"

        notes = []
        if message.reply_to:
            notes.append(f"answers {ref(message.reply_to)}")
        if message.supersedes:
            notes.append("replaces " + " and ".join(ref(i) for i in message.supersedes))
        if message.cancels:
            notes.append("cancels " + " and ".join(ref(i) for i in message.cancels))
        urgent = "<span class='urgent'>urgent</span>" if message.urgent else ""
        out = [
            f"<article class='msg{' gone' if message.id in gone else ''}' id='m{message.id}'><header>"
            f"<a class='id' href='#m{message.id}'>{esc(message.id)}</a>{urgent}<span class='kind'>{esc(message.kind)}</span>"
            f"<span>{esc(message.sender)} to {esc(message.to)}</span>"
            f"<span class='small'><time title='{esc(message.created)}'>{esc(events.clock(message.created))}</time>"
            f"{', ' + ', '.join(notes) if notes else ''}</span></header>"
        ]
        if message.id in gone:
            by, how = gone[message.id]
            out.append(f"<p class='taken'>{esc(how.capitalize())} by {ref(by)}. Nobody acts on this one.</p>")
        out.append(f"<div class='body'>{render_markdown(message.body)}</div>")
        for index, item in enumerate(message.attachments):
            url = f"{self.base()}/p/{number}/{quote(name)}/{message.id}/{index}"
            kind = mimetypes.guess_type(item.path)[0] or ""
            label = f"<span class='small'>{esc(item.path)}, sha256 {esc(messages.attachment_status(project, item))}</span>"
            if kind in IMAGE_TYPES:
                out.append(f"<a href='{url}'><img class='att' src='{url}' alt='{esc(item.path)}' loading='lazy'></a><p class='attn'>{label}</p>")
            else:
                out.append(f"<p class='attn'><a href='{url}'>{esc(item.path)}</a> {label}</p>")
        out.append(journeys(row, lambda member: self.member_url(number, member)))
        out.append("</article>")
        return "".join(out)

    # One member and its own chat

    def member(self, number: int, name: str, nonce: str = "") -> bytes:
        project = self.projects[number]
        agreement, members, threads, rows = self._project_data(project)
        member = members.get(name)
        if member is None and name != agreement.human and not any(name in t.members for t in threads):
            raise FileNotFoundError(name)
        every = [row for found in rows.values() for row in found]
        state = control.member_health(member, name, agreement.human, every)
        roles = sorted(
            f"{esc(t.role_of(name))} in <a href='{self.thread_url(number, t.name)}'>{esc(t.name)}</a>"
            for t in threads if t.status == "open" and name in t.members
        )
        reason = f" {esc(state.reason[:1].upper() + state.reason[1:])}." if state.reason else ""
        parts = [
            f"<h1>{esc(name)}</h1>",
            f"<p class='note'><span class='lamp {state.lamp}'></span>{esc(state.label.capitalize())}.{reason}</p>",
            f"<p class='note'>{esc(vendor(member, name, agreement.human).capitalize())}, {', '.join(roles) or 'in no open thread'}.</p>",
        ]
        if member is not None and member.session:
            parts.append(f"<p class='small'>Session {esc(member.session)}, woken through {esc(member.wake.adapter)}.</p>")
        mine = [row for row in every if row["from"] == name or name in row["recipients"]]
        mine.sort(key=lambda row: _newness(row["created"]), reverse=True)
        side = ["<h2>Its crosspatch messages</h2>"]
        if not mine:
            side.append("<p class='note'>None yet.</p>")
        side += [self._row_line(number, row) for row in mine[:MEMBER_MESSAGES]]
        title = f"{name}, crosspatch control room"
        if name == agreement.human or member is None:
            return self.page(title, "".join(parts + side), "all", nonce)
        chat = ["<h2>Its own chat</h2>"]
        found = transcripts.read(member)
        if found.problem:
            chat.append(f"<p class='problem'>{esc(found.problem)}</p>")
        if found.entries:
            changed = f", last changed {events.age(_iso(found.updated))} ago" if found.updated else ""
            chat.append(f"<p class='small'>The last {len(found.entries)} things said or done{changed}. Long texts are cut short.</p><div class='chat'>")
            speakers = {"user": "Person or wake", "agent": name, "notice": "crosspatch notice"}
            for entry in found.entries:
                when = events.clock(entry.at) if entry.at else ""
                at = f" <span class='small'>{esc(when)}</span>" if when else ""
                if entry.who == "tool":
                    chat.append(f"<p class='tool'>{esc(entry.text)}</p>")
                else:
                    chat.append(f"<div class='said {entry.who}'><span class='by'>{esc(speakers[entry.who])}</span>{at}<p>{esc(entry.text)}</p></div>")
            chat.append("</div>")
        parts.append(f"<div class='split'><section>{''.join(chat)}</section><section>{''.join(side)}</section></div>")
        return self.page(title, "".join(parts), "chats", nonce, every=8)

    def attachment(self, number: int, name: str, message_id: str, index: int) -> tuple[bytes, str]:
        project = self.projects[number]
        message = messages.get_message(project, name, message_id)
        item = message.attachments[index]
        path = (project.root / item.path).resolve()
        if not project.contains(path) or not path.is_file():
            raise FileNotFoundError(item.path)
        kind = mimetypes.guess_type(item.path)[0] or "application/octet-stream"
        if kind not in IMAGE_TYPES:
            kind = "text/plain; charset=utf-8" if kind.startswith("text/") else "application/octet-stream"
        return path.read_bytes(), kind


def make_handler(site: Site, port_ref: Callable[[], int]) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "crosspatch"
        sys_version = ""

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - the base class names it so
            return

        def _send(self, status: int, body: bytes, kind: str = "text/html; charset=utf-8", nonce: str = "") -> None:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Security-Policy", content_security_policy(nonce))
            for key, value in SECURITY_HEADERS.items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _refuse(self) -> None:
            self._send(HTTPStatus.METHOD_NOT_ALLOWED, b"the control room only reads", "text/plain")

        do_POST = do_PUT = do_DELETE = do_PATCH = _refuse  # noqa: N815 - the base class names them so

        def do_HEAD(self) -> None:  # noqa: N802 - the base class names it so
            self.do_GET()

        def do_GET(self) -> None:  # noqa: N802 - the base class names it so
            allowed_hosts = {f"{HOST}:{port_ref()}", f"localhost:{port_ref()}"}
            if self.headers.get("Host", "") not in allowed_hosts:
                self._send(HTTPStatus.FORBIDDEN, b"forbidden", "text/plain")
                return
            path, _, query = self.path.partition("?")
            prefix = site.base()
            if not (path == prefix or path.startswith(prefix + "/")) or not secrets.compare_digest(path[: len(prefix)], prefix):
                self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")
                return
            parts = [unquote(p) for p in path[len(prefix) :].split("/") if p]
            nonce = secrets.token_urlsafe(16)
            try:
                if not parts:
                    self._send(HTTPStatus.OK, site.index(nonce), nonce=nonce)
                elif len(parts) == 2 and parts[0] == "stamp" and parts[1] in ("all", "chats"):
                    self._send(HTTPStatus.OK, site.stamp(parts[1]).encode(), "text/plain; charset=utf-8")
                elif len(parts) == 3 and parts[0] == "p":
                    count = int(parse_qs(query).get("n", [str(PAGE_MESSAGES)])[0])
                    self._send(HTTPStatus.OK, site.thread(int(parts[1]), parts[2], count, nonce), nonce=nonce)
                elif len(parts) == 3 and parts[0] == "m":
                    self._send(HTTPStatus.OK, site.member(int(parts[1]), parts[2], nonce), nonce=nonce)
                elif len(parts) == 5 and parts[0] == "p":
                    body, kind = site.attachment(int(parts[1]), parts[2], parts[3], int(parts[4]))
                    self._send(HTTPStatus.OK, body, kind)
                else:
                    self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")
            except (CrossError, ValueError, IndexError, FileNotFoundError):
                self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")

    return Handler


def serve(projects: list[Project], port: int = 0, token: str | None = None) -> tuple[ThreadingHTTPServer, str]:
    site = Site(projects, token)
    holder: dict[str, int] = {}
    server = ThreadingHTTPServer((HOST, port), make_handler(site, lambda: holder["port"]))
    holder["port"] = server.server_address[1]
    return server, f"http://{HOST}:{holder['port']}{site.base()}/"
