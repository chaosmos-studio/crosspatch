"""Reproductions of the reliability gaps still open, each on a throwaway project.

Run with `cd tests && python -m unittest repro_gaps -v`. Every test passes while its gap is open, and each
one is replaced by a test of the fix when the gap closes. Unittest discovery skips this file by name.
Closed in 0.4.0, now in test_states.py: per-message state, queued wakes called woken, owed replies that only grow.
"""

from __future__ import annotations

import json
import unittest

from helpers import BridgeCase


class Gaps(BridgeCase):
    def setUp(self) -> None:
        super().setUp()
        self.pair()

    def test_nothing_can_be_urgent(self) -> None:
        for text in ("old work one", "old work two", "old work three"):
            self.cli_ok("send", "art", "--kind", "BRIEF", "-m", text, "--as", "lead")
        with self.assertRaises(SystemExit):
            self.cli("send", "art", "--kind", "BRIEF", "-m", "publish now", "--urgent", "--as", "lead")
        self.cli_ok("send", "art", "--kind", "BRIEF", "-m", "URGENT publish now", "--as", "lead")
        waiting = json.loads(self.cli_ok("pending", "--json", "--as", "maker"))
        self.assertEqual([row["id"] for row in waiting], ["0001", "0002", "0003", "0004"])
        self.assertEqual(set(waiting[0]) & {"priority", "urgent"}, set())

    def test_a_correction_does_not_reach_a_reader_of_the_first_message(self) -> None:
        self.cli_ok("send", "art", "--kind", "BRIEF", "-m", "move the reel to tonight", "--as", "lead")
        self.cli_ok("send", "art", "--kind", "BRIEF", "-m", "change to 0001: do not move the reel", "--as", "lead")
        shown = self.cli_ok("read", "art", "0001", "--as", "maker")
        self.assertNotIn("0002", shown)
        self.cli_ok("reply", "art", "0001", "--kind", "PLAN", "-m", "I will move the reel", "--as", "maker")
        unread = json.loads(self.cli_ok("pending", "--json", "--as", "maker"))
        self.assertEqual([row["id"] for row in unread if "unread" in row["state"]], ["0002"])
        for command in ("supersede", "cancel"):
            with self.assertRaises(SystemExit):
                self.cli(command, "art", "0001", "--as", "lead")

    def test_a_queued_wake_is_never_retried(self) -> None:
        log = self.tmp / "codex-calls.log"
        script = self.write_script("codex", f'echo "$@" >> {log}\n')
        self.cli_ok(
            "join", "maker", "--role", "builder", "--platform", "codex", "--replace",
            "--wake", "codex-queue:01a21b67-a5dd-7512-99aa-408d22a85688", "--wake-option", f"bin={script}", "--wake-option", "resume=never",
        )
        self.cli_ok("send", "art", "--kind", "BRIEF", "-m", "publish now", "--as", "lead")
        self.cli_ok("state", "art")
        calls = [line for line in log.read_text(encoding="utf-8").splitlines() if line.startswith("queue --thread")]
        self.assertEqual(len(calls), 1)

    def test_the_watch_ends_after_one_message(self) -> None:
        watcher = self.spawn("watch", "--as", "lead")
        self.cli_ok("send", "art", "--kind", "REPORT", "-m", "first report", "--as", "maker")
        self.assertEqual(watcher.wait(timeout=10), 0)
        watcher.communicate()
        idle = self.spawn("watch", "--as", "maker", "--timeout", "0.1")
        self.assertEqual(idle.wait(timeout=10), 2)
        idle.communicate()


if __name__ == "__main__":
    unittest.main()
