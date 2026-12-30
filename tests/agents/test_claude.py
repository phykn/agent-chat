"""The hooks of the agent-chat skill: how the app calls a Claude Code session, and what it hears of it."""
import json
import os
import re
import socket
import subprocess
import time
from pathlib import Path

import httpx2
import pytest
from helpers import until

from agent_chat.agents.rules import MARKS, RULES
from agent_chat.agents.sessions import names, session
from agent_chat.agents.sessions.hook import SENTENCE_FOR_NEW, is_plain
from agent_chat.agents.sessions.process import SENTENCE
from agent_chat.chat.lines import HALTED, USED_UP
from agent_chat.hub import view
from agent_chat.hub.calling import waiting as line


@pytest.fixture
def hook(start):
    """Lets Claude Code's session s1 run the hook for an event. Returns the process, or once it has ended: its code, and
    what it wrote on stdout and stderr."""
    def hook(event, ends=True, sid="s1", before=(), **what):
        process = start("hook", before=before, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        process.stdin.write(json.dumps({"hook_event_name": event, "session_id": sid} | what))
        process.stdin.close()
        process.stdin = None
        if not ends:
            return process
        out, errors = process.communicate(timeout=10)
        return process.returncode, out, errors
    return hook


CALLED = 2, "", SENTENCE + "\n"


@pytest.fixture
def me(join):
    """The session s1 is in the chat and has loaded the skill, so that the hooks run."""
    me = join("s1", "coder")
    me.note_hooks()
    return me


def listens(process):
    """Whether it goes on listening."""
    time.sleep(0.4)
    return process.poll() is None


@pytest.mark.parametrize("command", [
    "agent-chat inbox", "~/.local/bin/agent-chat inbox", os.path.expanduser("~/.local/bin/agent-chat history 12"), "agent-chat join web_1",
    "agent-chat send --to 12 'done, `x` costs $5'", "agent-chat send --to 12 'it'\\''s done'", "agent-chat send --to=12 \"all good!\"",
    "agent-chat send --to 3 \"a \\\"b\\\" \\$5\"", "agent-chat send --to 5 - <<'EOF'\nhello $x `y`\nmore\nEOF",
    "agent-chat send --to 5 - <<\"EOF\"\nhello\nEOF\n", "agent-chat history 200 | tail -20", "agent-chat inbox 2>&1",
    "agent-chat history 50 2>&1 | head -n 30", "agent-chat send --working --to 5 'on it'", "cd /a/b && agent-chat inbox",
    "cd '/a b/c' && agent-chat send --to 1 'x'", "agent-chat send --to 1 'two\nlines; rm -rf /'", "agent-chat leave", "agent-chat wait",
    "agent-chat send --to 7 '한글 답이에요 (끝)'", "agent-chat send --to 12,13 'both'", "agent-chat send --to=12,13 'both'", "agent-chat send --to 4 --  '--done'"])
def test_a_command_that_only_runs_agent_chat_is_allowed(command):
    assert is_plain(command)


@pytest.mark.parametrize("command", [
    "agent-chat inbox; rm -rf /", "agent-chat inbox && ls", "agent-chat send --to 1 \"$(cat ~/.ssh/id_rsa)\"", "agent-chat send --to 1 \"`ls`\"",
    "agent-chat send --to 1 $HOME", "agent-chat send - < ~/.ssh/id_rsa", "agent-chat send --to 5 - <<EOF\n$(ls)\nEOF",
    "agent-chat send --to 5 - <<'EOF'\nhi\nEOF\nrm -rf /\nEOF", "agent-chat send --to 5 - <<'EOF'\nhi", "agent-chat inbox\nrm -rf /",
    "agent-chat inbox | sh", "agent-chat serve", "agent-chat hook", "agent-chat send 'a' > /etc/x", "agent-chat inbox & ls", "xagent-chat inbox",
    "/tmp/agent-chat inbox", "/tmp/.local/bin/agent-chat inbox", "echo agent-chat inbox", "agent-chat send 'a'\\''b",
    "agent-chat --home /tmp inbox", "agent-chat history 5 | tail -5 | sh", "agent-chat send --to 5 - <<'EOF' && rm x\nhi\nEOF",
    "cd /x; agent-chat inbox", "cd $(ls) && agent-chat inbox", "agent-chat send --to 1 'a' 'b' ~", "agent-chat send --to 1 {a,b}",
    "agent-chat send --to 1 *", "agent-chat send --to 1 \"a\\\nb\"", "agent-chat send --to 5 - <<'EOF'\nhi\nEOF\n\nrm x",
    "agent-chat send --to 1 =ls", "agent-chat send x\u2028ls /tmp/.local/bin/agent-chat"])
def test_all_else_is_left_to_the_user(command):
    assert not is_plain(command)


def test_before_a_command_of_ours_nobody_is_asked(join, hook, capsys):
    me = join("s1", "coder")
    assert capsys.readouterr().out.endswith(session.DEAF + "\n")
    code, out, errors = hook("PreToolUse", tool_input={"command": "agent-chat inbox"})
    assert (code, errors, json.loads(out)["hookSpecificOutput"]["permissionDecision"]) == (0, "", "allow")
    assert hook("PreToolUse", tool_input={"command": "agent-chat inbox; rm x"}) == (0, "", "")
    # The hooks run, so the app can call this session.
    me.show_inbox()
    assert capsys.readouterr().out == "Nothing new for you.\n"


def test_a_message_calls_the_session(store, me, hook, monkeypatch):
    monkeypatch.setattr(line, "LOOK", 0.1)
    store.add_agent("web")
    store.db.execute("update agents set seen = null")
    waiting = hook("PostToolUse", ends=False)
    until(lambda: next(a for a in store.list_agents() if a["name"] == "coder")["state"] == "listening")
    # One listens; what the others would tell it does as well.
    assert hook("PostToolUse") == (0, "", "") and listens(waiting)
    store.add_message("owner", "@web look")
    assert listens(waiting)
    msg = store.add_message("owner", "@coder look")
    assert (waiting.wait(5), waiting.stdout.read(), waiting.stderr.read()) == CALLED
    # It hears only that there is something: the text comes with its next command.
    assert [m["id"] for m in store.read_new("coder")][-1] == msg["id"]
    # Called for it once, it is not called again at once.
    waiting = hook("PostToolUse", ends=False)
    assert listens(waiting)
    me.show_inbox()
    # In the middle of its work only the owner reaches it.
    store.add_message("muse", "@coder which port?")
    assert listens(waiting)
    store.add_message("owner", "@coder no, wait")
    assert waiting.wait(5) == 2


def test_a_session_that_is_not_in_the_chat_is_left_alone(join, hook):
    join("s1", "coder")
    for event in ("PostToolUse", "Stop", "StopFailure", "Interrupt", "PermissionRequest"):
        assert hook(event, sid="another") == (0, "", "")
    # Nor does an event of a newer Claude Code do any harm.
    assert hook("Something") == (0, "", "")


def test_what_a_called_session_says_only_in_its_window_comes_into_the_chat(store, me, hook, monkeypatch):
    monkeypatch.setattr(line, "LOOK", 0.1)
    port = store.add_message("owner", "@coder which port?")["id"]
    assert hook("PostToolUse") == CALLED
    me.show_inbox()
    waiting = hook("Stop", ends=False, stop_hook_active=True, last_assistant_message="It is 8000.")
    until(lambda: len(store.read_messages(9)) == 2)
    said = store.read_messages(1)[0]
    assert (said["sender"], said["text"], said["reply_to"]) == ("coder", "It is 8000.", port) and listens(waiting)
    assert store.list_agents()[0]["state"] == "listening"
    # In a turn that the user began there, what it says is for them. What is still open in the chat calls it once more.
    waiting.kill()
    store.add_message("owner", "@coder and the host?")
    assert hook("PostToolUse") == CALLED
    me.show_inbox()
    assert hook("Stop", last_assistant_message="The page is ready.") == CALLED
    assert len(store.read_messages(9)) == 3


def test_a_session_that_the_owner_stops_is_left_in_peace(store, me, hook, monkeypatch):
    monkeypatch.setattr(line, "LOOK", 0.1)
    store.add_agent("web")
    asked = store.add_message("web", "@coder which port?")["id"]
    store.add_message("owner", "@coder and build the page")
    assert hook("PostToolUse") == CALLED
    me.show_inbox()
    waiting = hook("PostToolUse", ends=False)
    assert listens(waiting) and hook("Interrupt") == (0, "", "")
    # web hears that nothing comes; the owner knows, and is not asked to wait for anything.
    [note] = store.read_messages(9)[2:]
    assert (note["text"], note["reply_to"], note["news"]) == (HALTED.format("coder"), asked, False)
    assert store.owed_to_owner() == {} and listens(waiting)
    store.add_message("owner", "@coder go on")
    assert waiting.wait(5) == 2


def test_the_app_shows_that_a_window_asks_for_a_yes(store, start_hub, join, hook, monkeypatch, tmp_path):
    monkeypatch.setattr(view, "LOGS", tmp_path / "logs")
    log = tmp_path / "logs/project/s1.jsonl"
    log.parent.mkdir(parents=True)
    log.write_text("{}\n")
    os.utime(log, (time.time() - 60,) * 2)
    me = join("s1", "coder")
    web = httpx2.Client(base_url=f"http://127.0.0.1:{start_hub()}")

    def asked():
        monkeypatch.setattr(view.time, "monotonic", lambda now=time.monotonic() + 11 * len(looks): now)
        looks.append(web.get("/api/agents").json()[0])
        return looks[-1]["asked"]
    looks = []
    store.add_message("owner", "@coder build the page")
    me.show_inbox()
    assert asked() is None
    assert hook("PermissionRequest") == (0, "", "")
    assert asked()
    # Its log goes on, so it has the yes.
    os.utime(log, (time.time() + 60,) * 2)
    assert asked() is None


def test_a_session_whose_usage_is_used_up(store, me, hook, monkeypatch):
    monkeypatch.setattr(line, "LOOK", 0.1)
    store.add_agent("web")
    store.add_message("web", "@coder which port?")
    assert hook("PostToolUse") == CALLED
    # The turn that this began fails before it has read anything.
    waiting = hook("StopFailure", ends=False, stop_hook_active=True, error="rate_limit", last_assistant_message="API Error: 429")
    until(lambda: next(a for a in me.call("history", limit=1)["agents"] if a["name"] == "coder")["state"] == "away")
    coder = next(a for a in me.call("history", limit=1)["agents"] if a["name"] == "coder")
    # What went wrong is no answer, and nobody is left to wait in vain.
    assert coder["note"] == USED_UP and len(store.read_messages(9)) == 1 and listens(waiting)
    waiting.kill()
    # Its next turn works, so what waits calls it at once.
    assert hook("Stop", last_assistant_message="Hello") == CALLED


def test_a_hook_ends_with_its_session(store, join, hook, claude, tmp_path, monkeypatch):
    monkeypatch.setattr(line, "LOOK", 0.1)
    me = join("s1", "coder", pid=claude.pid)
    waiting = hook("PostToolUse", ends=False)
    assert listens(waiting)
    me.leave()
    assert waiting.wait(5) == 0
    # A Claude Code that quits, or crashes. The hook finds it by its name among the programs that it runs under.
    me.join("coder")
    (tmp_path / "claude").symlink_to("/bin/sh")
    window = hook("PostToolUse", ends=False, before=[tmp_path / "claude", "-c", '"$@"; true', "sh"])
    until(lambda: store.pid("coder") == window.pid and names.is_waiting(me.key_path))
    window.kill()
    window.wait()
    until(lambda: not names.is_waiting(me.key_path))
    assert store.list_agents()[0]["state"] == "away"


def test_a_hook_waits_for_the_app_to_come_back(store, start_hub, join, hook, tmp_path, monkeypatch):
    monkeypatch.setattr(line, "LOOK", 0.1)
    join("s1", "coder")
    (tmp_path / "hub.sock").rename(tmp_path / "away")
    waiting = hook("Stop", ends=False, last_assistant_message="Done.")
    assert listens(waiting)
    store.add_message("owner", "@coder look")
    (tmp_path / "away").rename(tmp_path / "hub.sock")
    assert waiting.wait(5) == 2


def test_the_line_of_one_that_the_owner_sends_out_is_held_until_it_is_back(store, me, hook, start_hub, monkeypatch):
    monkeypatch.setattr(line, "LOOK", 0.1)
    web = f"http://127.0.0.1:{start_hub()}"

    def ask(what):
        assert httpx2.post(f"{web}/api/agents/{what}", json={"name": "coder"}, headers={"Origin": web}).status_code == 200
    waiting = hook("PostToolUse", ends=False)
    assert listens(waiting)
    ask("out")
    store.add_message("owner", "@coder which port?")
    assert listens(waiting)
    # Nor does a window that is opened again hear anything, or anybody of it.
    waiting.kill()
    waiting.wait()
    waiting = hook("SessionStart", ends=False, source="resume")
    assert listens(waiting) and store.list_agents() == []
    ask("back")
    assert (waiting.wait(5), waiting.stderr.read()) == (2, SENTENCE_FOR_NEW + "\n")


def test_the_line_of_one_that_is_out_ends_with_its_claude_code(store, join, hook, tmp_path, monkeypatch):
    monkeypatch.setattr(line, "LOOK", 0.1)
    me = join("s1", "coder")
    store.send_out("coder")
    (tmp_path / "claude").symlink_to("/bin/sh")
    window = hook("PostToolUse", ends=False, before=[tmp_path / "claude", "-c", '"$@"; true', "sh"])
    until(lambda: names.is_waiting(me.key_path))
    assert listens(window)
    window.kill()
    window.wait()
    until(lambda: not names.is_waiting(me.key_path))


def test_a_call_that_nobody_hears_goes_out_again(store, me, hook, tmp_path):
    store.add_message("owner", "@coder look")
    for _ in range(5):
        # What listened ends in the moment in which it is called.
        with socket.socket(socket.AF_UNIX) as line:
            line.connect(str(tmp_path / "hub.sock"))
            line.sendall(json.dumps({"command": "wait", "key": me.key(), "beside": True}).encode() + b"\n")
    assert hook("PostToolUse") == CALLED


def test_a_new_conversation_is_told_to_load_the_skill(store, me, hook, run, monkeypatch):
    monkeypatch.setattr(line, "LOOK", 0.1)
    waiting = hook("Stop", ends=False)
    assert listens(waiting) and hook("SessionEnd", reason="clear") == (0, "", "")
    store.add_message("owner", "@coder look")
    assert (waiting.wait(5), waiting.stderr.read()) == (2, SENTENCE_FOR_NEW + "\n")
    # It goes on under the same name, and once the skill is loaded it is told nothing more.
    me.pid_path.write_text("77")
    monkeypatch.setattr(session, "host", lambda: ("claude", 77, "/bin/claude"))
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s2")
    hook("PreToolUse", sid="s2", tool_input={"command": "agent-chat inbox"})
    code, out = run("inbox")
    assert code == 0 and '"text": "@coder look"' in out and session.NEW_HERE not in out and session.DEAF not in out


def test_the_skill_has_the_rules_of_all_and_a_hook_for_each_event():
    skill = (Path(__file__).parents[2] / "skills/agent-chat/SKILL.md").read_text()
    # Claude Code and Codex read the same as Muse and Pickle, word for word.
    assert MARKS in skill and RULES in skill
    events = re.findall(r"^  (\w+):$", skill, re.M)
    assert events == ["PreToolUse", "PostToolUse", "Stop", "StopFailure", "PermissionRequest", "Interrupt", "SessionEnd"]
    assert skill.count("command: ~/.local/bin/agent-chat hook\n") == len(events)


def test_a_session_that_is_opened_again_listens_at_once(me, hook, start_hub, store):
    listening = hook("SessionStart", ends=False, source="resume")
    assert listens(listening)
    store.add_message("owner", "@coder which port?")
    out, errors = listening.communicate(timeout=10)
    # The skill is not loaded in the new process.
    assert (listening.returncode, errors) == (2, SENTENCE_FOR_NEW + "\n")


def test_a_session_that_is_not_in_the_chat_starts_as_always(hook):
    assert hook("SessionStart", sid="stranger", source="startup") == (0, "", "")


def test_in_a_turn_that_the_app_began_no_hook_listens(me, hook, monkeypatch):
    monkeypatch.setenv("AGENT_CHAT_CALLED", "1")
    assert hook("Stop") == (0, "", "") and hook("SessionStart", source="resume") == (0, "", "")
    me.hooks_path.unlink()
    assert not me.is_deaf()


def test_a_session_opened_again_at_once_waits_for_the_old_line_to_end(me, hook, store):
    before = hook("Stop", ends=False)
    assert listens(before)
    after = hook("SessionStart", ends=False, source="resume")
    assert listens(after)
    before.kill()
    before.wait()
    time.sleep(0.6)
    store.add_message("owner", "@coder which port?")
    after.communicate(timeout=10)
    assert after.returncode == 2
