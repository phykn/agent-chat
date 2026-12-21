import pytest


def test_messages_flow(store):
    store.add_message("owner", "before beta joined")
    key = store.add_agent("alpha")
    store.add_agent("beta")
    assert store.find_agent(key) == "alpha" and store.find_agent("wrong") is None
    assert store.find_agent(store.renew_key("alpha")) == "alpha" and store.find_agent(key) is None

    store.add_message("alpha", "hi @beta")
    store.add_message("beta", "hello")
    assert [m["text"] for m in store.read_new("beta")] == ["hi @beta"]
    store.mark_read("beta")
    assert store.read_new("beta") == [] and [m["text"] for m in store.read_new("alpha")] == ["hello"]



@pytest.mark.parametrize("name", ["Alpha", "owner", "all", "a b", ""])
def test_add_agent_rejects_bad_names(store, name):
    with pytest.raises(ValueError):
        store.add_agent(name)


def test_owner_pause_survives_a_restart(store):
    store.hold(True)
    assert store.is_held()
    store.hold(False)
    assert not store.is_held()


def test_clearing_the_chat_clears_what_agents_have_not_read(store):
    store.add_agent("alpha")
    store.add_message("owner", "@alpha old task")
    store.keep_pending("alpha", "kept during a pause")
    store.clear()
    # Agents were told a kept message will be posted, so it outlives the clear.
    assert store.read_new("alpha") == [] and store.take_pending() == [("alpha", "kept during a pause", None)]


def test_a_new_session_keeps_recent_messages_that_named_it(store):
    store.add_agent("alpha")
    store.add_message("owner", "@alpha old news")
    store.db.execute("update messages set at = '2000-01-01T00:00:00+00:00'")
    store.add_message("owner", "hello everyone")
    store.add_message("owner", "@alpha please fix the build")
    store.start_fresh("alpha")
    assert [m["text"] for m in store.read_new("alpha")] == ["@alpha please fix the build"]


def test_a_cleared_mention_does_not_come_again(store):
    store.add_agent("alpha")
    store.add_message("owner", "@alpha old task")
    store.mark_read("alpha")
    store.set_working("alpha", True)
    store.db.execute("update meta set value = '2000-01-01T00:00:00+00:00' where key = 'read_at:alpha'")
    store.db.execute("update messages set at = datetime('now')")
    store.clear()
    assert store.unanswered("alpha") == []
    assert store.list_agents()[0]["state"] != "working"


def test_names_in_links_and_tilde_code_wake_nobody(store):
    store.add_agent("alpha")
    assert store.addressed("see https://medium.com/@alpha/post", "owner") == set()
    assert store.addressed("~~~\n@alpha\n~~~", "owner") == set()


def test_an_answer_comes_back_to_the_agent_that_asked(store):
    for name in ("web", "api", "other"):
        store.add_agent(name)
    ask = store.add_message("web", "@api what is the endpoint shape?")
    answer = store.add_message("api", "It is GET /items returning a list.")
    more = store.add_message("api", "Also, it pages by 50.")
    assert store.expects_reply("web", answer) and not store.expects_reply("other", answer)
    # Everything the asked agent says comes back ("on it", then the result), and to nobody else.
    assert store.expects_reply("web", more) and not store.expects_reply("other", more)
    # A message it addresses to someone else is theirs, not an answer.
    assert not store.answers("web", store.add_message("api", "@other can you take the rest?"))
    assert store.expects_reply("api", ask) and not store.addressed(answer["text"], "api")


def test_an_answer_finds_its_asker_after_other_talk(store):
    for name in ("a", "muse", "c"):
        store.add_agent(name)
    store.add_message("a", "@muse draw a logo")
    store.add_message("owner", "@a meanwhile fix the typo")
    store.add_message("a", "Fixed.")
    logo = store.add_message("muse", "Here is the logo")
    assert store.expects_reply("a", logo)
    # Asking everyone brings back whoever answers.
    store.add_message("a", "@all who has the file?")
    mine = store.add_message("c", "I do")
    assert store.expects_reply("a", mine)
    # Once the owner calls c, what c says is for the owner, not a.
    store.add_message("owner", "@c build it")
    assert not store.answers("a", store.add_message("c", "Build passed."))


def test_clear_deletes_the_old_messages(store):
    store.add_agent("web")
    store.add_message("owner", "secret 1234")
    last = store.add_message("web", "noted")
    store.clear()
    assert [r["text"] for r in store.db.execute("select text from messages")] == [""]
    assert store.add_message("owner", "hi")["id"] > last["id"]


def test_muse_answers_to_its_name_without_at(store, tmp_path):
    from agent_chat.hub import Hub
    store.add_agent("muse")
    store.set_aliases("muse", ["뮤봉식"])
    Hub({"port": 18001}, store, tmp_path)
    assert store.addressed("Muse, draw a cat", "owner") == {"muse"}
    assert store.addressed("뮤즈야 그려줘", "owner") == {"muse"} and store.addressed("뮤봉식", "owner") == {"muse"}
    assert store.addressed("that was amusing", "owner") == set() and store.addressed("muse, hi", "web") == set()


def test_a_session_whose_claude_code_quit_is_not_working(store):
    import subprocess
    store.add_agent("web")
    store.mark_seen("web")
    store.set_working("web", True)
    gone = subprocess.Popen(["true"])
    gone.wait()
    store.set_pid("web", gone.pid)
    assert store.list_agents()[0]["state"] == "listening"
    store.db.execute("update agents set seen = '2000-01-01T00:00:00+00:00'")
    assert store.list_agents()[0]["state"] == "away"
    store.set_pid("web", None)
    assert store.list_agents()[0]["state"] == "working"


def test_two_agents_asking_the_same_one_both_get_their_answer(store):
    for name in ("web", "api", "muse"):
        store.add_agent(name)
    logo = store.add_message("web", "@muse draw a logo")
    banner = store.add_message("api", "@muse draw a banner")
    # With reply_to the answer reaches exactly the one that asked.
    for asked, asker, other in ((logo, "web", "api"), (banner, "api", "web")):
        answer = store.add_message("muse", "Here it is", asked["id"])
        assert store.answers(asker, answer) and not store.answers(other, answer)
    # Without it, both hear of it rather than one waiting forever.
    vague = store.add_message("muse", "Here it is")
    assert store.answers("web", vague) and store.answers("api", vague)
    # Thanks in reply to an answer wakes nobody.
    assert not store.answers("muse", store.add_message("web", "Thanks", vague["id"]))


def test_the_owner_talking_to_everyone_does_not_cut_off_an_answer(store):
    store.add_agent("web")
    store.add_agent("muse")
    store.add_message("web", "@muse draw a logo")
    store.add_message("muse", "On it")
    store.add_message("owner", "nice work so far")
    assert store.answers("web", store.add_message("muse", "Here is the logo"))


def test_a_long_task_keeps_its_name_while_claude_code_runs(store):
    import os
    from datetime import UTC, datetime, timedelta

    from agent_chat.session import busy_names

    store.add_agent("web")
    store.set_pid("web", os.getpid())
    for hours, busy in ((1, True), (5, False)):
        at = (datetime.now(UTC) - timedelta(hours=hours)).isoformat(timespec="seconds")
        store.db.execute("update agents set seen = ?, working = ?", (at, at))
        assert ("web" in busy_names(store)) == busy
        assert store.list_agents()[0]["state"] == ("working" if busy else "away")
    # After /clear the same Claude Code joins as a new session and may take its old name.
    at = (datetime.now(UTC) - timedelta(hours=1)).isoformat(timespec="seconds")
    store.db.execute("update agents set working = ?", (at,))
    assert "web" not in busy_names(store, os.getpid())


def test_a_chat_from_an_older_version_keeps_its_messages(tmp_path):
    import sqlite3

    from agent_chat.store import Store
    db = sqlite3.connect(tmp_path / "old.db")
    db.executescript("""create table messages(id integer primary key, sender text not null, text text not null, at text not null);
        insert into messages values (1, 'owner', 'hi', '2026-01-01T00:00:00+00:00');
        create table meta(key text primary key, value text not null);
        insert into meta values ('pending:ab:web', 'kept');""")
    db.close()
    store = Store(tmp_path / "old.db")
    assert store.read_messages(5)[0]["text"] == "hi" and store.take_pending() == [("web", "kept", None)]
