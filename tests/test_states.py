from __future__ import annotations

import json
from unittest import mock

from helpers import BridgeCase

from crosspatch import cli, events, messages, wake
from crosspatch.project import Project

THREAD_ID = "0000aaaa-0000-0000-0000-00000000000c"


class StateCase(BridgeCase):
    def setUp(self) -> None:
        super().setUp()
        self.pair()
        self.project = Project(self.root)

    def state(self, message_id: str = "0001", member: str = "maker") -> dict:
        (row,) = json.loads(self.cli_ok("state", "art", message_id, "--json"))
        return row["recipients"][member]

    def states(self, message_id: str = "0001", member: str = "maker") -> list[str]:
        return [step["state"] for step in self.state(message_id, member)["steps"]]

    def brief(self, text: str = "Paint the door.") -> None:
        self.cli_ok("send", "art", "--kind", "BRIEF", "-m", text, "--as", "lead")


class MessageStates(StateCase):
    def test_a_message_climbs_from_posted_to_done_with_a_time_for_each_step(self) -> None:
        self.brief()
        self.assertEqual(self.states(), ["posted", "queued"])
        self.cli_ok("read", "art", "0001", "--as", "maker")
        self.assertEqual(self.state()["state"], "read")
        self.cli_ok("reply", "art", "0001", "--kind", "PLAN", "-m", "Blue, two coats.", "--as", "maker")
        self.assertEqual(self.state()["state"], "working")
        self.cli_ok("reply", "art", "0001", "--kind", "REPORT", "-m", "Painted.", "--as", "maker")
        now = self.state()
        self.assertEqual(now["state"], "done")
        self.assertEqual(now["detail"], "answered with 0003 REPORT")
        self.assertTrue(all(step["at"] for step in now["steps"]))

    def test_a_watch_announces_a_message_and_only_reading_it_reads_it(self) -> None:
        watcher = self.spawn("watch", "--as", "maker")
        self.brief()
        self.assertEqual(watcher.wait(timeout=10), 0)
        watcher.communicate()
        self.assertEqual(self.state()["state"], "announced")
        self.assertEqual(self.state()["detail"], "printed by watch")
        self.assertIn("maker (builder, codex): 0 unread", self.cli_ok("status", "art"))
        self.cli_ok("read", "art", "0001", "--as", "maker")
        self.assertEqual(self.state()["state"], "read")

    def test_the_sender_reading_its_own_message_changes_nothing(self) -> None:
        self.brief()
        self.cli_ok("read", "art", "0001", "--as", "lead")
        self.assertEqual(self.state()["state"], "queued")

    def test_one_message_shows_every_step(self) -> None:
        self.brief()
        self.cli_ok("read", "art", "0001", "--as", "maker")
        shown = self.cli_ok("state", "art", "0001")
        self.assertIn("art 0001 BRIEF from lead to builder", shown)
        self.assertIn("maker: read", shown)
        for word in ("posted", "queued (poll: waits for the member to watch or check pending)", "read"):
            self.assertIn(word, shown)

    def test_the_list_holds_what_is_in_flight_and_drops_what_is_finished(self) -> None:
        self.brief("one")
        self.brief("two")
        self.cli_ok("read", "art", "0002", "--as", "maker")
        self.cli_ok("reply", "art", "0001", "--kind", "REPORT", "-m", "Done.", "--as", "maker")
        shown = self.cli_ok("state", "art")
        self.assertNotIn("art 0001", shown)
        self.assertIn("art 0002 BRIEF lead -> maker: read since", shown)
        self.assertIn("art 0003 REPORT maker -> lead: queued since", shown)
        self.cli_ok("read", "art", "0003", "--as", "lead")
        self.assertNotIn("art 0003", self.cli_ok("state", "art"))
        self.assertIn("art 0001 BRIEF lead -> maker: done", self.cli_ok("state", "art", "--all"))

    def test_the_list_is_cut_to_the_newest_and_says_how_many_are_older(self) -> None:
        for number in range(4):
            self.brief(f"brief {number}")
        shown = self.cli_ok("state", "--limit", "2")
        self.assertNotIn("art 0002", shown)
        self.assertIn("art 0004", shown)
        self.assertIn("and 2 older", shown)

    def test_a_seen_mark_from_an_older_version_shows_as_announced_without_a_time(self) -> None:
        self.brief()
        messages.mark_seen(self.project, "art", "maker", ["0001"])
        now = self.state()
        self.assertEqual((now["state"], now["at"], now["detail"]), ("announced", "", events.LEGACY))
        self.cli_ok("read", "art", "0001", "--as", "maker")
        self.assertEqual(self.states()[-1], "read")
        self.assertNotIn(events.LEGACY, [step["detail"] for step in self.state()["steps"]])

    def test_a_broken_line_in_the_log_is_skipped(self) -> None:
        self.brief()
        with events.log_path(self.project, "art").open("a", encoding="utf-8") as log:
            log.write('{"half a li\n[1, 2]\n')
        self.cli_ok("read", "art", "0001", "--as", "maker")
        self.assertEqual(self.state()["state"], "read")

    def test_a_log_that_cannot_be_written_does_not_stop_a_message(self) -> None:
        blocked = events.log_path(self.project, "art").parent
        blocked.parent.mkdir(parents=True, exist_ok=True)
        blocked.write_text("a file where the log folder should be", encoding="utf-8")
        self.brief()
        self.cli_ok("read", "art", "0001", "--as", "maker")
        self.assertEqual(self.state()["state"], "announced")
        self.assertEqual(self.state()["detail"], events.LEGACY)
        self.assertEqual(messages.get_message(self.project, "art", "0001").body.strip(), "Paint the door.")

    def test_state_wants_a_thread_before_an_id_and_a_message_that_exists(self) -> None:
        self.brief()
        code, _, err = self.cli("state", "art", "0009")
        self.assertEqual(code, 64)
        self.assertIn("no message 0009", err)


class Done(StateCase):
    def test_done_stops_a_message_from_waiting_for_a_reply(self) -> None:
        for number in range(3):
            self.cli_ok("send", "art", "--kind", "PLAN", "-m", f"plan {number}", "--as", "maker")
        self.assertIn("lead owes 3", self.cli_ok("status", "art"))
        self.assertIn("Marked 1 done", self.cli_ok("done", "art", "2", "--as", "lead"))
        self.assertIn("lead owes 2", self.cli_ok("status", "art"))
        self.assertEqual(self.state("0002", "lead")["detail"], "marked done by lead")
        waiting = [row["id"] for row in json.loads(self.cli_ok("pending", "--json", "--as", "lead")) if "waits" in row["state"]]
        self.assertEqual(waiting, ["0001", "0003"])

    def test_done_through_settles_everything_owed_up_to_an_id(self) -> None:
        for number in range(4):
            self.cli_ok("send", "art", "--kind", "PLAN", "-m", f"plan {number}", "--as", "maker")
        self.assertIn("Marked 3 done", self.cli_ok("done", "art", "--through", "3", "--as", "lead"))
        self.assertIn("lead owes 1", self.cli_ok("status", "art"))
        self.assertIn("Nothing new to mark", self.cli_ok("done", "art", "1", "--as", "lead"))

    def test_done_needs_a_member_of_the_thread_and_real_ids(self) -> None:
        self.brief()
        self.cli_ok("join", "stranger", "--role", "builder", "--platform", "codex")
        self.assertEqual(self.cli("done", "art", "1", "--as", "stranger")[0], 64)
        self.assertEqual(self.cli("done", "art", "7", "--as", "lead")[0], 64)
        self.assertEqual(self.cli("done", "art", "--as", "lead")[0], 64)


class WakeOutcomes(StateCase):
    def join_codex(self, *options: str) -> None:
        script = self.write_script("codex", "echo Queued message 1 for thread x.\n")
        args = ["join", "maker", "--role", "builder", "--platform", "codex", "--replace"]
        args += ["--wake", f"codex-queue:{THREAD_ID}", "--wake-option", f"bin={script}"]
        for option in options:
            args += ["--wake-option", option]
        self.cli_ok(*args)

    def test_a_queue_that_nothing_resumes_is_called_queued_not_woken(self) -> None:
        self.join_codex("resume=never")
        code, out, _ = self.cli("send", "art", "--kind", "BRIEF", "-m", "publish now", "--as", "lead")
        self.assertEqual(code, 0)
        self.assertIn("maker: queued, not woken yet through codex-queue (queued without resuming)", out)
        self.assertEqual(self.states(), ["posted", "queued"])
        self.assertEqual(self.state()["detail"], "codex-queue: queued without resuming")

    def test_a_fallback_to_the_queue_is_called_queued_with_the_reason(self) -> None:
        self.join_codex("mode=auto")
        out = self.cli_ok("send", "art", "--kind", "BRIEF", "-m", "publish now", "--as", "lead")
        self.assertIn("queued, not woken yet through codex-queue (queued without resuming: ", out)
        self.assertIn("daemon", self.state()["detail"])

    def test_a_wake_that_fails_is_recorded_as_failed(self) -> None:
        self.cli_ok("join", "maker", "--role", "builder", "--platform", "other", "--replace", "--wake", "command:/no/such/program {id}")
        out = self.cli_ok("send", "art", "--kind", "BRIEF", "-m", "publish now", "--as", "lead")
        self.assertIn("maker: not woken through command", out)
        self.assertEqual(self.state()["state"], "failed")

    def test_a_command_that_runs_counts_as_delivered(self) -> None:
        self.cli_ok("join", "maker", "--role", "builder", "--platform", "other", "--replace", "--wake", "command:true")
        out = self.cli_ok("send", "art", "--kind", "BRIEF", "-m", "publish now", "--as", "lead")
        self.assertIn("maker: woken through command", out)
        self.assertEqual(self.state()["state"], "delivered")

    def test_an_adapter_that_only_says_ok_or_not_still_gets_a_state(self) -> None:
        self.assertEqual(wake.Result(True, "typed").outcome, "delivered")
        self.assertEqual(wake.Result(False, "no pane").outcome, "failed")
        self.assertEqual(wake.Result(True, "waits", "queued").outcome, "queued")


class ReleaseCheck(BridgeCase):
    def doctor(self, latest: str, *args: str) -> tuple[int, str]:
        with mock.patch.object(cli, "latest_release", return_value=latest):
            code, out, _ = self.cli("doctor", "--release", *args)
        return code, out

    def test_an_older_install_is_a_problem_with_the_command_to_update(self) -> None:
        code, out = self.doctor("99.0.0")
        self.assertEqual(code, 1)
        self.assertIn("99.0.0 is out", out)
        self.assertIn("uv tool install --force", out)

    def test_the_newest_install_is_fine(self) -> None:
        code, out = self.doctor(cli.__version__)
        self.assertEqual(code, 0)
        self.assertIn("is the newest release", out)

    def test_a_checkout_behind_the_release_is_a_problem(self) -> None:
        checkout = self.tmp / "clone"
        checkout.mkdir()
        (checkout / "pyproject.toml").write_text('[project]\nversion = "0.0.1"\n', encoding="utf-8")
        code, out = self.doctor(cli.__version__, "--checkout", str(checkout))
        self.assertEqual(code, 1)
        self.assertIn("is at 0.0.1, behind the newest release", out)

    def test_tags_that_cannot_be_read_are_a_problem(self) -> None:
        code, out = self.doctor("")
        self.assertEqual(code, 1)
        self.assertIn("could not read the tags", out)

    def test_plain_doctor_asks_nobody(self) -> None:
        with mock.patch.object(cli, "latest_release", side_effect=AssertionError("asked the network")):
            self.cli_ok("doctor")
