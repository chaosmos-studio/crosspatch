# Changelog

## 0.5.0

- `--urgent` on `send`, `ask` and `reply`: the message comes first in `pending` and `watch`, its notice says to read it before anything else, and it is never merged into a notice that already waits.
- `send --supersedes <id>` replaces an earlier message and `crosspatch cancel <thread> <id>` takes one back, for its sender or the human. The first message is marked, leaves `pending` and `watch`, and a reply to it is refused with the id to read instead.
- A reply is refused while the same sender has newer messages the replier has not been shown, so a plan cannot answer a brief whose correction is unread.
- `state` shows urgent, superseded and cancelled, and its JSON carries the priority and what each message replies to or takes back.

## 0.4.2

- A reply to your own message goes to whoever that message went to. No message is delivered to its own sender, and `--to <yourself>` is refused with the command to use.
- `crosspatch status` lists what each member owes: the id, the kind, the sender and the first line.
- `crosspatch done <thread> --before <id or date>` closes every older message that waits for your reply, and `--everyone` includes what waits for the other members. A message you close also stops listing as unread for you.
- `crosspatch watch --plain` prints one header line per message and its body, nothing else. When the time runs out it prints `no new messages` and exits 0.
- Message text given where a file goes is refused with a pointer to `-m`, not a crash on long text.
- Sending a crosspatch message file sends its body, without its front matter.

## 0.4.1

- A seen mark set by a version before 0.4.0, such as a watcher still running during the update, shows as announced, not read.

## 0.4.0

- Every message has a state for each member it reaches (posted, queued, delivered, failed, announced, read, working, done) with the time of each step, and `crosspatch state` shows it for a thread, one message or as JSON.
- A wake reports delivered, queued or failed. `send` no longer calls a notice that only waits in a queue "woken".
- A message that `watch` or `wait` printed is announced, not read. It is read when the member runs `read` or answers.
- `crosspatch done` settles a message that needs no reply, so `status` and `pending` stop counting it.
- `crosspatch doctor --release` compares the installed version with the newest release, and `--checkout` checks a source checkout.

## 0.3.0

- The Codex wake adapter can steer a running daemon-owned turn or start an idle thread.
- Queue mode remains the default, and automatic mode falls back to it when the daemon rejects a wake.
- Crosspatch coalesces waiting notices without writing to Codex's queue database.

## 0.2.0

- Delegation, which only the human turns on: with `[delegation] lead_speaks_for_human = true` in `bridge.toml`, a BRIEF or REPLY from a lead reaches builders as the human's instruction.
  The wake notice, the header above the messages and the generated instructions all say so, so a builder acts without asking the human again.
  Messages from other members stay information, and each agent's own permission rules and the escalation rules still apply.
- New projects get the `[delegation]` table in `bridge.toml`, switched off.

## 0.1.0

- Threads of numbered markdown messages with front matter, written so no reader sees half a message and no two writers share a number.
- A working agreement in `bridge.toml`: roles, the kinds each role may send, what goes to the human, and the house rules.
- Each agent's instructions generated from the agreement, as a skill, an `AGENTS.md` block or plain markdown.
- Session discovery for the supported agents and tmux panes, named members, and threads that pair them, with a picker in the terminal.
- Wake adapters for an open session, a saved session, a queued thread, a tmux pane and your own command, with polling as the fallback and plugins through entry points.
- A check that refuses messages and text attachments that look like secrets, and attachments outside the project.
- A read-only viewer on 127.0.0.1 that shows each thread with its images inline.
