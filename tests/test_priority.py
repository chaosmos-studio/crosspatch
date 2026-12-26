from __future__ import annotations

import json

from helpers import BridgeCase

from crosspatch import messages, wake
from crosspatch.agreement import load_agreement
from crosspatch.project import Project


class Case(BridgeCase):
    def setUp(self) -> None:
        super().setUp()
        self.pair()
        self.project = Project(self.root)

    def brief(self, text: str, *options: str) -> str:
        return self.cli_ok("send", "art", "--kind", "BRIEF", "-m", text, "--as", "lead", *options)

    def pending(self, member: str = "maker") -> list[dict]:
        return json.loads(self.cli_ok("pending", "--json", "--as", member))

    def state(self, message_id: str, member: str = "maker") -> dict:
        (row,) = json.loads(self.cli_ok("state", "art", message_id, "--json"))
        return row["recipients"][member]


class Urgent(Case):
    def test_an_urgent_message_is_listed_and_printed_before_older_ones(self) -> None:
        self.brief("old work one")
        self.brief("old work two")
        self.assertIn("Posted 0003 (BRIEF urgent)", self.brief("publish now", "--urgent"))
        rows = self.pending()
        self.assertEqual([row["id"] for row in rows], ["0003", "0001", "0002"])
        self.assertEqual(rows[0]["priority"], "urgent")
        self.assertTrue(rows[0]["state"].startswith("URGENT, unread"))
        self.assertNotIn("priority", rows[1])
        watcher = self.spawn("watch", "--as", "maker")
        printed, _ = watcher.communicate(timeout=10)
        self.assertLess(printed.index("---- 0003 URGENT BRIEF"), printed.index("---- 0001 BRIEF"))

    def test_a_plain_watch_puts_the_urgent_message_first_and_marks_it(self) -> None:
        self.brief("old work")
        self.brief("publish now", "--urgent")
        lines = self.cli_ok("watch", "--as", "maker", "--plain", "--timeout", "5").splitlines()
        self.assertTrue(lines[0].startswith("== art 0002 URGENT BRIEF from lead, "))
        self.assertEqual(lines[1], "publish now")
        self.assertTrue(lines[2].startswith("== art 0001 BRIEF from lead, "))

    def test_the_file_and_the_state_carry_the_priority(self) -> None:
        self.brief("publish now", "--urgent")
        message = messages.get_message(self.project, "art", "0001")
        self.assertTrue(message.urgent)
        self.assertIn("\npriority: urgent\n", message.path.read_text(encoding="utf-8"))
        self.assertIn("art 0001 URGENT BRIEF lead -> maker: queued", self.cli_ok("state", "art"))
        self.assertFalse(messages.parse(messages.render(messages.Message("0002", "art", "lead", "maker", "BRIEF", "now", "calm"))).urgent)

    def test_the_notice_says_urgent_and_what_it_takes_back(self) -> None:
        self.brief("move the reel")
        self.brief("do not move the reel", "--urgent", "--supersedes", "1")
        message = messages.get_message(self.project, "art", "0002")
        notice = wake.notice_for(self.project, message, "maker")
        self.assertTrue(notice.text().startswith("[crosspatch] URGENT BRIEF 0002 from lead"))
        self.assertIn("read it before you continue anything else", notice.text())
        self.assertIn("It takes back 0001: stop any work on that.", notice.text())
        self.assertTrue(notice.jumps_queue)
        calm = wake.notice_for(self.project, messages.get_message(self.project, "art", "0001"), "maker")
        self.assertTrue(calm.text().startswith("[crosspatch] New BRIEF 0001"))
        self.assertFalse(calm.jumps_queue)


class Supersede(Case):
    def test_a_superseded_message_points_at_its_replacement_and_stops_waiting(self) -> None:
        self.brief("move the reel to tonight")
        self.assertIn("superseding 0001", self.brief("keep the reel on its own slot", "--supersedes", "0001"))
        self.assertEqual([row["id"] for row in self.pending()], ["0002"])
        shown = self.cli_ok("read", "art", "0001", "--as", "maker")
        self.assertIn("SUPERSEDED by 0002. Do not act on this message. Read 0002 instead.", shown)
        self.assertIn("supersedes 0001", self.cli_ok("read", "art", "0002", "--as", "maker"))
        now = self.state("0001")
        self.assertEqual((now["state"], now["detail"]), ("superseded", "by 0002"))
        self.assertNotIn("art 0001", self.cli_ok("state", "art"))
        self.assertIn("maker (builder, codex): 0 unread, owes 1 replies", self.cli_ok("status", "art"))

    def test_a_reply_to_a_superseded_message_is_refused_with_the_pointer(self) -> None:
        self.brief("move the reel to tonight")
        self.brief("keep the reel on its own slot", "--supersedes", "1")
        code, _, err = self.cli("reply", "art", "1", "--kind", "PLAN", "-m", "I will move the reel", "--as", "maker")
        self.assertEqual(code, 65)
        self.assertIn("0001 was superseded by 0002. Read 0002 and answer that one instead.", err)
        self.assertEqual(len(messages.list_messages(self.project, "art")), 2)

    def test_a_watch_never_prints_a_message_that_was_taken_back(self) -> None:
        self.brief("move the reel to tonight")
        self.brief("keep the reel on its own slot", "--supersedes", "1")
        printed, _ = self.spawn("watch", "--as", "maker").communicate(timeout=10)
        self.assertNotIn("---- 0001", printed)
        self.assertIn("---- 0002 BRIEF", printed)

    def test_only_the_sender_or_the_human_takes_a_message_back(self) -> None:
        self.brief("move the reel")
        code, _, err = self.cli("send", "art", "--kind", "PLAN", "-m", "mine now", "--supersedes", "1", "--as", "maker")
        self.assertEqual(code, 65)
        self.assertIn("only lead or sam can take back 0001", err)
        self.cli_ok("send", "art", "--kind", "REPLY", "-m", "Leave the reel alone.", "--supersedes", "1", "--as", "sam")
        self.assertEqual(self.state("0001")["state"], "superseded")
        code, _, err = self.cli("send", "art", "--kind", "BRIEF", "-m", "again", "--supersedes", "1", "--as", "lead")
        self.assertEqual(code, 65)
        self.assertIn("already superseded by 0002", err)

    def test_a_file_that_claims_to_take_back_someone_elses_message_is_ignored(self) -> None:
        self.brief("move the reel")
        self.cli_ok("send", "art", "--kind", "PLAN", "-m", "a plan", "--as", "maker", "--no-wake")
        path = messages.get_message(self.project, "art", "0002").path
        path.write_text(path.read_text(encoding="utf-8").replace("\ncreated:", "\nsupersedes: 0001 nonsense 0009\ncreated:"), encoding="utf-8")
        listed = messages.list_messages(self.project, "art")
        self.assertEqual(listed[1].supersedes, ["0001", "0009"])
        self.assertEqual(messages.withdrawn(listed, load_agreement(self.project)), {})

    def test_a_message_that_was_already_answered_stays_done(self) -> None:
        self.brief("move the reel")
        self.cli_ok("reply", "art", "1", "--kind", "REPORT", "-m", "Moved.", "--as", "maker")
        self.brief("do not move the reel", "--supersedes", "1")
        self.assertEqual(self.state("0001")["state"], "done")
        self.assertIn("superseded", [step["state"] for step in self.state("0001")["steps"]])


class Cancel(Case):
    def test_cancel_takes_a_message_back_with_a_message_of_its_own(self) -> None:
        self.brief("move the reel")
        self.assertIn("Posted 0002, which cancels 0001", self.cli_ok("cancel", "art", "1", "--as", "lead", "-m", "Plans changed."))
        note = messages.get_message(self.project, "art", "0002")
        self.assertEqual((note.kind, note.to, note.cancels, note.body.strip()), ("BRIEF", "builder", ["0001"], "Plans changed."))
        self.assertEqual(self.state("0001")["state"], "cancelled")
        self.assertIn("CANCELLED by 0002", self.cli_ok("read", "art", "1", "--as", "maker"))
        self.assertIn("maker (builder, codex): 1 unread, owes 0 replies", self.cli_ok("status", "art"))
        self.assertEqual(self.cli("reply", "art", "1", "--kind", "PLAN", "-m", "On it", "--as", "maker")[0], 65)

    def test_cancel_is_for_the_sender(self) -> None:
        self.brief("move the reel")
        code, _, err = self.cli("cancel", "art", "1", "--as", "maker")
        self.assertEqual(code, 65)
        self.assertEqual(len(messages.list_messages(self.project, "art")), 1)


class ReadFirst(Case):
    def test_a_reply_waits_until_newer_messages_from_the_same_sender_are_read(self) -> None:
        self.brief("move the reel to tonight")
        self.brief("change: do not move the reel")
        self.brief("and send five images first", "--urgent")
        self.assertIn("lead sent you newer messages you have not read: 0002, 0003 (urgent)", self.cli_ok("read", "art", "1", "--as", "maker"))
        code, _, err = self.cli("reply", "art", "1", "--kind", "PLAN", "-m", "I will move the reel", "--as", "maker")
        self.assertEqual(code, 65)
        self.assertIn("not sent: lead sent you newer messages you have not read: 0002, 0003 (urgent)", err)
        self.assertEqual(len(messages.list_messages(self.project, "art")), 3)
        self.cli_ok("read", "art", "2", "--as", "maker")
        self.cli_ok("read", "art", "3", "--as", "maker")
        self.cli_ok("reply", "art", "1", "--kind", "PLAN", "-m", "The reel stays.", "--as", "maker")

    def test_send_with_reply_to_is_held_the_same_way(self) -> None:
        self.brief("one")
        self.brief("two")
        code, _, _ = self.cli("send", "art", "--kind", "REPORT", "-m", "done", "--reply-to", "1", "--as", "maker")
        self.assertEqual(code, 65)

    def test_messages_from_others_or_already_shown_do_not_hold_a_reply(self) -> None:
        self.cli_ok("send", "art", "--kind", "PLAN", "-m", "plan one", "--as", "maker")
        self.brief("an unrelated brief the maker has not read")
        self.cli_ok("send", "art", "--kind", "PLAN", "-m", "plan two", "--as", "maker")
        printed, _ = self.spawn("watch", "--as", "lead").communicate(timeout=10)
        self.assertIn("plan two", printed)
        self.cli_ok("reply", "art", "1", "-m", "Go ahead.", "--as", "lead")

    def test_the_human_is_never_held(self) -> None:
        self.cli_ok("send", "art", "--kind", "QUESTION", "-m", "blue or green?", "--to", "sam", "--as", "maker")
        self.cli_ok("send", "art", "--kind", "QUESTION", "-m", "matte or gloss?", "--to", "sam", "--as", "maker")
        self.cli_ok("reply", "art", "1", "-m", "Blue.", "--as", "sam")
