"""What made agents resend, misroute or miss a message: replies to your own message, old owed counts, watch output."""

from __future__ import annotations

import unittest

from helpers import BridgeCase

from crosspatch import messages
from crosspatch.project import Project


class OwnReplyTest(BridgeCase):
    def test_a_reply_to_your_own_message_goes_to_who_the_first_one_went_to(self) -> None:
        self.pair()
        self.cli_ok("send", "art", "--as", "lead", "--kind", "BRIEF", "-m", "Paint the door.")
        out = self.cli_ok("reply", "art", "1", "--as", "lead", "-m", "Blue, not red.")
        self.assertIn("to builder", out)
        second = messages.get_message(Project(self.root), "art", "2")
        self.assertEqual((second.to, second.reply_to), ("builder", "0001"))
        self.assertIn("art 0002 REPLY from lead: unread", self.cli_ok("pending", "--as", "maker"))
        self.assertIn("Nothing waits", self.cli_ok("pending", "--as", "lead"))

    def test_a_message_is_never_sent_to_its_own_sender(self) -> None:
        self.pair()
        code, _, err = self.cli("send", "art", "--as", "lead", "--kind", "BRIEF", "--to", "lead", "-m", "Note to self.")
        self.assertEqual(code, 64)
        self.assertIn("crosspatch send art --as lead --kind BRIEF --to maker", err)
        self.assertEqual(messages.list_messages(Project(self.root), "art"), [])


class OwedTest(BridgeCase):
    def test_reports_and_replies_are_not_owed_and_status_names_what_is(self) -> None:
        self.pair()
        self.cli_ok("send", "art", "--as", "maker", "--kind", "REPORT", "-m", "The door is painted.")
        self.cli_ok("send", "art", "--as", "lead", "--kind", "BRIEF", "-m", "Now the window.")
        self.cli_ok("reply", "art", "2", "--as", "maker", "-m", "On it.")
        self.assertIn("lead (lead, claude-code): 2 unread, owes 0 replies", self.cli_ok("status", "art"))
        self.cli_ok("send", "art", "--as", "maker", "--kind", "QUESTION", "-m", "**Round or square window?**\n\nI lean round.")
        status = self.cli_ok("status", "art")
        self.assertIn("owes 1 replies", status)
        self.assertIn("owes 0004 QUESTION from maker", status)
        self.assertIn("Round or square window?", status)
        self.assertIn("done art --before <id or date> --as lead", status)

    def test_done_before_an_id_or_a_date_closes_the_old_ones_in_one_go(self) -> None:
        self.pair()
        for text in ("One?", "Two?", "Three?"):
            self.cli_ok("send", "art", "--as", "maker", "--kind", "QUESTION", "-m", text)
        self.assertIn("Marked 2 done", self.cli_ok("done", "art", "--before", "3", "--as", "lead"))
        pending = self.cli_ok("pending", "--as", "lead")
        self.assertIn("art 0003", pending)
        self.assertNotIn("art 0001", pending)
        self.assertIn("Nothing waits for lead in art that far back", self.cli_ok("done", "art", "--before", "2000-01-01", "--as", "lead"))
        self.assertIn("Marked 1 done", self.cli_ok("done", "art", "--before", "2999-01-01", "--as", "lead"))
        self.assertIn("Nothing waits", self.cli_ok("pending", "--as", "lead"))
        code, _, err = self.cli("done", "art", "--before", "last week", "--as", "lead")
        self.assertEqual(code, 64)
        self.assertIn("--before takes a message id", err)

    def test_done_before_closes_only_your_own_unless_everyone_is_asked(self) -> None:
        self.pair()
        self.cli_ok("send", "art", "--as", "maker", "--kind", "GATE", "--to", "sam", "-m", "Ready for you.")
        self.assertIn("Nothing waits for lead", self.cli_ok("done", "art", "--before", "99", "--as", "lead"))
        self.assertIn("sam (human, human): 1 unread, owes 1 replies", self.cli_ok("status", "art"))
        self.assertIn("Marked 1 done", self.cli_ok("done", "art", "--before", "99", "--everyone", "--as", "lead"))
        self.assertIn("owes 0 replies\n    wake", self.cli_ok("status", "art").split("sam (human", 1)[1])


class PlainWatchTest(BridgeCase):
    def test_plain_watch_prints_a_header_line_and_the_body_only(self) -> None:
        self.pair()
        self.cli_ok("send", "art", "--as", "lead", "--kind", "BRIEF", "-m", "Paint the door.\n\nBlue.")
        self.cli_ok("reply", "art", "1", "--as", "lead", "-m", "And the frame.")
        lines = self.cli_ok("watch", "--as", "maker", "--plain", "--timeout", "5").splitlines()
        self.assertRegex(lines[0], r"^== art 0001 BRIEF from lead, \d{4}-\d\d-\d\d \d\d:\d\d$")
        self.assertEqual(lines[1:4], ["Paint the door.", "", "Blue."])
        self.assertRegex(lines[4], r"^== art 0002 REPLY from lead, .*, reply to 0001$")
        self.assertEqual(lines[5:], ["And the frame."])
        self.assertIn("art 0001", self.cli_ok("state", "art", "--all"))
        self.assertIn("announced", self.cli_ok("state", "art", "--all"))

    def test_plain_watch_says_no_new_messages_and_exits_zero(self) -> None:
        self.pair()
        code, out, _ = self.cli("watch", "--as", "maker", "--plain", "--timeout", "0.1")
        self.assertEqual((code, out), (0, "no new messages\n"))
        code, out, _ = self.cli("watch", "--as", "maker", "--timeout", "0.1")
        self.assertEqual(code, 2)
        self.assertIn("No new messages for maker", out)
        code, _, _ = self.cli("watch", "--as", "maker", "--plain", "--timeout", "0.1", "--exit-code-on-timeout", "7")
        self.assertEqual(code, 7)


class MessageTextTest(BridgeCase):
    def test_text_given_where_a_file_goes_is_refused_with_the_way_to_send_it(self) -> None:
        self.pair()
        for text in ("Paint the door blue and the frame white.", "x" * 5000):
            code, _, err = self.cli("send", "art", "--as", "lead", "--kind", "BRIEF", text)
            self.assertEqual(code, 64)
            self.assertIn("-m", err)
        code, _, err = self.cli("send", "art", "--as", "lead", "--kind", "BRIEF", "missing.md")
        self.assertEqual(code, 64)
        self.assertIn("cannot read missing.md", err)

    def test_sending_a_message_file_sends_what_it_says_without_its_header(self) -> None:
        self.pair()
        self.cli_ok("send", "art", "--as", "lead", "--kind", "BRIEF", "-m", "Paint the door.")
        first = messages.get_message(Project(self.root), "art", "1")
        self.cli_ok("send", "art", "--as", "lead", "--kind", "BRIEF", str(first.path))
        self.assertEqual(messages.get_message(Project(self.root), "art", "2").body.strip(), "Paint the door.")
        note = self.root / "note.md"
        note.write_text("---\ntitle: Plan\n---\n\nKeep this header.\n", encoding="utf-8")
        self.cli_ok("send", "art", "--as", "lead", "--kind", "BRIEF", str(note))
        self.assertIn("title: Plan", messages.get_message(Project(self.root), "art", "3").body)


if __name__ == "__main__":
    unittest.main()
