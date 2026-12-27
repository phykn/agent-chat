import json
import time
from datetime import datetime

from ...chat.clock import ago
from ...chat.messages import HUB, MUSE, PICKLE, asks, concerns, is_for_anyone, wants

# How many of the latest messages one look brings.
INBOX_LIMIT = 50
# The most that one look brings, as JSON: Muse's side takes no more than 256 KB at once.
INBOX_BYTES = 245_000
FOR_AGENTS = ("id", "sender", "text", "at", "reply_to", "expects_your_reply", "answers_you", "again", "also_for")


def wakes(msg):
    """Whether a message that mark_replies has judged is for the agent: to answer, or an answer to its question."""
    return msg["expects_your_reply"] or msg.get("answers_you", False)


def pick(msg, keys):
    return {key: msg[key] for key in keys if key in msg}


def for_agent(msg):
    """What an agent gets of a message, with the time as the owner sees it: "tomorrow" is the day after that."""
    return pick(msg, FOR_AGENTS) | {"at": datetime.fromisoformat(msg["at"]).astimezone().isoformat(timespec="seconds")}


def cut(msgs, most, is_kept=lambda msg: False):
    """The latest messages, and of the older ones those to keep. If not all fit, those to keep come first."""
    chosen, size = {}, 0
    for msg in [*filter(is_kept, reversed(msgs)), *reversed(msgs[-most:])]:
        if msg["id"] not in chosen:
            size += len(json.dumps(msg))
            if size > INBOX_BYTES:
                break
            chosen[msg["id"]] = msg
    return [msg for msg in msgs if msg["id"] in chosen]


class Inbox:
    """What is for an agent, and what it gets when it looks."""

    def mark_replies(self, agent, msgs):
        for msg in msgs:
            msg["expects_your_reply"] = wants(msg, agent)
            if self.store.has_answered(agent, msg["id"]) or is_for_anyone(msg) and self.store.taken_by(msg["id"], agent):
                # It found this in the history and is done with it; or, said to everyone, it is another one's by now.
                msg["expects_your_reply"] = False
                continue
            # What comes back on the agent's own request wakes it: a question, which it has to answer, or the answer, which
            # it acts on and need not reply to.
            if not msg["expects_your_reply"] and agent in msg["answers"]:
                msg["expects_your_reply" if asks(msg, agent) else "answers_you"] = True
            # The owner answers its question, and waits for what comes of it.
            if msg["expects_your_reply"] and msg["sender"] == "owner" and self.store.is_answer(msg, agent):
                msg["answers_you"] = True
        return msgs

    def new_for(self, agent):
        """What is new and for this agent. The rest it can look up in the history: handed over, it would only fill its
        memory, and what Muse and Pickle read leaves this Mac."""
        return [m for m in self.mark_replies(agent, self.store.read_new(agent)) if wakes(m) or concerns(m, agent)]

    def left(self, agent, twice=False):
        """What the agent read over five minutes ago, or in a turn that is over, and never answered; with twice, what it
        got once more since and nobody was told about. What it read may have been lost on the way."""
        msgs = [m for m in self.store.unanswered(agent) if m["read_at"] <= ago(minutes=5) and (m["times"] > 1) == twice
                and not m["cleared"] and not (twice and m["told"])]
        msgs = [m for m in self.mark_replies(agent, msgs) if wakes(m)]
        # With the title in hand it may still wait for the picture, so it cannot go on yet.
        if any(not m["expects_your_reply"] for m in msgs) and agent in self.store.waits_for():
            msgs = [m for m in msgs if m["expects_your_reply"]]
        return msgs

    def open(self, agent):
        """What still waits for the agent's answer."""
        return [m for m in self.store.unanswered(agent) if not m["cleared"] and not m["told"]]

    def unread_calls(self, agent):
        return [m for m in self.mark_replies(agent, self.store.read_new(agent)) if wakes(m)]

    def inbox(self, agent):
        """New messages, and messages for this agent that it read but did not answer, which come once more."""
        again = self.left(agent)
        if self.turns[agent].came() and not self.is_busy(agent):
            # It looks without being called: told to by the owner, say, who waits for an answer. So all that is open comes.
            again = [m for m in self.store.unanswered(agent) if m["read_at"] <= ago(minutes=1) and not m["cleared"]]
            again = [m for m in self.mark_replies(agent, again) if wakes(m)]
        for msg in again:
            msg["again"] = True
        return again, self.new_for(agent)

    def score(self, agent):
        """How many messages are new for an agent, and which of them wake it. Asked at each new message and every second, so
        each is judged once and remembered until the agent reads (its cursor moves)."""
        cursor = self.store.cursor(agent)
        seen = self.scored.get(agent)
        if not seen or seen["cursor"] != cursor:
            seen = self.scored[agent] = {"cursor": cursor, "upto": cursor, "new": 0, "wake": []}
        for msg in self.mark_replies(agent, self.store.read_new(agent, after=seen["upto"])):
            seen["upto"] = msg["id"]
            seen["new"] += wakes(msg) or concerns(msg, agent)
            if wakes(msg):
                seen["wake"].append(msg)
        # What was said to everyone calls nobody any more once somebody has it.
        return seen["new"], [m for m in seen["wake"] if not (is_for_anyone(m) and self.store.taken_by(m["id"], agent))]

    def counts(self, agent, again=True):
        left = len(self.left(agent)) if again else 0
        new, wake = self.score(agent)
        return {"new_messages": new + left, "expecting_your_reply": len(wake) + left}

    def give_back(self, agent):
        """What the agent just took got lost on the way, so it is there for its next look."""
        turn = self.turns[agent]
        if turn.taken:
            self.store.give_back(agent, *turn.taken)
            turn.taken = None
            self.scored.pop(agent, None)
            self.tell_app()

    def read(self, agent):
        """What waits for an agent that has come."""
        turn = self.turns[agent]
        if turn.unread_from and time.monotonic() - turn.unread_from[1] < 120:
            # It was not over yet, so what counted as read still comes, and what it had said is no answer.
            self.store.mark_read(agent, turn.unread_from[0])
            self.store.take_back(turn.unread_from[2])
        # The same words after something new are another answer.
        turn.unread_from = turn.post = turn.rests_at = None
        msgs = self.take_new(agent)
        turn.read_at = turn.at = time.monotonic()
        turn.done = False
        return msgs

    def take_new(self, agent):
        """The agent's new messages, which are then read."""
        turn, (again, new) = self.turns[agent], self.inbox(agent)
        msgs, cursor = again + new, self.store.cursor(agent)
        turn.others, turn.back = len(self.store.read_new(agent)) - len(new), min(self.store.count_after(cursor), 200)
        self.store.mark_read(agent)
        # What somebody waits for comes once more if the agent posts nothing after it. What the owner says to everyone counts only
        # while no other one is there to answer it. What comes again already counted: not handed over once more, it would come
        # at every look.
        others = {a["name"] for a in self.store.list_agents() if a["state"] != "away"} - {agent}
        due = [m["id"] for m in msgs if wakes(m) and (m.get("again") or not others or not is_for_anyone(m)) and self.store.owed(agent, m)]
        if due:
            self.store.hand_over(agent, due)
        tasks = []
        for msg in msgs:
            if msg.get("answers_you"):
                # It goes on with what its question was about.
                asked = self.store.message(msg["reply_to"])
                tasks.append(asked and asked["sender"] == agent and self.store.before(asked))
            elif msg["expects_your_reply"]:
                tasks.append(msg)
            if others and msg["sender"] == "owner" and msg["to"] in ([], ["all"]):
                msg["also_for"] = sorted(others)
        if tasks := [*filter(None, tasks)]:
            self.store.set_task(agent, ([m for m in tasks if m["sender"] == "owner"] or tasks)[-1]["id"])
        turn.taken = cursor, due
        turn.got = list(dict.fromkeys([*turn.got, *(m["id"] for m in msgs if m["expects_your_reply"])]))
        # Shows the owner at once that the agent got the request and is on it; the app also shows who read what.
        if any(wakes(m) for m in msgs):
            turn.took_at = time.monotonic()
            self.store.set_working(agent, True)
        self.tell_app()
        recent = ago(days=1)
        # After a long absence only the latest messages come, and those that name this agent; the history has the rest.
        kept = cut(msgs, INBOX_LIMIT, lambda m: agent in m["names"] or m["at"] >= recent and wakes(m))
        if len(kept) < len(msgs):
            where = {MUSE: "; chat.history shows them", PICKLE: ""}.get(agent, "; agent-chat history shows them")
            kept.insert(0, {"id": 0, "sender": HUB, "at": kept[0]["at"], "reply_to": None, "expects_your_reply": False,
                            "text": f"{len(msgs) - len(kept)} older messages are left out here{where}."})
        return [for_agent(m) for m in kept]

    def history(self, limit):
        msgs = self.store.read_messages(min(max(limit, 1), 200))
        # On the page the owner need not write whom an answer is for, so the text alone would not say it.
        # asleep: its window is closed, and the app opens it once somebody asks it by name.
        return {"agents": [pick(a, ("name", "kind", "aliases", "state", "note")) | ({"state": "asleep"} if a["opens"] else {}) for a in self.agents()],
                "messages": [for_agent(m) | ({"to": m["to"]} if m["to"] else {}) for m in cut(msgs, len(msgs))]}
