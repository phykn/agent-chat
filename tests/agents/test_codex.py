"""How the app calls a Codex session, and what it sees of it."""
import asyncio
import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime

import pytest
from helpers import until

from agent_chat.agents.sessions import codex, session
from agent_chat.agents.sessions.process import SENTENCE
from agent_chat.agents.sessions.session import Session
from agent_chat.chat.clock import ago
from agent_chat.chat.lines import FAILED, HALTED, NOT_COMING, PAUSED, USED_UP
from agent_chat.hub import Hub
from agent_chat.hub.calling.calls import COMES_WITHIN

THREAD = "01a2b3c4-d5e6-7123-8123-0123456789ab"
HOLD = "import fcntl, sys, time; file = open(sys.argv[1], 'w'); fcntl.lockf(file, fcntl.LOCK_EX); print('held', flush=True); time.sleep(60)"


class Codex:
    """Stands in for a Codex with one session: its log, the lock that it holds while the session is open, and a command that
    only notes how it was called."""

    def __init__(self, folder):
        self.home, self.calls = folder / "codex", folder / "calls"
        self.log = self.home / f"sessions/2026/12/25/rollout-2026-12-25T06-00-00-{THREAD}.jsonl"
        self.log.parent.mkdir(parents=True)
        self.note("session_meta", id=THREAD)
        self.lock = self.home / f"thread-writer-locks/{THREAD}.lock"
        self.lock.parent.mkdir()
        self.program = folder / "bin/codex"
        self.program.parent.mkdir()
        self.program.write_text(f'#!/bin/sh\nprintf "%s|" "$CODEX_HOME" "$@" >> "{self.calls}"\nexit $(cat "{folder}/fails" 2>/dev/null || echo 0)\n')
        self.program.chmod(0o755)
        self.process = None

    def open(self):
        self.process = subprocess.Popen([sys.executable, "-c", HOLD, self.lock], stdout=subprocess.PIPE)
        assert self.process.stdout.readline() == b"held\n"

    def close(self):
        if self.process:
            self.process.kill()
            self.process.communicate()
            self.process = None

    def note(self, kind, **what):
        """Writes a line into the log, as Codex does."""
        with open(self.log, "a") as log:
            log.write(json.dumps({"timestamp": datetime.now(UTC).isoformat(), "type": "event_msg", "payload": {"type": kind} | what}) + "\n")

    def called(self):
        calls = self.calls.read_text() if self.calls.exists() else ""
        self.calls.unlink(missing_ok=True)
        return calls


@pytest.fixture
def program(tmp_path):
    program = Codex(tmp_path)
    program.open()
    yield program
    program.close()


@pytest.fixture
def hub(store, tmp_path, program):
    """A hub with a Codex session named coder and a Claude Code named web."""
    hub = Hub({"port": 1}, store, tmp_path)
    store.add_agent("coder")
    store.set_session("coder", "codex", THREAD, json.dumps({"path": str(program.program), "home": str(program.home)}))
    store.add_agent("web")
    return hub


CALL = f"queue|--thread|{THREAD}|--message|{SENTENCE}|"


def look(hub):
    asyncio.run(hub.call_all())


def coder(hub):
    return hub.agents()[0]


def later(hub, seconds, name="coder"):
    """As if so many seconds had passed since what this agent did last."""
    turn = hub.turns[name]
    for key in ("read_at", "at", "over_at", "took_at", "posted_at", "retry_at"):
        setattr(turn, key, getattr(turn, key) - seconds)
    if turn.woken:
        turn.woken["at"] -= seconds
    hub.signs.clear()


def test_a_message_calls_an_open_session_once(hub, store, program):
    look(hub)
    assert program.called() == "" and coder(hub)["state"] == "listening"
    port = hub.post("owner", "@coder which port?")["id"]
    look(hub)
    look(hub)
    assert program.called() == f"{program.home}|{CALL}"
    # The turn that this begins reads and answers.
    program.note("task_started")
    program.note("message", role="user", content=[{"text": SENTENCE}])
    look(hub)
    assert [m["id"] for m in hub.read("coder")] == [port] and coder(hub)["state"] == "working"
    # In the middle of its work nobody calls it: Codex would only put that at the end of its queue.
    hub.post("owner", "@coder and the host?")
    look(hub)
    assert program.called() == ""
    hub.read("coder")
    assert hub.answer("coder", "8000 on localhost", port + 1)["posted"]
    program.note("task_complete", last_agent_message="I have answered.")
    look(hub)
    assert program.called() == "" and coder(hub)["state"] == "listening" and store.owed_to_owner() == {}
    assert len(store.read_messages(9)) == 3


def test_a_closed_session_gets_it_when_it_is_open_again(hub, store, program):
    program.close()
    assert coder(hub)["state"] == "away" and hub.answer("web", "@coder which port?", None)["not_listening"] == ["coder"]
    look(hub)
    assert program.called() == ""
    program.open()
    look(hub)
    assert program.called() and coder(hub)["state"] == "listening"
    # Closed before it has read that, whoever waits hears so.
    hub.read("coder")
    program.close()
    hub.tell_who_waits()
    assert store.read_messages(1)[0]["text"] == NOT_COMING.format("coder")


def test_an_older_codex_without_locks_is_known_by_its_process(hub, store, program):
    program.lock.unlink()
    program.lock.parent.rmdir()
    assert coder(hub)["state"] == "away"
    store.set_process("coder", os.getpid())
    assert coder(hub)["state"] == "listening"


def test_what_a_codex_says_only_in_its_window_comes_into_the_chat(hub, store, program):
    port = hub.post("owner", "@coder which port?")["id"]
    look(hub)
    program.note("task_started")
    program.note("message", role="user", content=[{"text": SENTENCE}])
    hub.read("coder")
    program.note("task_complete", last_agent_message="It is 8000.")
    look(hub)
    said = store.read_messages(1)[0]
    assert (said["sender"], said["text"], said["reply_to"]) == ("coder", "It is 8000.", port)
    # What it says in a turn that the owner began there stays there.
    program.note("task_started")
    program.note("message", role="user", content=[{"text": "tidy up"}])
    hub.post("owner", "@coder and the host?")
    hub.read("coder")
    program.note("task_complete", last_agent_message="Tidied up.")
    look(hub)
    assert store.read_messages(1)[0]["text"] == "@coder and the host?"


def test_after_the_owner_stopped_it_a_codex_is_not_called(hub, store, program):
    program.called()
    asked = hub.post("web", "@coder which port?")["id"]
    look(hub)
    program.note("task_started")
    hub.read("coder")
    program.note("turn_aborted", reason="interrupted")
    look(hub)
    program.called()
    note = store.read_messages(1)[0]
    assert (note["text"], note["reply_to"]) == (HALTED.format("coder"), asked)
    assert (coder(hub)["state"], coder(hub)["note"]) == ("away", PAUSED)
    # What came to its queue now would wait there until the owner writes in that window.
    hub.post("web", "@coder hello?")
    look(hub)
    assert program.called() == ""
    program.note("task_started")
    program.note("task_complete")
    look(hub)
    assert program.called() and coder(hub)["state"] == "listening"


@pytest.mark.parametrize("error, note", [("usage_limit_exceeded", USED_UP), ("server_overloaded", FAILED)])
def test_a_codex_that_cannot_work_is_tried_again_later(hub, store, program, error, note):
    hub.post("web", "@coder which port?")
    look(hub)
    program.note("task_started")
    program.note("task_complete", last_agent_message=None, error={"message": "no", "codex_error_info": error})
    look(hub)
    program.called()
    assert (coder(hub)["state"], coder(hub)["note"]) == ("away", note) and len(store.read_messages(9)) == 1
    later(hub, 601)
    look(hub)
    assert program.called()
    later(hub, 601)
    look(hub)
    assert program.called() == ""
    later(hub, 3000)
    look(hub)
    assert program.called()
    # Its next turn works, so all is well again.
    program.note("task_started")
    program.note("task_complete", last_agent_message="Hello")
    look(hub)
    assert program.called() and coder(hub)["state"] == "listening"


def test_a_codex_that_waits_for_a_yes(hub, program):
    hub.post("owner", "@coder build it")
    program.note("task_started")
    look(hub)
    hub.read("coder")
    assert coder(hub)["asked"] is None
    program.note("function_call", call_id="c1", arguments=json.dumps({"cmd": "rm x", "sandbox_permissions": "require_escalated"}))
    look(hub)
    assert coder(hub)["asked"]
    program.note("function_call_output", call_id="c1", output="done")
    look(hub)
    assert coder(hub)["asked"] is None


def test_a_call_that_does_not_get_through(hub, store, program, tmp_path, monkeypatch):
    (tmp_path / "fails").write_text("1")
    hub.post("web", "@coder which port?")
    for _ in range(3):
        look(hub)
        assert program.called()
        look(hub)
        # Not every second.
        assert program.called() == ""
        later(hub, 600)
    assert coder(hub)["state"] == "away"
    # The Codex that the session came with is gone after an update, and there is no other.
    program.program.unlink()
    monkeypatch.setattr(codex, "PLACES", ())
    monkeypatch.setenv("PATH", str(tmp_path))
    assert not asyncio.run(hub.codex.wake(store.row("coder")))
    program.program.with_name("codex").write_text("#!/bin/sh\nexit 0\n")
    program.program.with_name("codex").chmod(0o755)
    monkeypatch.setattr(codex, "PLACES", (str(tmp_path / "bin"),))
    assert asyncio.run(hub.codex.wake(store.row("coder")))


def test_the_log_of_a_session_that_is_long_at_work(hub, program, monkeypatch):
    # The start of its turn stands further up than one look reads.
    monkeypatch.setattr(codex, "TAIL", 2000)
    program.note("task_started")
    for _ in range(50):
        program.note("agent_message", message="x" * 100)
    log = hub.codex.log(hub.store.row("coder"))
    assert log.news() == [] and log.runs
    # A line that is still being written is read once it is whole.
    with open(program.log, "a") as file:
        file.write('{"type": "event_msg", "payload": {"type": "task_')
        file.flush()
        assert log.news() == [] and log.runs
        file.write('complete", "last_agent_message": "done"}}\n')
    assert log.news() == [{"said": "done", "called": False, "error": None}] and not log.runs
    assert log.news() is None
    # What an earlier hub has seen is over.
    fresh = codex.Log(program.home, THREAD)
    assert fresh.news() == [] and not fresh.runs


def test_a_codex_session_joins(store, start_hub, program, tmp_path, monkeypatch, capsys):
    start_hub()
    monkeypatch.setenv("CODEX_THREAD_ID", THREAD)
    monkeypatch.setenv("CODEX_HOME", str(program.home))
    monkeypatch.setattr(session, "host", lambda: ("codex", os.getpid(), str(program.program)))
    me = Session(tmp_path)
    me.join("coder")
    out = capsys.readouterr().out
    assert "When a message comes for you, the app calls you here" in out and session.DEAF not in out
    row = store.row("coder")
    assert (row["kind"], row["session"]) == ("codex", THREAD) and json.loads(row["program"]) == {"path": str(program.program), "home": str(program.home)}
    # Codex has one process for many sessions, so one of them does not go on for another.
    Session(tmp_path, "codex", "another").join("second")
    assert store.row("second")["pid"] == row["pid"] and store.has_agent("coder")
    with pytest.raises(ValueError, match="has not joined the chat"):
        Session(tmp_path, "codex", "third").show_inbox()
    # Opened in another Codex since, in the terminal say, it is called there.
    monkeypatch.setattr(session, "host", lambda: ("codex", os.getppid(), "/other/codex"))
    me.show_inbox()
    assert json.loads(store.row("coder")["program"])["path"] == "/other/codex" and store.pid("coder") == os.getppid()
    capsys.readouterr()
    me.wait()
    assert capsys.readouterr().out == "Codex needs no wait: the app calls this session by itself.\n"
    me.leave()
    assert next(a for a in store.list_agents() if a["name"] == "coder")["left"]


def test_a_command_knows_its_program(monkeypatch, tmp_path):
    with pytest.raises(ValueError, match="Run this from a Claude Code or Codex session"):
        Session(tmp_path)
    monkeypatch.setenv("CODEX_THREAD_ID", THREAD)
    assert (Session(tmp_path).kind, Session(tmp_path).sid) == ("codex", THREAD)
    # One of the two has started the other: the nearer one counts.
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s1")
    for kind, sid in (("claude", "s1"), ("codex", THREAD)):
        monkeypatch.setattr(session, "host", lambda kind=kind: (kind, 1, kind))
        assert (Session(tmp_path).kind, Session(tmp_path).sid) == (kind, sid)


def test_a_codex_at_work_on_something_else_is_not_said_to_stay_away(hub, store, program):
    hub.post("web", "@coder which port?")
    look(hub)
    later(hub, 200)
    # It has not come, but its log goes on.
    assert COMES_WITHIN < 200 and coder(hub)["state"] == "listening"
    os.utime(program.log, (time.time() - 400,) * 2)
    hub.signs.clear()
    assert coder(hub)["state"] == "away" and "Look at its window" in coder(hub)["note"]
    store.db.execute("update requests set read_at = ?", (ago(minutes=9),))
    hub.tell_who_waits()
    assert store.read_messages(1)[0]["text"] == NOT_COMING.format("coder")


def test_a_hub_calls_as_soon_as_it_runs(store, start_hub, program):
    store.add_agent("coder")
    store.set_session("coder", "codex", THREAD, json.dumps({"path": str(program.program), "home": str(program.home)}))
    store.add_message("owner", "@coder look")
    # Also one that was started by hand, without the app.
    start_hub()
    assert until(program.called) == f"{program.home}|{CALL}"
