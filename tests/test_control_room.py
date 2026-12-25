from __future__ import annotations

import http.client
import json
import os
import threading
import time
from pathlib import Path

from helpers import BridgeCase

from crosspatch import control, transcripts, viewer
from crosspatch.agreement import load_agreement
from crosspatch.project import Project, find_project
from crosspatch.registry import Member, list_threads, load_members, load_thread

CLAUDE_ID = "11111111-2222-4333-8444-555555555555"
CODEX_ID = "01a21b67-a5dd-7512-99aa-408d22a85688"


def write_lines(path: Path, records: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    return path


def claude_chat(home: Path, records: list[dict] | None = None) -> Path:
    records = records or [
        {"type": "mode", "mode": "auto"},
        {"type": "user", "timestamp": "2026-01-05T10:00:00Z", "message": {"role": "user", "content": "Paint the <b>door</b> blue."}},
        {"type": "assistant", "timestamp": "2026-01-05T10:00:05Z", "message": {"role": "assistant", "content": [
            {"type": "thinking", "thinking": "private reasoning"},
            {"type": "text", "text": "I will paint it now."},
            {"type": "tool_use", "name": "Bash", "input": {"command": "paint --door", "description": "Paint the door"}},
        ]}},
        {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "content": "secret tool output"}]}},
        {"type": "assistant", "isSidechain": True, "message": {"role": "assistant", "content": [{"type": "text", "text": "a helper spoke"}]}},
    ]
    return write_lines(home / "projects" / "-work" / f"{CLAUDE_ID}.jsonl", records)


def codex_chat(home: Path, records: list[dict] | None = None) -> Path:
    records = records or [
        {"type": "turn_context", "payload": {"model": "some-model"}},
        {"type": "response_item", "timestamp": "2026-01-05T10:01:00Z", "payload": {
            "type": "message", "role": "user", "content": [{"type": "input_text", "text": "[crosspatch] New BRIEF 0001 from lead"}]}},
        {"type": "response_item", "payload": {"type": "message", "role": "developer", "content": [{"type": "input_text", "text": "hidden rules"}]}},
        {"type": "response_item", "payload": {"type": "reasoning", "encrypted_content": "zzz"}},
        {"type": "response_item", "payload": {"type": "function_call", "name": "shell", "arguments": "{\"cmd\":\"ls\"}"}},
        {"type": "response_item", "payload": {"type": "custom_tool_call", "name": "exec", "input": "x" * 500}},
        {"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "The door is blue."}]}},
    ]
    return write_lines(home / "sessions" / "2026" / "01" / "05" / f"rollout-2026-01-05T10-00-00-{CODEX_ID}.jsonl", records)


class Transcripts(BridgeCase):
    def setUp(self) -> None:
        super().setUp()
        self.claude = Member("lead", "lead", "claude-code", f"claude:{CLAUDE_ID}")
        self.codex = Member("maker", "builder", "codex", f"codex:{CODEX_ID}")
        transcripts._found.clear()

    def test_a_claude_chat_shows_what_was_said_and_which_tools_ran(self) -> None:
        claude_chat(Path(os.environ["CLAUDE_CONFIG_DIR"]))
        found = transcripts.read(self.claude)
        self.assertEqual(found.problem, "")
        self.assertEqual([(e.who, e.text) for e in found.entries], [
            ("user", "Paint the <b>door</b> blue."), ("agent", "I will paint it now."), ("tool", "Bash: Paint the door"),
        ])
        self.assertGreater(transcripts.updated(self.claude), 0)

    def test_a_codex_chat_shows_messages_and_tools_and_marks_crosspatch_notices(self) -> None:
        codex_chat(Path(os.environ["CODEX_HOME"]))
        found = transcripts.read(self.codex)
        self.assertEqual([e.who for e in found.entries], ["notice", "tool", "tool", "agent"])
        self.assertEqual(found.entries[1].text, 'shell: {"cmd":"ls"}')
        self.assertLess(len(found.entries[2].text), 200)
        self.assertEqual(found.entries[3].text, "The door is blue.")

    def test_an_unknown_format_is_named_and_never_raises(self) -> None:
        claude_chat(Path(os.environ["CLAUDE_CONFIG_DIR"]), [{"kind": "v9", "blob": [1, 2]}, {"type": "assistant", "message": "not a dict"}])
        found = transcripts.read(self.claude)
        self.assertEqual(found.entries, [])
        self.assertIn("Format not understood", found.problem)
        path = codex_chat(Path(os.environ["CODEX_HOME"]))
        path.write_bytes(b"\x00\xff not json at all\n{broken\n")
        transcripts._found.clear()
        self.assertEqual(transcripts.read(self.codex).entries, [])

    def test_a_member_without_a_chat_file_says_so(self) -> None:
        self.assertIn("No chat file found", transcripts.read(self.claude).problem)
        self.assertIn("no session", transcripts.read(Member("x", "builder", "codex")).problem)
        self.assertIn("only", transcripts.read(Member("x", "builder", "tmux", "tmux:%1")).problem)
        self.assertIsNone(transcripts.find(Member("x", "builder", "claude-code", "claude:../../etc/passwd")))
        self.assertIsNone(transcripts.find(Member("x", "builder", "claude-code", "claude:*")))


class Rows(BridgeCase):
    def setUp(self) -> None:
        super().setUp()
        self.pair()
        self.project = Project(self.root)
        transcripts._found.clear()

    def rows(self) -> list[dict]:
        return control.thread_rows(self.project, load_agreement(self.project), load_thread(self.project, "art"))

    def marks(self, row: dict, name: str) -> list[tuple[str, str]]:
        return [(stop["label"], stop["mark"]) for stop in control.stations(row, name)]

    def test_the_stations_follow_a_message_to_done(self) -> None:
        self.cli_ok("send", "art", "--kind", "BRIEF", "-m", "paint", "--as", "lead")
        self.assertEqual(self.marks(self.rows()[0], "maker"), [
            ("posted", "on"), ("queued", "now"), ("shown", "off"), ("read", "off"), ("working", "off"), ("done", "off"),
        ])
        self.cli_ok("reply", "art", "1", "--kind", "REPORT", "-m", "painted", "--as", "maker")
        first, second = self.rows()
        self.assertEqual(self.marks(first, "maker")[-1], ("done", "on"))
        self.assertEqual([mark for _, mark in self.marks(first, "maker")][2:5], ["passed", "on", "passed"])
        self.assertEqual([label for label, _ in self.marks(second, "lead")], ["posted", "queued", "shown", "read"])

    def test_a_message_taken_back_ends_its_journey_there(self) -> None:
        self.cli_ok("send", "art", "--kind", "BRIEF", "-m", "paint", "--as", "lead")
        self.cli_ok("send", "art", "--kind", "BRIEF", "-m", "do not paint", "--supersedes", "1", "--as", "lead")
        self.assertEqual(self.marks(self.rows()[0], "maker")[-1], ("superseded by 0002", "end"))
        self.assertFalse(control.in_flight(self.rows()[0]))

    def health(self, name: str) -> control.Health:
        return control.member_health(load_members(self.project).get(name), name, "sam", self.rows())

    def test_health_names_what_holds_a_member_up(self) -> None:
        self.assertEqual(self.health("sam").label, "nothing waits")
        self.assertEqual((self.health("maker").label, self.health("maker").lamp), ("idle", "go"))
        self.cli_ok("send", "art", "--kind", "BRIEF", "-m", "paint", "--as", "lead")
        self.assertEqual((self.health("maker").label, self.health("maker").lamp), ("idle", "wait"))
        path = self.project.thread_dir("art") / "0001.md"
        path.write_text(path.read_text(encoding="utf-8").replace('created: "20', 'created: "19'), encoding="utf-8")
        stuck = self.health("maker")
        self.assertEqual((stuck.label, stuck.lamp), ("stuck", "stop"))
        self.assertIn("art 0001 has waited", stuck.reason)
        self.cli_ok("send", "art", "--kind", "BRIEF", "-m", "and the gate", "--as", "lead")
        self.cli_ok("read", "art", "2", "--as", "maker")
        self.assertEqual(self.health("maker").label, "idle")
        self.cli_ok("send", "art", "--kind", "QUESTION", "-m", "blue?", "--to", "sam", "--as", "maker")
        self.assertEqual(self.health("sam").label, "waiting on you")

    def test_a_member_whose_chat_just_moved_is_busy(self) -> None:
        self.cli_ok("join", "maker", "--role", "builder", "--session", f"codex:{CODEX_ID}", "--replace", "--wake", "poll")
        self.assertEqual(self.health("maker").label, "no chat found")
        codex_chat(Path(os.environ["CODEX_HOME"]))
        transcripts._found.clear()
        self.assertEqual(self.health("maker").label, "busy")

    def test_links_run_from_each_lead_to_those_it_briefs(self) -> None:
        self.assertEqual(control.links(list_threads(self.project), "sam"), [("lead", "maker", "art")])

    def test_the_stamp_changes_when_a_message_arrives(self) -> None:
        before = control.stamp([self.project])
        self.assertEqual(before, control.stamp([self.project]))
        time.sleep(0.01)
        self.cli_ok("send", "art", "--kind", "BRIEF", "-m", "paint", "--as", "lead")
        self.assertNotEqual(before, control.stamp([self.project]))


class Pages(BridgeCase):
    def setUp(self) -> None:
        super().setUp()
        self.pair()
        self.cli_ok("join", "maker", "--role", "builder", "--session", f"codex:{CODEX_ID}", "--replace", "--wake", "poll")
        codex_chat(Path(os.environ["CODEX_HOME"]))
        transcripts._found.clear()
        self.cli_ok("send", "art", "--kind", "BRIEF", "-m", "Paint the door.", "--as", "lead", "--no-wake")
        self.cli_ok("send", "art", "--kind", "BRIEF", "--urgent", "--supersedes", "1", "-m", "Paint the <i>gate</i>.", "--as", "lead", "--no-wake")
        self.before = self.snapshot()
        self.server, self.url = viewer.serve([find_project(self.root)], token="tok")
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        super().tearDown()

    def snapshot(self) -> dict[str, tuple[int, int]]:
        return {str(p): (p.stat().st_mtime_ns, p.stat().st_size) for p in sorted(self.tmp.rglob("*")) if p.is_file()}

    def ask(self, path: str, method: str = "GET") -> tuple[int, str, http.client.HTTPResponse]:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        connection.request(method, path, headers={"Host": f"127.0.0.1:{self.port}"})
        response = connection.getresponse()
        body = response.read().decode()
        connection.close()
        return response.status, body, response

    def test_the_overview_shows_members_health_the_map_and_what_is_in_flight(self) -> None:
        status, body, response = self.ask("/tok/")
        self.assertEqual(status, 200)
        for wanted in ("Who is doing what", "Claude Code", "Codex", "Who leads whom", "In flight", "art 0002", "class='urgent'", "<ol class='track'>"):
            self.assertIn(wanted, body)
        self.assertNotIn("art 0001</a>", body.split("In flight")[1].split("Threads")[0])
        policy = response.getheader("Content-Security-Policy")
        nonce = policy.split("script-src 'nonce-")[1].split("'")[0]
        self.assertIn(f"<script nonce='{nonce}'>", body)
        self.assertIn("default-src 'none'", policy)
        self.assertIn("connect-src 'self'", policy)
        self.assertNotIn("http://", body.replace(f"http://127.0.0.1:{self.port}", ""))
        self.assertNotIn("https://", body)

    def test_a_thread_page_shows_states_and_what_was_taken_back(self) -> None:
        status, body, _ = self.ask("/tok/p/0/art")
        self.assertEqual(status, 200)
        self.assertIn("Superseded by <a href='#m0002'>0002</a>. Nobody acts on this one.", body)
        self.assertIn("replaces <a href='#m0001'>0001</a>", body)
        self.assertIn("&lt;i&gt;gate&lt;/i&gt;", body)
        self.assertIn("class='end is-superseded'", body)
        self.assertEqual(self.ask("/tok/p/0/art?n=1")[1].count("<article"), 1)
        self.assertIn("Show 1 older", self.ask("/tok/p/0/art?n=1")[1])
        self.assertEqual(self.ask("/tok/p/0/art?n=junk")[0], 404)

    def test_a_member_page_shows_its_own_chat(self) -> None:
        status, body, _ = self.ask("/tok/m/0/maker")
        self.assertEqual(status, 200)
        tool = "shell: {&quot;cmd&quot;:&quot;ls&quot;}"
        for wanted in ("Its own chat", "crosspatch notice", "The door is blue.", tool, "Its crosspatch messages", "woken through poll"):
            self.assertIn(wanted, body)
        self.assertNotIn("hidden rules", body)
        self.assertIn("This member has no session, so there is no chat to show.", self.ask("/tok/m/0/lead")[1])
        self.assertNotIn("Its own chat", self.ask("/tok/m/0/sam")[1])
        self.assertEqual(self.ask("/tok/m/0/nobody")[0], 404)

    def test_the_stamp_is_short_text_and_the_room_only_reads(self) -> None:
        status, first, response = self.ask("/tok/stamp/all")
        self.assertEqual((status, len(first)), (200, 20))
        self.assertTrue(response.getheader("Content-Type").startswith("text/plain"))
        self.assertEqual(self.ask("/tok/stamp/chats")[0], 200)
        self.assertEqual(self.ask("/tok/stamp/other")[0], 404)
        for method in ("POST", "PUT", "DELETE", "PATCH"):
            self.assertEqual(self.ask("/tok/", method)[0], 405)
        for path in ("/tok/", "/tok/p/0/art", "/tok/m/0/maker", "/tok/stamp/chats"):
            self.ask(path)
        self.assertEqual(self.snapshot(), self.before)
