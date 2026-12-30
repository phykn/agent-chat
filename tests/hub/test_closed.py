"""Claude Code sessions whose window is closed, and those that have only just been opened."""
import asyncio
import json
import os
import subprocess
import sys

import pytest
from helpers import until

from agent_chat.agents.sessions import claude as calls
from agent_chat.agents.sessions.claude import SENTENCE_FOR_CLOSED, how_it_ended
from agent_chat.agents.sessions.hook import SENTENCE_FOR_NEW, START, add_start_hook
from agent_chat.agents.sessions.session import how_to_call
from agent_chat.chat.clock import ago
from agent_chat.chat.lines import (
    FAILED,
    GONE,
    HALTED,
    LOGGED_OUT,
    NO_FOLDER,
    NOT_ALONE,
    NOT_COMING,
    NOT_OPENED,
    OUT_OF_REACH,
    SILENT,
    USED_UP,
)
from agent_chat.hub import Hub, view
from agent_chat.hub.calling import waiting
from agent_chat.hub.calling.calls import MOST_CALLS

real_command = calls.command


class Program:
    """Stands in for `claude`: says which sessions are open, and notes how a turn was begun."""

    def __init__(self, folder):
        self.folder, self.path = folder, folder / "claude"
        self.path.write_text(f"""#!{sys.executable}
import json, os, pathlib, sys, time
here = pathlib.Path({str(folder)!r})
if sys.argv[1] == "agents":
    print((here / "open").read_text())
else:
    with open(here / "calls", "a") as calls:
        print(json.dumps([sys.argv[1:], os.getcwd(), os.environ.get("AGENT_CHAT_CALLED")]), file=calls)
    while not (here / "end").exists():
        if not here.exists():
            sys.exit()
        time.sleep(0.02)
    print((here / "end").read_text())
""")
        self.path.chmod(0o755)
        # The process of the windows that are open.
        self.window = os.getpid()
        self.shows()

    def shows(self, *sessions):
        (self.folder / "open").write_text(json.dumps([{"sessionId": s, "pid": self.window} for s in sessions]))

    def ends(self, **how):
        (self.folder / "end").write_text(json.dumps(how))

    def calls(self):
        file = self.folder / "calls"
        return [json.loads(line) for line in file.read_text().splitlines()] if file.exists() else []


@pytest.fixture
def program(tmp_path, monkeypatch):
    program = Program(tmp_path)
    logs, work = tmp_path / "projects", tmp_path / "work"
    work.mkdir()
    (logs / "-work").mkdir(parents=True)
    (logs / "-work" / "s1.jsonl").write_text('{"type": "summary"}\n' + json.dumps({"cwd": str(work)}) + "\n")
    monkeypatch.setattr(calls, "LOGS", logs)
    monkeypatch.setattr(view, "LOGS", logs)
    monkeypatch.setattr(calls, "command", lambda agent: str(program.path))
    yield program
    program.ends(result="")


@pytest.fixture
def hub(store, tmp_path, program):
    """The session s1 is in the chat as web, and its window is closed."""
    store.add_agent("web")
    store.set_session("web", "claude", "s1")
    with subprocess.Popen(["true"]) as gone:
        pass
    store.set_process("web", gone.pid)
    store.db.execute("update agents set seen = ?", (ago(minutes=10),))
    return Hub({"port": 0}, store, tmp_path)


async def look(hub):
    """One round of the hub, until all that it began is done or runs."""
    await hub.call_all()
    await asyncio.gather(*hub.opening.values())
    if task := getattr(hub, "looking", None):
        await task


async def is_over(hub):
    while hub.claude.running:
        await asyncio.sleep(0.02)


def web(hub):
    return next(a for a in hub.agents() if a["name"] == "web")


def test_a_closed_session_is_opened_for_one_turn(hub, store, program, tmp_path):
    async def go():
        await look(hub)
        assert not program.calls() and web(hub)["opens"]
        ask = hub.post("owner", "@web which port?")["id"]
        await look(hub)
        words, folder, called = await asyncio.to_thread(until, lambda: program.calls() and program.calls()[0])
        assert words[:4] == ["-p", SENTENCE_FOR_CLOSED, "--resume", "s1"] and SENTENCE_FOR_CLOSED.startswith(SENTENCE_FOR_NEW) and folder == str(tmp_path / "work") and called == "1"
        # While it is on its way, nobody is told that it does not come, and it is not opened twice.
        hub.tell_who_waits()
        await look(hub)
        assert len(store.read_messages(9)) == 1 and len(program.calls()) == 1
        hub.read("web")
        assert web(hub)["state"] == "working"
        assert hub.answer("web", "8000", ask)["posted"]
        program.ends(result="I have answered.")
        await is_over(hub)
        assert web(hub)["state"] == "away" and len(store.read_messages(9)) == 2 and store.owed_to_owner() == {}
        await look(hub)
        assert len(program.calls()) == 1
    asyncio.run(go())


def test_what_it_says_only_there_comes_into_the_chat(hub, store, program):
    async def go():
        hub.post("owner", "@web which port?")
        program.ends(result="It is 8000.")
        await look(hub)
        hub.read("web")
        await is_over(hub)
    asyncio.run(go())
    assert [m["text"] for m in store.read_messages(9)][-1] == "It is 8000."


def test_a_session_open_elsewhere_is_never_opened_twice(hub, store, program):
    program.shows("s1")

    async def go():
        hub.post("owner", "@web which port?")
        for _ in range(3):
            hub.turns["web"].retry_at = 0
            await look(hub)
            # Who waits hears it at once, not only after three tries.
            hub.tell_who_waits()
            assert store.read_messages(1)[0]["text"] == NOT_COMING.format("web") and web(hub)["note"] == OUT_OF_REACH
        assert not program.calls()
        # It is open, so it stays alone. It is called once that window is closed, for the same message and also for a new one.
        assert hub.turns["web"].refused == 1
        program.shows()
        hub.claude.open = {}
        await look(hub)
        assert not program.calls()
        hub.post("owner", "@web and now?")
        await look(hub)
        assert len(await asyncio.to_thread(until, program.calls)) == 1
    asyncio.run(go())


def test_the_owner_sees_at_once_that_an_open_window_hears_nothing(hub, store, program):
    program.shows("s1")
    asyncio.run(look(hub))
    assert web(hub)["note"] == OUT_OF_REACH and not web(hub)["opens"]
    # Once that window is closed, it comes again.
    program.shows()
    hub.claude.looked_at = float("-inf")
    asyncio.run(look(hub))
    assert web(hub)["opens"] and "note" not in web(hub)


def test_a_window_that_has_just_closed_is_no_longer_in_the_way(hub, program):
    with subprocess.Popen(["sleep", "30"]) as window:
        program.window = window.pid
        program.shows("s1")
        asyncio.run(look(hub))
        assert web(hub)["note"] == OUT_OF_REACH
        window.kill()
    # Without asking Claude Code again, which happens once a minute.
    assert web(hub)["opens"] and "note" not in web(hub)


def test_a_call_to_a_program_that_is_gone_goes_out_again(hub, store, program):
    """Claude's app has restarted the session, or its window was closed, before it read what it was called for."""
    with subprocess.Popen(["sleep", "30"]) as window:
        store.set_process("web", window.pid)
        store.mark_seen("web")
        hub.post("owner", "@web which port?")
        hub.called("web", hub.due("web"))
        assert hub.due("web") is None
        # Another process of the same session listens now.
        store.set_process("web", os.getpid())
        assert hub.due("web")["tries"] == 2
        store.set_process("web", window.pid)
        assert hub.due("web") is None
        window.kill()
    hub.turns["web"].woken["at"] -= 300
    # Nobody has tried to open it yet, so nobody says that this did not work.
    assert "note" not in web(hub)
    asyncio.run(look(hub))
    until(program.calls)
    assert hub.due("web") is None


def test_the_turn_of_another_does_not_hide_a_window_that_has_opened(hub, store):
    hub.claude.running = {"web": (11, "then")}
    hub.window_changed()
    assert store.pid("web") == 11
    store.set_process("web", os.getpid())
    store.add_agent("lab")
    hub.claude.running["lab"] = 12, "then"
    hub.window_changed()
    assert (store.pid("web"), store.pid("lab")) == (os.getpid(), 12)
    hub.claude.running.clear()


def test_another_program_with_the_number_of_a_closed_window(hub, store):
    store.set_process("web", os.getpid())
    store.db.execute("update agents set seen = ?", (ago(minutes=11),))
    asyncio.run(look(hub))
    assert store.pid("web") == os.getpid()
    store.db.execute("update agents set born = 'before'")
    hub.counted_at = float("-inf")
    asyncio.run(look(hub))
    assert store.pid("web") is None and web(hub)["opens"]


def test_a_turn_that_hangs_is_told_and_ended(hub, store, program):
    async def go():
        hub.post("owner", "@web which port?")
        await look(hub)
        await asyncio.to_thread(until, program.calls)
        hub.turns["web"].woken["at"] -= 200
        hub.tell_who_waits()
        assert store.read_messages(1)[0]["text"] == NOT_COMING.format("web") and not web(hub)["opens"]
        hub.turns["web"].woken["at"] -= 600
        await look(hub)
        await asyncio.wait_for(is_over(hub), 5)
    asyncio.run(go())
    assert web(hub)["note"] == NOT_ALONE


def test_turns_that_never_read_the_chat_end_and_are_told(hub, store, program):
    async def go():
        hub.post("owner", "@web which port?")
        program.ends(result="")
        for _ in range(8):
            await look(hub)
            await is_over(hub)
            hub.turns["web"].woken["at"] -= 4000
            hub.turns["web"].over_at -= 4000
        hub.tell_who_waits()
    asyncio.run(go())
    assert len(program.calls()) == MOST_CALLS and store.read_messages(1)[0]["text"] == NOT_COMING.format("web")


def test_a_failure_is_tried_a_few_times_only(hub, program):
    async def go():
        hub.post("owner", "@web which port?")
        program.ends(is_error=True, result="Not logged in")
        for _ in range(8):
            await look(hub)
            await is_over(hub)
            hub.turns["web"].woken["at"] -= 4000
    asyncio.run(go())
    assert len(program.calls()) == MOST_CALLS


def test_a_window_opened_meanwhile_is_not_called_before_that_turn_is_over(hub, store, program, monkeypatch):
    monkeypatch.setattr(waiting, "WAIT", 0.2)
    monkeypatch.setattr(waiting, "LOOK", 0.1)
    key = store.renew_key("web")

    async def go():
        hub.post("owner", "@web which port?")
        await look(hub)
        store.set_process("web", os.getpid())
        assert not (await hub.wait(key, "", beside=True))["expecting_your_reply"] and web(hub)["unseen"]
        program.ends(result="")
        await is_over(hub)
        assert (await hub.wait(key, "", beside=True))["expecting_your_reply"]
    asyncio.run(go())


def test_what_is_for_everyone_opens_no_window(hub, program):
    hub.post("owner", "how is it going?")
    asyncio.run(look(hub))
    assert not program.calls() and web(hub)["opens"] and web(hub)["waits"] is None


def test_a_closed_session_is_opened_again_right_after_its_answer(hub, store, program):
    async def go():
        for n in (1, 2):
            ask = hub.post("owner", f"@web question {n}?")["id"]
            (program.folder / "end").unlink(missing_ok=True)
            await look(hub)
            hub.read("web")
            store.mark_seen("web")
            if n == 1:
                # What comes while it is at work opens it once more after that.
                hub.post("owner", "@web and this?")
            assert hub.answer("web", f"answer {n}", ask)["posted"] or n == 1
            program.ends(result="Done.")
            await is_over(hub)
            hub.tell_who_waits()
            assert web(hub)["opens"]
    asyncio.run(go())
    assert "Agent Chat" not in {m["sender"] for m in store.read_messages(20)}


def test_a_session_that_could_not_be_opened_is_there_once_its_window_is(hub, store, program):
    program.shows("s1")
    key = store.renew_key("web")

    async def go():
        hub.post("owner", "@web which port?")
        await look(hub)
        assert hub.turns["web"].refused and not web(hub)["opens"]
        store.set_process("web", os.getpid())
        store.db.execute("update agents set seen = null")
        assert (await hub.wait(key, ""))["expecting_your_reply"]
    asyncio.run(go())
    assert web(hub)["state"] == "listening" and "note" not in web(hub)


def test_one_that_reads_and_says_nothing_is_opened_once_more_and_then_told(hub, store, program):
    async def go():
        hub.post("owner", "@web which port?")
        program.ends(result="")
        for n in (1, 2):
            hub.turns["web"].retry_at = 0
            await look(hub)
            hub.read("web")
            await is_over(hub)
            hub.tell_who_waits()
        assert len(await asyncio.to_thread(until, lambda: len(program.calls()) == 2 and program.calls())) == 2
        await look(hub)
        await is_over(hub)
    asyncio.run(go())
    store.db.execute("update requests set read_at = ?", (ago(minutes=6),))
    hub.tell_who_waits()
    assert store.read_messages(1)[0]["text"] == SILENT.format("web") and len(program.calls()) == 2


def test_a_turn_goes_on_while_the_app_is_opened_again(hub, store, program, tmp_path):
    async def go():
        ask = hub.post("owner", "@web which port?")["id"]
        await look(hub)
        again = Hub({"port": 0}, store, tmp_path)
        await look(again)
        again.tell_who_waits()
        assert web(again)["opens"] and len(store.read_messages(9)) == 1
        # It goes on asking for its messages there, and the hub sees that it ends.
        again.read("web")
        assert web(again)["state"] == "working" and web(again)["unseen"]
        again.answer("web", "8000", ask)
        program.ends(result="")
        await is_over(hub)
        await look(again)
        assert not web(again)["unseen"] and web(again)["state"] == "away" and store.meta("opened") == "{}"
    asyncio.run(go())
    assert len(program.calls()) == 1


@pytest.mark.parametrize("since", ["now", None])
def test_another_program_with_the_same_number_is_no_turn(hub, store, program, tmp_path, since):
    """After the end of such a turn its number may be anybody's. That one is left alone, and the session is opened."""
    async def go():
        with subprocess.Popen(["sleep", "30"], start_new_session=True) as other:
            store.set_meta("opened", json.dumps({"web": [other.pid, since]}))
            again = Hub({"port": 0}, store, tmp_path)
            assert not again.claude.is_running("web")
            again.post("owner", "@web which port?")
            await look(again)
            assert again.claude.is_running("web")
            real, again.claude.running["web"] = again.claude.running["web"], (other.pid, since)
            again.claude.stop("web")
            assert other.poll() is None
            other.kill()
            again.claude.running["web"] = real
            program.ends(result="")
            await is_over(again)
    asyncio.run(go())


def test_a_slow_claude_holds_up_nobody(hub, monkeypatch):
    async def slow(program):
        await asyncio.sleep(5)
    monkeypatch.setattr(hub.claude, "look", slow)

    async def go():
        hub.post("owner", "@web which port?")
        await asyncio.wait_for(hub.call_all(), 1)
        await asyncio.wait_for(hub.call_all(), 1)
        assert len(hub.opening) == 1
    asyncio.run(go())


@pytest.mark.parametrize(("said", "how"), [
    ('{"result": "ok", "is_error": false}', {"said": "ok", "error": None}),
    ('[{"type": "system"}, {"type": "result", "result": "ok", "is_error": false}]', {"said": "ok", "error": None}),
    ('{"result": "You have hit your limit", "is_error": true}', {"said": "You have hit your limit", "error": "rate_limit"}),
    ('{"result": "Prompt is over the context limit", "is_error": true}', {"said": "Prompt is over the context limit", "error": "unknown"}),
    ('{"result": "Not logged in \\u00b7 Please run /login", "is_error": true}', {"said": "Not logged in \u00b7 Please run /login", "error": "login"}),
    ('{"result": "Look at /login.py", "is_error": false}', {"said": "Look at /login.py", "error": None}),
    ("", {"error": "unknown"}), ("[]", {"error": "unknown"})])
def test_how_a_turn_ended(said, how):
    assert how_it_ended(said) == how


@pytest.mark.parametrize(("said", "why"), [("no", NOT_ALONE), ("Not logged in \u00b7 Please run /login", LOGGED_OUT)])
def test_a_turn_that_fails_is_told(hub, store, program, said, why):
    async def go():
        hub.post("owner", "@web which port?")
        program.ends(is_error=True, result=said)
        await look(hub)
        await is_over(hub)
        # The owner sees why.
        assert web(hub)["note"] == why and not web(hub)["opens"]
        hub.tell_who_waits()
        assert store.read_messages(1)[0]["text"] == NOT_COMING.format("web")
        # They have seen to it and write once more: nobody waits ten minutes for that.
        await look(hub)
        assert len(program.calls()) == 1
        program.ends(result="It is 8000.")
        hub.post("owner", "@web and now?")
        await look(hub)
        hub.read("web")
        await is_over(hub)
        assert store.read_messages(1)[0]["text"] == "It is 8000." and "note" not in web(hub)
    asyncio.run(go())


def test_one_whose_folder_is_gone_says_so_before_it_is_called(hub, store, program, tmp_path):
    (tmp_path / "work").rmdir()
    asyncio.run(look(hub))
    assert web(hub)["note"] == NO_FOLDER and not web(hub)["opens"]
    # Its disk is there again.
    (tmp_path / "work").mkdir()
    hub.claude.looked_at = float("-inf")
    asyncio.run(look(hub))
    assert "note" not in web(hub) and web(hub)["opens"]


def test_one_whose_conversation_is_gone_says_so(hub):
    next((calls.LOGS / "-work").iterdir()).unlink()
    asyncio.run(look(hub))
    assert web(hub)["note"] == NO_FOLDER and not web(hub)["opens"] and web(hub)["closed"]


def test_without_claude_code_the_owner_hears_it_before_the_call(hub, store, monkeypatch):
    monkeypatch.setattr(calls, "command", lambda agent: None)
    asyncio.run(look(hub))
    # The page shows that under the owner's message, and whoever else asks gets it with the answer to that.
    assert web(hub)["note"] == NOT_OPENED and not web(hub)["opens"]
    store.add_agent("api")
    said = hub.answer("api", "@web which port?", None)
    assert said["not_listening"] == ["web"] and NOT_OPENED in said["note"]


def test_a_claude_code_that_does_not_say_what_is_open_is_told(hub, store, program):
    (program.folder / "open").write_text("What?")

    async def go():
        hub.post("owner", "@web which port?")
        for _ in range(3):
            assert "note" not in web(hub)
            hub.turns["web"].retry_at = 0
            await look(hub)
        assert web(hub)["note"] == NOT_OPENED and not program.calls()
        # Once it says so again, the same message brings the session.
        program.shows()
        hub.turns["web"].retry_at = 0
        await look(hub)
        assert await asyncio.to_thread(until, program.calls) and "note" not in web(hub)
    asyncio.run(go())


def test_what_failed_in_its_own_window_does_not_keep_it_away(hub, program):
    hub.turns["web"].trouble = FAILED
    asyncio.run(look(hub))
    assert web(hub)["opens"] and "note" not in web(hub)
    # But the limit is the same there and here.
    hub.turns["web"].trouble = USED_UP
    assert not web(hub)["opens"] and web(hub)["note"] == USED_UP


def test_a_claude_from_npm_finds_its_node(hub, program, monkeypatch):
    """The app was opened by Finder, and knows neither the one nor the other."""
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    (program.folder / "node").symlink_to(sys.executable)
    program.path.write_text(program.path.read_text().replace(sys.executable, "/usr/bin/env node", 1))
    hub.post("owner", "@web which port?")
    asyncio.run(look(hub))
    assert until(program.calls)


def test_which_claude_opens_a_session(tmp_path, monkeypatch):
    def program(path):
        path.parent.mkdir(parents=True)
        path.write_text("")
        path.chmod(0o755)
        return str(path)
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    monkeypatch.setattr(calls, "PLACES", ())
    monkeypatch.setattr(calls, "IN_APP", tmp_path / "app")
    old, new = (program(tmp_path / "app" / version / "x" / "claude.app" / "Contents" / "MacOS" / "claude") for version in ("2.9", "2.10"))
    os.utime(old, (1, 1))
    agent = {"program": how_to_call(str(tmp_path / "app" / "2.8" / "x" / "claude.app" / "Contents" / "MacOS" / "claude"))}
    # Claude's app has replaced the one that the session came with.
    assert real_command(agent) == new
    assert real_command({"program": how_to_call(old)}) == old
    # In node a session shows only its name.
    installed = program(tmp_path / "bin" / "claude")
    assert json.loads(how_to_call("claude"))["path"] == installed == real_command(agent)
    (tmp_path / "bin" / "claude").unlink()
    (tmp_path / "app").rename(tmp_path / "gone")
    assert real_command(agent) is None and real_command({"program": None}) is None


def test_the_owner_stops_a_turn_that_nobody_sees(hub, store, program):
    store.add_agent("api")

    async def go():
        with pytest.raises(ValueError):
            hub.halt("web")
        for has_read in (True, False):
            hub.post("owner", "@web which port?")
            asked = hub.post("api", "@web which host?")["id"]
            await look(hub)
            if has_read:
                hub.read("web")
            hub.halt("web")
            await asyncio.wait_for(is_over(hub), 5)
            # Who else waits hears it. What it was at is over, so it is not opened for that again.
            hub.tell_who_waits()
            [note] = [m for m in store.read_messages(9) if m["sender"] == "Agent Chat" and m["id"] > asked]
            assert note["text"] == HALTED.format("web") and note["answers"] == ["api"]
            hub.turns["web"].woken["at"] -= 4000
            await look(hub)
            assert not hub.claude.running and web(hub)["opens"] and web(hub)["waits"] is None and store.owed_to_owner() == {}
    asyncio.run(go())


def test_who_asks_a_closed_session_waits_for_it(hub, store):
    store.add_agent("api")
    assert "not_listening" not in hub.answer("api", "@web which port?", None)
    assert {"name": "web", "kind": "claude", "aliases": [], "state": "asleep"} in hub.history(1)["agents"]


def test_the_start_hook_is_added_once_and_touches_nothing_else(tmp_path):
    file = tmp_path / "settings.json"
    file.write_text('{"theme": "어두움", "hooks": {"Stop": [{"hooks": []}]}}')
    file.chmod(0o600)
    assert add_start_hook(file) and add_start_hook(file)
    now = json.loads(file.read_text())
    assert now["theme"] == "어두움" and now["hooks"]["Stop"] == [{"hooks": []}] and file.stat().st_mode & 0o777 == 0o600
    [group] = now["hooks"]["SessionStart"]
    assert group["hooks"][0]["command"] == START and group["hooks"][0]["asyncRewake"]
    for odd in ("{broken", "[]", '{"hooks": {"SessionStart": 5}}'):
        file.write_text(odd)
        assert not add_start_hook(file) and file.read_text() == odd


def test_a_hook_that_the_user_took_out_stays_out(hub, tmp_path):
    file = tmp_path / "settings.json"
    # At first somebody else has them half written; it is tried again when a session joins.
    file.write_text("{")
    hub.keep_sessions_in_reach(file)
    file.write_text("{}")
    hub.keep_sessions_in_reach()
    assert START in json.dumps(json.loads(file.read_text()))
    file.write_text("{}")
    hub.keep_sessions_in_reach(file)
    assert file.read_text() == "{}"


def test_the_start_hook_does_nothing_without_the_command(tmp_path):
    assert subprocess.run(["sh", "-c", START], env={"HOME": str(tmp_path)}).returncode == 0


def test_what_the_app_starts_answers_to_macos_for_itself(tmp_path):
    ask = ("import ctypes, os; print(os.getpid(), ctypes.CDLL(None).responsibility_get_pid_responsible_for_pid(os.getpid()), os.getcwd(), "
           "os.environ['WORD'])")
    apart = str(calls.Path(calls.__file__).with_name("apart.py"))
    with subprocess.Popen([sys.executable, "-I", apart, str(tmp_path), sys.executable, "-c", ask], stdout=subprocess.PIPE, text=True,
                          env=os.environ | {"WORD": "한글"}) as run:
        out = run.communicate()[0].split()
    assert out == [str(run.pid), str(run.pid), str(tmp_path), "한글"]


@pytest.mark.parametrize(("text", "days", "calls"), [("@web which port?", 6, 1), ("@web which port?", 8, 0), ("@all hello?", 0, 1)])
def test_what_is_long_over_opens_no_window(hub, store, program, text, days, calls):
    hub.post("owner", text)
    store.db.execute("update messages set at = ?", (ago(days=days),))
    asyncio.run(look(hub))
    assert len(hub.claude.running) == calls


def test_all_does_not_open_what_was_not_there_for_days(hub, store, program):
    store.add_agent("api")
    store.db.execute("update agents set seen = ? where name = 'web'", (ago(days=3),))
    hub.post("owner", "@all hello?")
    asyncio.run(look(hub))
    assert not hub.claude.running and web(hub)["opens"] and web(hub)["waits"] is None
    hub.read("api")
    assert "not_listening" not in hub.answer("api", "@web and @all, which port?", None)
    asyncio.run(look(hub))
    assert hub.claude.running
    store.db.execute("update agents set seen = ? where name = 'web'", (ago(days=3),))


def test_who_asks_all_hears_that_one_is_away_for_days(hub, store, program):
    store.add_agent("api")
    store.db.execute("update agents set seen = ? where name = 'web'", (ago(days=3),))
    assert hub.answer("api", "@all which port?", None)["not_listening"] == ["web"]


def test_a_turn_that_hangs_after_it_read_is_ended(hub, store, program):
    async def go():
        hub.post("owner", "@web which port?")
        await look(hub)
        await asyncio.to_thread(until, program.calls)
        hub.read("web")
        turn = hub.turns["web"]
        turn.woken["at"] -= 4000
        await look(hub)
        assert hub.claude.running
        log = calls.LOGS / "-work" / "s1.jsonl"
        os.utime(log, (log.stat().st_atime, log.stat().st_mtime - 4000))
        hub.signs.clear()
        await look(hub)
        await asyncio.wait_for(is_over(hub), 5)
    asyncio.run(go())


def test_one_sent_out_while_it_works_is_stopped_and_opened_no_more(hub, store, program):
    store.add_agent("api")

    async def go():
        asked = hub.post("api", "@web which port?")["id"]
        await look(hub)
        until(program.calls)
        hub.send_out("web")
        await asyncio.wait_for(is_over(hub), 5)
        assert store.read_messages(1)[0]["text"] == GONE.format("web") and store.read_messages(1)[0]["reply_to"] == asked
        hub.post("owner", "@web which port?")
        await look(hub)
        assert len(program.calls()) == 1
        hub.bring_back("web")
        await look(hub)
        until(lambda: len(program.calls()) == 2)
    asyncio.run(go())


def test_one_brought_back_before_its_turn_has_ended(hub, store, program):
    async def go():
        hub.post("owner", "@web which port?")
        await look(hub)
        until(program.calls)
        hub.send_out("web")
        hub.bring_back("web")
        hub.post("owner", "@web which port, please?")
        await look(hub)
        await asyncio.wait_for(is_over(hub), 5)
        # That it was stopped is no failure of its own, so it comes for what was written since.
        assert not hub.turns["web"].trouble and "note" not in web(hub)
        await look(hub)
        until(lambda: len(program.calls()) == 2)
    asyncio.run(go())


def test_one_taken_off_the_list_while_it_works(hub, store, program):
    async def go():
        hub.post("owner", "@web which port?")
        await look(hub)
        store.remove_agent("web")
        program.ends(result="8000")
        await is_over(hub)
    asyncio.run(go())
    assert not hub.agents()
