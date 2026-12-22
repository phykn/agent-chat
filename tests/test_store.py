import pytest

from agent_chat.store import ago, wants


def waits_for(msg, agent):
    """Whether msg is an answer this agent waited for."""
    return agent in msg["answers"]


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


def test_clearing_the_chat_clears_what_agents_have_not_read(store):
    store.add_message("owner", "is anyone there?")
    store.clear()
    store.add_agent("alpha")
    store.start_fresh("alpha", new=True)
    assert store.read_new("alpha") == []
    store.add_message("owner", "@alpha old task")
    store.clear()
    assert store.read_new("alpha") == []


def test_a_new_session_gets_what_still_waits_for_it(store):
    store.add_agent("alpha")
    store.add_message("owner", "@alpha old news")
    store.db.execute("update messages set at = '2000-01-01T00:00:00+00:00'")
    store.add_message("owner", "hello everyone")
    store.add_agent("beta")
    for new, name in ((False, "alpha"), (True, "gamma")):
        if new:
            store.add_agent(name)
        store.start_fresh(name, new)
        assert [m["text"] for m in store.read_new(name)] == ["hello everyone"]
    # Once gamma has read it, it is gamma's, and the next session does not do it again. What names alpha stays alpha's.
    store.mark_read("gamma")
    store.add_message("owner", "@alpha please fix the build")
    store.mark_read("gamma")
    store.start_fresh("alpha")
    assert [m["text"] for m in store.read_new("alpha")] == ["@alpha please fix the build"]
    # Nor does it once somebody answered who is no longer there.
    store.add_message("owner", "who is there?")
    store.add_message("gamma", "me")
    store.remove_agent("gamma")
    store.add_agent("delta")
    store.start_fresh("delta", new=True)
    assert store.read_new("delta") == [] and store.list_agents()[-1]["began"] == store.cursor("delta")


def test_a_cleared_mention_does_not_come_again(store):
    store.add_agent("alpha")
    store.hand_over("alpha", [store.add_message("owner", "@alpha old task")["id"]])
    store.set_working("alpha", True)
    assert len(store.unanswered("alpha")) == 1
    store.clear()
    assert store.unanswered("alpha") == [] and store.list_agents()[0]["state"] != "working"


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
    assert waits_for(answer, "web") and not waits_for(answer, "other")
    # Everything the asked agent says comes back ("on it", then the result), and to nobody else.
    assert waits_for(more, "web") and not waits_for(more, "other")
    # A message it addresses to someone else is theirs, not an answer.
    assert not waits_for(store.add_message("api", "@other can you take the rest?"), "web")
    assert wants(ask, "api") and not answer["names"]


def test_an_answer_finds_its_asker_after_other_talk(store):
    for name in ("a", "muse", "c"):
        store.add_agent(name)
    store.add_message("a", "@muse draw a logo")
    store.add_message("owner", "@a meanwhile fix the typo")
    store.add_message("a", "Fixed.")
    logo = store.add_message("muse", "Here is the logo")
    assert waits_for(logo, "a")
    # Asking everyone brings back whoever answers.
    store.add_message("a", "@all who has the file?")
    mine = store.add_message("c", "I do")
    assert waits_for(mine, "a")
    # Once the owner calls c, what c says is for the owner, not a.
    store.add_message("owner", "@c build it")
    assert not waits_for(store.add_message("c", "Build passed."), "a")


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
    # Work for a session that mentions Muse is not Muse's.
    for text in ("make a page with a logo from muse", "뮤즈한테 로고 받아서 페이지 만들어줘", "muse's logo is too big", "museum page please"):
        assert store.addressed(text, "owner") == set()
    assert store.addressed("  뮤즈 그려줘", "owner") == {"muse"} and store.addressed("ask @뮤즈", "owner") == {"muse"}
    assert store.addressed("that was amusing", "owner") == set() and store.addressed("muse, hi", "web") == set()
    # Agents write the @, before a nickname as well.
    assert store.addressed("@뮤즈야 그려줘", "web") == {"muse"} and store.addressed("뮤즈야 그려줘", "web") == set()


def test_a_session_whose_claude_code_quit_is_not_working(store):
    import subprocess
    store.add_agent("web")
    store.mark_seen("web")
    store.set_working("web", True)
    gone = subprocess.Popen(["true"])
    gone.wait()
    store.set_pid("web", gone.pid)
    assert store.list_agents()[0]["state"] == "away"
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
        assert waits_for(answer, asker) and not waits_for(answer, other)
    # Without it, both hear of it rather than one waiting forever.
    vague = store.add_message("muse", "Here it is")
    assert waits_for(vague, "web") and waits_for(vague, "api")
    # Thanks in reply to an answer wakes nobody.
    assert not waits_for(store.add_message("web", "Thanks", vague["id"]), "muse")


def test_the_owner_talking_to_everyone_does_not_cut_off_an_answer(store):
    store.add_agent("web")
    store.add_agent("muse")
    store.add_message("web", "@muse draw a logo")
    store.add_message("muse", "On it")
    store.add_message("owner", "nice work so far")
    assert waits_for(store.add_message("muse", "Here is the logo"), "web")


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
        create table meta(key text primary key, value text not null);""")
    db.close()
    store = Store(tmp_path / "old.db")
    assert store.read_messages(5)[0]["text"] == "hi"


def test_whom_the_app_shows_a_message_for(store):
    for name in ("web", "api", "muse"):
        store.add_agent(name)
    store.set_aliases("muse", ["뮤즈"])

    def to(sender, text, reply_to=None):
        msg = store.add_message(sender, text, reply_to)
        return msg["to"], msg["news"]

    assert to("web", "page built") == ([], True)
    assert to("web", "@muse야 draw a cat, then tell @web") == (["muse"], False)
    # Muse says when it starts and when it is done; what it says after the owner calls everyone is for the owner.
    assert to("muse", "started") == (["web"], False)
    assert to("muse", "done") == (["web"], False)
    assert to("owner", "how is everyone?") == ([], False)
    assert to("muse", "fine") == ([], True)
    # After its answer, what a session posts is a report to the owner.
    assert to("api", "@web which font?") == (["web"], False)
    assert to("web", "Inter @api") == (["api"], False)
    assert to("web", "chapter 3 is ready") == ([], True)
    # The owner's question comes before one an agent asked earlier.
    assert to("api", "@web which size?") == (["web"], False)
    assert to("owner", "@web how is chapter 4 going?") == (["web"], False)
    assert to("web", "chapter 4 is done") == ([], True)
    # A remark on what an agent said is shown for that agent. It wakes nobody, so it is news as well.
    said = store.add_message("api", "12 pt then")["id"]
    assert to("web", "good, but smaller", said) == (["api"], True)
    assert to("web", "@owner the plan is ready. @muse could you draw it?") == (["muse"], True)
    # A report that also hands work on is both.
    assert to("web", "The spec is ready. Could you draw it, @muse?") == (["muse"], True)
    assert to("api", "@all stop") == (["all"], True)
    # The owner names with @, or by a nickname when nobody is named with @.
    assert to("owner", "뮤즈야 안녕") == (["muse"], False)
    assert to("owner", "@web 뮤즈한테 부탁해") == (["web"], False)
    assert to("owner", "@web @뮤즈 hi") == (["muse", "web"], False)


def test_an_old_question_is_no_longer_answered(store):
    store.add_agent("web")
    store.add_agent("muse")
    store.add_message("web", "@muse draw a cat")
    store.db.execute("update messages set at = '2026-01-01T00:00:00+00:00'")
    assert store.add_message("muse", "hello")["to"] == []


def test_an_answer_finds_who_waits_behind_a_question(store):
    for name in ("web", "muse"):
        store.add_agent(name)
    ask = store.add_message("web", "@muse draw a logo")
    question = store.add_message("muse", "Which color?", ask["id"])
    blue = store.add_message("web", "blue", question["id"])
    assert question["answers"] == ["web"] and blue["answers"] == ["muse"]
    # However long it takes, the logo is for the request behind the question.
    store.db.execute("update messages set at = ?", (ago(hours=5),))
    logo = store.add_message("muse", "Here is the logo", blue["id"])
    assert logo["answers"] == ["web"]
    # Thanks wake nobody, and neither does the answer to them.
    thanks = store.add_message("web", "Thanks!", logo["id"])
    assert thanks["answers"] == [] == store.add_message("muse", "You are welcome", thanks["id"])["answers"]


def test_an_answer_goes_back_to_the_one_that_had_it_passed_on(store):
    for name in ("web", "site", "muse"):
        store.add_agent(name)
    first = store.add_message("web", "@site get a logo from muse")
    # Without reply_to, what an agent says next still goes back to the message that named it.
    passed = store.add_message("site", "@muse draw a logo")
    logo = store.add_message("muse", "Here it is", passed["id"])
    assert logo["answers"] == ["site"]
    assert store.add_message("site", "The logo is ready", logo["id"])["answers"] == ["web"]
    assert store.add_message("site", "Committed", first["id"])["answers"] == ["web"]


def test_the_owner_answers_the_agent_that_asked(store):
    for name in ("web", "muse"):
        store.add_agent(name)
    ask = store.add_message("web", "@muse draw a logo")
    question = store.add_message("muse", "@owner which color?", ask["id"])
    for text in ("blue", "and dark"):
        said = store.add_message("owner", text)
        assert (said["reply_to"], said["to"], said["names"]) == (question["id"], ["muse"], [])
    # What comes of it is for the owner, and for web, whose request it was.
    logo = store.add_message("muse", "Here is the logo", said["id"])
    assert logo["answers"] == ["web"] and logo["news"]
    # Words for another agent, or after something that was no question, answer nobody.
    assert store.add_message("owner", "nice")["reply_to"] is None
    store.add_message("muse", "Shall I draw a banner as well?")
    assert store.add_message("owner", "@web use it")["reply_to"] is None
    assert store.add_message("owner", "muse, yes")["reply_to"]
    # Nor do they a day later.
    store.db.execute("update messages set at = ?", (ago(days=2),))
    assert store.add_message("owner", "good morning")["reply_to"] is None


def test_a_result_wants_nothing_back(store):
    for name in ("web", "muse"):
        store.add_agent(name)
    ask = store.add_message("web", "@muse draw a logo")["id"]
    logo = store.add_message("muse", "@web done: https://muse.example/logo?size=2", ask)
    assert logo["answers"] == ["web"] and not wants(logo, "web")
    # A question does, and so does what comes unasked.
    assert wants(store.add_message("muse", "@web done. Is it right?", ask), "web")
    assert wants(store.add_message("web", "@muse the page is up, see for yourself"), "muse")
    # So a remark on the result does not wake the one that made it, nor the next one web.
    thanks = store.add_message("web", "Thanks!", logo["id"])
    assert thanks["answers"] == [] == store.add_message("muse", "You are welcome", thanks["id"])["answers"]


def test_an_answer_settles_what_the_same_one_asked(store):
    for name in ("web", "api", "muse"):
        store.add_agent(name)
    asked = [store.add_message(sender, "@muse draw something")["id"] for sender in ("web", "api", "web")]
    store.hand_over("muse", asked)
    store.add_message("muse", "Both are done", asked[2])
    assert [m["id"] for m in store.unanswered("muse")] == [asked[1]]
    store.add_message("muse", "A cat and a dog")
    assert store.unanswered("muse") == []


def test_who_waits_for_a_session_that_leaves(store):
    for name in ("web", "site"):
        store.add_agent(name)
        store.mark_seen(name)

    def leave():
        store.db.execute("update agents set seen = ? where name = 'site'", (ago(minutes=3),))
        left = [m["id"] for m in store.deserted()]
        store.mark_seen("site")
        return left
    # web is told which color it is, and still waits for the page.
    ask = store.add_message("web", "@site make a page")["id"]
    question = store.add_message("site", "Which color?", ask)["id"]
    assert leave() == []
    blue = store.add_message("web", "blue", question)["id"]
    assert leave() == [blue]
    # One that saw it in the history and answered from there has answered as well.
    store.add_message("site", "Here is the page", blue)
    assert leave() == []
    # What the owner says to everyone waits for the only one there; with two of them, either may do it.
    store.add_message("owner", "fix the build")
    assert leave() == []
    store.db.execute("update agents set seen = null where name = 'web'")
    alone = store.add_message("owner", "and commit it")["id"]
    assert leave() == [alone]
    store.mark_told("site", alone)
    assert leave() == []


def test_the_next_session_of_a_name_gets_what_the_last_one_left_unanswered(store):
    store.add_agent("web")
    old, new, done = (store.add_message("owner", f"@web {text}")["id"] for text in ("old", "new", "done"))
    store.hand_over("web", [old, new, new])
    store.mark_read("web")
    store.db.execute("update messages set at = ? where id = ?", (ago(days=2), old))
    store.start_fresh("web")
    [left] = store.unanswered("web")
    assert left["id"] == new and left["times"] == 1 and left["read_at"] <= ago(minutes=5)
    store.add_message("web", "Fixed")
    store.start_fresh("web")
    assert store.unanswered("web") == [] == store.read_new("web")


def test_a_name_that_was_removed_does_not_get_its_old_work_again(store):
    store.add_agent("web")
    store.add_message("owner", "@web fix the build")
    store.mark_read("web")
    store.remove_agent("web")
    waits = store.add_message("owner", "and commit it")["id"]
    store.add_agent("web")
    store.start_fresh("web", new=True)
    assert [m["id"] for m in store.read_new("web")] == [waits]


def test_a_session_that_answered_and_never_waited_again_is_away(store):
    store.add_agent("web")
    store.set_working("web", True)
    store.db.execute("update agents set seen = ?, working = ?, pid = ?", (ago(hours=1), ago(hours=1), 1))
    assert store.list_agents()[0]["state"] == "working"
    store.add_message("web", "Done")
    assert store.list_agents()[0]["state"] == "away"
    # It may still be at work half an hour after a first word.
    store.db.execute("update agents set seen = ?", (ago(minutes=29),))
    assert store.list_agents()[0]["state"] == "working"


def test_a_question_to_someone_else_is_no_answer_to_the_one_that_waits(store):
    for name in ("web", "api", "muse"):
        store.add_agent(name)
    asked = store.add_message("muse", "@web which color?")["id"]
    assert store.add_message("web", "@api which color does the page use?", asked)["answers"] == []
    assert store.add_message("web", "green", asked)["answers"] == ["muse"]
