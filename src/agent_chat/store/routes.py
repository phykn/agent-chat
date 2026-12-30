import json
import re

from ..chat.clock import ago, later
from ..chat.messages import (
    CALLING,
    CODEX,
    GUESTS,
    HUB,
    MENTION,
    QUOTED,
    asks,
    asks_owner,
    ends_with_question,
    gives,
    is_for,
    is_question,
    is_request,
    is_thanks,
    mentions,
)

# How many questions without a name may go back and forth about one request. After that they are politeness ("anything
# else?"), and two agents would answer each other forever.
MOST_ASKED_BACK = 4
# The same for all their questions within half an hour, also those with a name: real work asks less in that time.
MOST_ASKED = 12
NOBODY = {"names": [], "answers": [], "to": [], "news": False}


class Routes:
    """Whom a message is for."""

    def addressed(self, text, sender):
        """Who a message names: @name, @nickname or @all anywhere outside code and quotes. The owner may leave out the @
        of a nickname that opens the message ("muse, draw a cat"). Elsewhere it only talks about its agent: "make a
        page, with a logo from muse" is for the session that makes the page."""
        text = QUOTED.sub(" ", text.lower())
        known = {r["name"] for r in self.db.execute("select name from agents")} | {"all", *GUESTS, *self.outside()}
        # Only real names count: a typo such as @muze names nobody. What was meant for a Muse that left, or for one that the owner has
        # sent out, stays its.
        names = set(MENTION.findall(text)) & known
        may_open = sender == "owner" and not names
        for called, meant in self.nicknames().items():
            nick = re.escape(called.lower())
            end = r"(?![a-z0-9_-])" if called[-1].isascii() else ""
            if re.search(rf"(?<![\w@])@{nick}{end}", text) or may_open and meant["opens"] and re.match(rf"\s*{nick}{CALLING}", text):
                names |= meant["who"]
        return names

    def set_route(self, msg):
        """Keeps with a message whom it is for. names: the agents it names, or "all". answers: the agents that waited for
        it, which it wakes though it may name nobody. to and news: whom the app shows it for, and whether it tells the
        owner something, not just an agent."""
        sender, before = msg["sender"], self.message(msg["reply_to"])
        agents = {r["name"] for r in self.db.execute("select name from agents")} - {sender}
        names, answers, to, news = set(), set(), set(), False
        if sender == "owner":
            names = self.addressed(msg["text"], sender)
            if names and before:
                # An answer to one agent that names another as well is for both.
                names.add(before["sender"])
            to = names or ({before["sender"]} if before else set())
        elif sender == HUB:
            # Why there is no answer, for the one that asked. Only the owner can let two agents go on that have asked each
            # other too much.
            if before:
                answers, news = {before["sender"]} & agents, before["sender"] == "owner" or bool(before.get("polite"))
                to = {*before["names"], *before["answers"]} - {"all"} | answers
        else:
            names = self.addressed(msg["text"], sender) - {sender}
            if before:
                waiting = [m for m in self.waiting_behind(sender, before) if m["sender"] in agents]
                answers = {m["sender"] for m in waiting}
                if names and is_question(msg["text"]) or asks_owner(msg["text"]):
                    # It asks someone else on the way to its answer.
                    answers &= names
                if before["sender"] != sender and not asks(before, sender) and self.opener(before, sender) == sender:
                    # It had asked, and got its answer: whom it names now, it asks for something new. One that was asked first
                    # hands over its result.
                    answers -= names
                to = names | answers | {before["sender"]} & agents
                # What no agent waits for is news as well: it may be the work itself.
                news = before["sender"] == "owner" or not waiting
            else:
                # A message that names someone else is for them, not an answer to this agent.
                # What it had read and not answered is settled by this, however long ago that was.
                open = {m["sender"] for read in self.unanswered(sender) for m in self.waiting_behind(sender, read)}
                answers = {a for a in agents if not names - {a} and (a in open or self.asked_lately(a, msg))} if (
                    not asks_owner(msg["text"])) else set()
                shown = {a for a in answers if self.is_still_answering(a, msg)}
                to, news = names | shown, not shown
            # What opens with an agent's name is for that agent alone; a report may name one later, to hand on work.
            opening = "".join(msg["text"].split(None, 1)[:1])
            news = news and not self.addressed(opening, sender) or "all" in names or (
                "owner" in mentions(msg["text"]))
        polite = sender not in ("owner", HUB) and self.is_polite(msg | {"names": names, "answers": answers})
        route = {"names": sorted(names), "answers": sorted(answers), "to": ["all"] if "all" in to else sorted(to), "news": news}
        if polite:
            route["polite"] = True
        # On a question also "thank you" may mean yes, and "ok, thank you" wherever something may wait for one.
        if is_thanks(msg["text"], is_open=bool(before or names or self.open_questions())) and not (before and is_question(before["text"])):
            route["thanks"] = True
        # The page shows its face also once it has left the list, and then its name may be another's.
        if self.kind(sender) == CODEX:
            route["kind"] = CODEX
        self.db.execute("update messages set route = ? where id = ?", (json.dumps(route), msg["id"]))
        return route

    def is_polite(self, msg):
        """Whether msg asks back once too often: the agents have asked each other enough about the same request since the
        owner last spoke to either of them. A question on a result that was handed over is work, not politeness."""
        if not is_question(msg["text"]):
            return False
        before = self.before(msg)
        two = {msg["sender"], before["sender"]} if before else set()
        since = later(msg["at"], minutes=-30)
        told = next((m["id"] for m in self.earlier(msg) if m["at"] < since or m["sender"] == "owner" and (
            two & {*m["names"], *m["to"]} or not m["to"] or "all" in m["names"])), 0)
        back, unnamed, asked = 0, True, 0
        while msg and msg["sender"] in two - {"owner", HUB}:
            before = self.before(msg)
            unnamed = unnamed and not msg["names"]
            asks_now = is_question(msg["text"]) and not (before and gives(before, msg["sender"]))
            back += unnamed and asks_now and bool(msg["answers"])
            asked += asks_now and msg["id"] > told
            if back > MOST_ASKED_BACK or asked > MOST_ASKED:
                return True
            msg = before
        return False

    def before(self, msg):
        """The message that msg goes back to: the one it replies to, or says that work has begun on; else the last one that named or
        answered its sender, if msg is the first thing its sender says after it."""
        if (id := msg["reply_to"] or msg.get("about")) or msg["sender"] in ("owner", HUB):
            return self.message(id)
        for earlier in self.earlier(msg):
            if earlier["sender"] == msg["sender"] or earlier["id"] < msg["id"] - 200:
                return None
            if {msg["sender"], "all"} & {*earlier["names"], *earlier["answers"]}:
                return earlier
        return None

    def is_said_to_all(self, msg, since=0):
        """Whether everyone may hear it: the owner said it to all, or an agent said it to the owner in answer to that and nothing else. Not
        if that is work which one has taken on. Nor if it does not say what it answers: that is only a guess. since: up to where the chat
        had gone when the one that would hear it came in; what goes back to something before that is not for it either."""
        if msg["sender"] == "owner":
            return msg["id"] > since and msg["to"] in ([], ["all"])
        said = [self.message(id) for id in (msg["reply_to"], *msg.get("also", ()))]
        return not msg.get("guessed") and all(
            m and m["sender"] == "owner" and not m.get("taken") and self.is_said_to_all(m, since) for m in said)

    def waiting_behind(self, sender, msg):
        """The messages that wait for what the sender says in reply to msg. A logo in reply to "blue" is for the request on
        which the question "which color?" came back, so the sender's own questions are followed to what they were about."""
        waiting, start = [], True
        # The hub's own line says who gave no answer; that one waits for nothing more.
        silent = set(msg["to"]) - set(msg["answers"]) if msg and msg["sender"] == HUB else ()
        while msg:
            before = self.before(msg)
            if msg["sender"] != sender:
                start = False
                if asks(msg, sender) and msg["sender"] not in silent and self.is_in_chat(msg["sender"]):
                    waiting.append(msg)
                if not before or before["sender"] != sender:
                    break
            elif not start and not is_request(msg):
                break
            msg = before
        return waiting

    def owed(self, agent, msg):
        """Who waits for what the agent makes of msg. The sender of a polite question gets what comes, but waits for
        nothing."""
        return [m for m in self.waiting_behind(agent, msg) if not (msg.get("polite") and m["sender"] == msg["sender"])]

    def opener(self, msg, other):
        """Which of the two, msg's sender or the other, asked first in the exchange that led to msg."""
        sender, first = msg["sender"], None
        while msg and msg["sender"] in (sender, other):
            if asks(msg, other if msg["sender"] == sender else sender):
                first = msg["sender"]
            msg = self.message(msg["reply_to"])
        return first

    def asked_lately(self, agent, msg):
        """Whether msg, which does not say what it replies to, answers this agent: it goes to every agent that called its
        sender in the 30 minutes before, so nobody waits for an answer that went to someone else. A call is over once its
        sender has posted something and the owner then names that sender, or once that agent got two answers ("on it", then
        the result)."""
        since = later(msg["at"], minutes=-30)
        sender, owner_called, answered = msg["sender"], False, 0
        for earlier in self.earlier(msg):
            if earlier["at"] < since:
                return False
            if earlier["sender"] == sender:
                if owner_called:
                    return False
                answered += agent in earlier["answers"]
            elif earlier["sender"] == "owner":
                owner_called |= bool({sender, "all"} & set(earlier["names"]))
            elif earlier["sender"] == agent and asks(earlier, sender):
                return answered < 2
        return False

    def is_still_answering(self, agent, msg):
        """Whether a post that does not say what it replies to is shown as an answer to an agent that waits for one. Not
        once the owner has called its sender: then it is for the owner. Else an agent's first post is, later ones report
        to the owner."""
        sender, posted, asked = msg["sender"], False, False
        for earlier in self.earlier(msg):
            if earlier["sender"] == sender:
                posted = True
            elif is_for(earlier, sender) and not asked:
                if earlier["sender"] == "owner":
                    return False
                asked = True
            if earlier["sender"] == agent and asks(earlier, sender):
                break
        return not posted

    def question_for_owner(self, text):
        """The message the owner replies to, when the page does not say: what an agent asked the owner last, unless the owner
        now names another."""
        # What the agents tell each other meanwhile does not count.
        rows = self.db.execute("select * from messages where sender not in ('owner', ?) and id > ? and at >= ? order by id desc",
                               (HUB, self.number("cleared_after"), ago(days=1)))
        named = self.addressed(text, "owner")
        last = next((m for m in map(self.read, rows) if m["news"] and (len(named) != 1 or m["sender"] in named)), None)
        if not last:
            return None
        if not ends_with_question(last["text"]) or self.is_dropped(last["id"]) or named - {last["sender"]}:
            return None
        # One that has gone cannot take the answer; what the owner says now without a name is for whoever is there.
        here = {a["name"] for a in self.list_agents() if a["state"] != "away"}
        return last["id"] if named or last["sender"] in here else None

    def is_answer(self, msg, agent):
        """Whether msg answers a question of this agent's, and asks nothing itself."""
        asked = self.message(msg["reply_to"])
        return asked is not None and asked["sender"] == agent and is_question(asked["text"]) and not is_question(msg["text"])
