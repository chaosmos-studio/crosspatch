"""Reproductions of the reliability gaps still open, each on a throwaway project.

Run with `cd tests && python -m unittest repro_gaps -v`. Every test passes while its gap is open, and each
one is replaced by a test of the fix when the gap closes. Unittest discovery skips this file by name.
Closed in 0.4.0, now in test_states.py: per-message state, queued wakes called woken, owed replies that only grow.
Closed in 0.5.0, now in test_priority.py: nothing could be urgent, and a correction did not reach a reader of the first message.
"""

from __future__ import annotations

import unittest

from helpers import BridgeCase


class Gaps(BridgeCase):
    def setUp(self) -> None:
        super().setUp()
        self.pair()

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
