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


def test_pause_needs_a_recent_burst(store):
    def add(sender, minute):
        store.db.execute("insert into messages(sender, text, at) values (?, 'x', ?)",
                         (sender, f"2026-12-17T10:{minute:02d}:00+00:00"))

    for minute in (0, 15, 30, 45):
        add("alpha", minute)
    assert not store.is_paused(3)
    add("beta", 46)
    add("alpha", 47)
    assert store.is_paused(3)
    add("alpha", 59)
    assert store.is_paused(3)
    add("owner", 59)
    assert not store.is_paused(3)


def test_owner_pause_survives_a_restart(store):
    store.hold(True)
    assert store.is_held()
    store.resume()
    assert not store.is_held()


def test_an_agent_repeating_itself_pauses_the_chat(store):
    for text in ("Thanks!", "thanks", "Sure, next?"):
        store.add_message("alpha", text)
        store.add_message("beta", text)
    assert not store.is_paused(20)
    store.add_message("alpha", " THANKS! ")
    assert store.is_paused(20)


def test_clearing_the_chat_clears_what_agents_have_not_read(store):
    store.add_agent("alpha")
    store.add_message("owner", "@alpha old task")
    store.keep_pending("alpha", "kept during a pause")
    store.clear()
    # Agents were told a kept message will be posted, so it outlives the clear.
    assert store.read_new("alpha") == [] and store.take_pending() == [("alpha", "kept during a pause")]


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
    Hub({"port": 18001, "max_agent_turns": 10}, store, tmp_path)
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
