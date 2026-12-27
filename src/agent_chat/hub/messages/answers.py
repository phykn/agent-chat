import re
import time

from ...chat import pictures
from ...chat.lines import ANSWERED, HELD, STOPPED, title
from ...chat.messages import (
    GUESTS,
    HUB,
    MUSE,
    PICKLE,
    asks_owner,
    ends_with_question,
    is_for_anyone,
    mentions,
)
from ...store import Refused
from .inbox import for_agent, wakes

# How many seconds the same text again counts as sent again, because the answer to the first was lost on the way.
SENT_AGAIN = 300


def as_id(value):
    """The id of a message as an agent writes it: 12, "12" or "#12". 0 if it is none."""
    found = re.fullmatch(r"\s*#?(\d{1,18})\s*", str(value), re.ASCII) if type(value) in (int, str) else None
    return int(found[1]) if found else 0


class Answers:
    """What an agent posts, and what it hears back."""

    def meant(self, agent, text):
        """The message that an agent answers without saying so: the only one that it has read and not answered."""
        open = {m["id"] for m in self.open(agent)}
        got = [m for m in map(self.store.message, self.turns[agent].got) if m and (m["id"] in open or is_for_anyone(m) and not (
            self.store.has_answered(agent, m["id"]) or self.store.taken_by(m["id"], agent)))]
        if len(got) != 1 or asks_owner(text) or self.store.addressed(text, agent) - {agent, got[0]["sender"]}:
            return None
        return got[0]

    def hold_back(self, agent, asked, progress):
        """What an agent has to read before it posts, because its post may be out of date: what the owner, or the one it
        answers, has written to it since; or that somebody else has answered what the owner said to everyone. Else None."""
        turn, heard = self.turns[agent], {"owner", (asked or {"sender": "owner"})["sender"]}
        if any(wakes(m) and m["sender"] in heard and m["id"] > (asked or {"id": 0})["id"] for m in self.new_for(agent)):
            return {"posted": False, "messages": self.read(agent), "note": HELD}
        first = asked and not progress and is_for_anyone(asked) and self.store.first_answer(asked["id"], agent)
        if first and first["id"] not in turn.shown:
            turn.shown.add(first["id"])
            return {"posted": False, "messages": [for_agent(first | {"expects_your_reply": False})], "note": ANSWERED.format(title(first["sender"]))}
        return None

    def answer(self, agent, text, reply_to=None, working=False, sizes=None):
        """Posts what an agent wrote and tells it what it should know: what came meanwhile, and who did not hear it. working:
        it only says that it has started. sizes: those of its pictures, by path, since this app may not read everywhere."""
        text = text.strip() if isinstance(text, str) else ""
        if not text or len(text) > 20000:
            raise Refused("Text must be 1-20000 characters.")
        turn, wrong, reply_to = self.turns[agent], reply_to, as_id(reply_to)
        # If it has begun and asks something with that, somebody has to hear the question.
        progress = working is True and not ends_with_question(text)
        sent = text, reply_to, progress
        if turn.post and turn.post[0] == sent and time.monotonic() - turn.post[1] < SENT_AGAIN and "not_listening" not in turn.post[2]:
            # Sent again after the connection broke on the way back; or on purpose, to somebody who was not there the first time.
            return turn.post[2]
        # An id that is not in the chat counts as none, so the answer still finds its asker.
        asked = self.store.message(reply_to) or (None if wrong else self.meant(agent, text))
        if asked and asked["sender"] == agent:
            # It means the question that came back on its own request.
            asked = next((m for m in self.store.unanswered(agent) if m["reply_to"] == reply_to), asked)
        turn.at, turn.unread_from, turn.rests_at = time.monotonic(), None, None
        if held := self.hold_back(agent, asked, progress):
            turn.held = True
            self.store.still_at_it(agent)
            return held
        turn.held = False
        msg = self.post(agent, text, asked and asked["id"], progress, sizes)
        if not progress:
            turn.got = [id for id in turn.got if asked and id != asked["id"]]
        if msg.get("polite") and msg["names"]:
            self.post(HUB, STOPPED, msg["id"])
        # It may have found the message in the history; then it has read it, and nothing calls it for that again.
        if msg["reply_to"] and msg["reply_to"] > self.store.cursor(agent):
            if not any(wakes(m) and m["id"] < msg["reply_to"] for m in self.mark_replies(agent, self.store.read_new(agent))):
                self.store.mark_read(agent, msg["reply_to"])
            self.scored.pop(agent, None)
        # Saves the agent a check: what came while it worked is read next, and 0 means it is done.
        result = {"posted": True, "id": msg["id"], "waiting_for_you": self.counts(agent)["expecting_your_reply"]}
        open = self.open(agent)
        others = {a["name"]: a for a in self.agents() if a["name"] != agent}
        named = [a for a in others.values() if a["name"] in msg["names"] or "all" in msg["names"]]
        notes = []
        if not self.is_pickle_quick and any(a["name"] == PICKLE and a["state"] == "listening" and not self.is_here(PICKLE) for a in named):
            notes.append("Pickle comes within about five minutes.")
        if wrong and not asked:
            notes.append(f"There is no message {str(wrong)[:20]} to answer.")
        if busy := [a["name"] for a in named if a["state"] == "working"]:
            notes.append(f"{', '.join(busy)} is at work and gets this after that.")
        notes += self.still_owed(agent, msg, asked, open, progress)
        turn.done = not progress and not open and not result["waiting_for_you"]
        if turn.done and agent in GUESTS:
            # The end of its turn may not show here. A session tells.
            self.store.set_working(agent, False)
        missing, why = self.not_listening(agent, msg, others, named)
        if missing:
            result["not_listening"] = missing
        notes += why
        # A remark on what an agent said does not call it.
        about = self.store.before(msg)
        if not progress and about and about["sender"] in others and not mentions(text) and not msg["answers"]:
            notes.append(f"This calls nobody. If you want something from {about['sender']}, write @{about['sender']}.")
        if agent == MUSE and (shown := pictures.find(text)):
            notes.append(f"The app shows the owner {', '.join(shown)}.")
        if notes:
            result["note"] = " ".join(notes)
        turn.post = sent, time.monotonic(), result
        self.tell_app()
        return result

    def still_owed(self, agent, msg, asked, open, progress):
        """Notes for an agent on what somebody still waits for after its post; open: what it has not answered yet."""
        notes = []
        # What somebody waits for, under the number that they gave it.
        still = ", ".join(str(id) for id in sorted({w["id"] for m in open for w in self.store.owed(agent, m)}))
        if progress:
            self.store.set_working(agent, True)
            if asked and is_for_anyone(asked):
                if other := self.store.taken_by(asked["id"], agent):
                    notes.append(f"{title(other)} is at this already. Leave it to that one, or settle with it who does what.")
                self.store.take(agent, asked["id"])
            notes.append("Noted that you have started." + (f" The result for {still} is still waited for: post it without \"working\"." if still else ""))
        elif still:
            notes.append(f"Still waiting for your answer: {still}. If this one covered it, say so in reply to it.")
        if covered := msg.get("covers"):
            notes.append(f"This counts as your answer to {', '.join(map(str, covered))} as well. If something of that is not done, go on with it and answer it.")
        return notes

    def not_listening(self, agent, msg, others, named):
        """Who does not hear a post, and notes on that. Its sender learns it at once, instead of waiting."""
        away = [a for a in named if a["state"] == "away" and not (a["opens"] and self.opens(self.store.row(a["name"]), msg))]
        missing, notes, called = [], [], mentions(msg["text"])
        if away and ("all" not in msg["names"] or len(away) == len(named)):
            missing = [a["name"] for a in away]
            why = "".join(f" ({a['note']})" for a in away if a.get("note"))
            notes.append(f"{', '.join(missing)} is not here now{why} and gets your message when it is back; do not wait for an answer.")
        for guest in GUESTS:
            if guest in called | set(msg["names"]) and guest not in others and guest != agent:
                missing.append(guest)
                notes.append(f"{title(guest)} is not in the chat and does not get this. Once the owner has connected it in the "
                             "app, in Settings, ask it again.")
        # A typo such as @muze reaches nobody.
        if unknown := sorted(called - {*others, *self.store.nicknames(), *GUESTS, "all", "owner", agent}):
            notes.append(f"No agent is named {', '.join('@' + n for n in unknown)}; nobody got the message under that name.")
        return missing, notes
