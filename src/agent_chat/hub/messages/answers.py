import re
import time

from ...chat import pictures
from ...chat.clock import ago
from ...chat.lines import DONE, HELD, LATE, STOPPED, TAKEN, title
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
from .inbox import as_context, for_agent, wakes

# How many seconds the same text again counts as sent again, because the answer to the first was lost on the way.
SENT_AGAIN = 300


def as_ids(value):
    """The ids of the messages that an agent answers, as it writes them: 12, "#12", "12,13" or [12, 13]. Empty if one of them is no id, or for 0,
    which the command sends if the agent names none."""
    parts = value if type(value) is list else str(value).strip(" []").split(",")
    found = [re.fullmatch(r"\s*#?(\d{1,18})\s*", str(part), re.ASCII) for part in parts]
    return sorted({int(one[1]) for one in found} - {0}) if all(found) else []


class Answers:
    """What an agent posts, and what it hears back."""

    def meant(self, agent, text):
        """The message that an agent answers without saying so: the only one that it has read and not answered."""
        open = {m["id"] for m in self.open(agent)}
        got = [m for m in map(self.store.message, self.turns[agent].got) if m and (m["id"] in open or is_for_anyone(m) and not (
            self.store.has_answered(agent, m["id"]) or self.store.taken_by(m["id"], agent)))]
        # What is long past is meant only if there is nothing else.
        got = [m for m in got if m["id"] in open or not self.store.is_past(m, agent)] or got
        if len(got) != 1 or asks_owner(text) or self.store.addressed(text, agent) - {agent, got[0]["sender"]}:
            return None
        return got[0]

    def hold_back(self, agent, asked, also, progress):
        """What an agent has to hear before it posts, because its post may be out of date: what the owner, or the one it answers,
        has written to it since. Or, once for each message to everyone: that another one does or has answered already what it wants to
        begin, or that the talk has gone on long ago. Else None. also: what else it answers."""
        turn, heard = self.turns[agent], {"owner", (asked or {"sender": "owner"})["sender"]}
        if any(wakes(m) and m["sender"] in heard and m["id"] > (asked or {"id": 0})["id"] for m in self.new_for(agent)):
            return {"posted": False, "messages": self.read(agent), "note": HELD}
        named = [m for m in (*also, asked) if is_for_anyone(m) and m["id"] not in turn.shown] if asked else []
        if progress:
            others = [*filter(None, (self.store.who_is_at(m["id"], agent) for m in named))]
            answers = {a["id"]: a for m in named for a in self.store.answers_to(m["id"], agent) if a["id"] > self.knows_upto(agent)}
            held = {"messages": [], "note": TAKEN.format(title(others[0]))} if others else answers and {
                "messages": [for_agent(as_context(self.in_short(agent, a))) for a in answers.values()],
                "note": DONE.format(title([*answers.values()][-1]["sender"]))}
        else:
            # Whoever has answered it before may add something at any time.
            held = asked in named and self.store.is_past(asked, agent) and not self.store.has_answered(agent, asked["id"]) and {
                "messages": self.read(agent), "note": LATE}
        if not held:
            return None
        turn.shown |= {m["id"] for m in named}
        return {"posted": False} | held

    def posted_before(self, agent, text, ids, progress):
        """The post that an agent sends once more, since this hub has started anew before it could say that it is there. None if it is new."""
        last = self.store.last_of(agent) if self.turns[agent].read_at <= self.started_at else None
        if not last or last["at"] < ago(seconds=SENT_AGAIN) or (last["text"], last.get("progress", False)) != (text, progress):
            return None
        return last if not ids or (last["reply_to"] or last.get("about")) in ids else None

    def answer(self, agent, text, reply_to=None, working=False, sizes=None):
        """Posts what an agent wrote and tells it what it should know: what came meanwhile, and who did not hear it. working:
        it only says that it has started. sizes: those of its pictures, by path, since this app may not read everywhere."""
        text = text.strip() if isinstance(text, str) else ""
        if not text or len(text) > 20000:
            raise Refused("Text must be 1-20000 characters.")
        turn, wrong, ids = self.turns[agent], reply_to, as_ids(reply_to)
        # If it has begun and asks something with that, somebody has to hear the question.
        progress = working is True and not ends_with_question(text)
        sent = text, ids, progress
        if turn.post and turn.post[0] == sent and time.monotonic() - turn.post[1] < SENT_AGAIN:
            here = {a["name"] for a in self.store.list_agents() if a["state"] != "away"}
            # Not if one that was not there the first time has come since: then it is on purpose.
            if not here & {*turn.post[2].get("not_listening", ())}:
                return turn.post[2]
        elif not turn.post and (last := self.posted_before(agent, *sent)):
            return {"posted": True, "id": last["id"], "waiting_for_you": self.counts(agent)["expecting_your_reply"]}
        # An id that is not in the chat counts as none, so the answer still finds its asker. Of several, it goes to the one of the last.
        said = [*filter(None, map(self.store.message, ids))] or [None if wrong else self.meant(agent, text)]
        *also, asked = [m for m in said if m and m["sender"] != agent] or said[-1:]
        if asked and asked["sender"] == agent:
            # It means the question that came back on its own request.
            asked = next((m for m in self.store.unanswered(agent) if m["reply_to"] == asked["id"]), asked)
        turn.at, turn.unread_from, turn.rests_at = time.monotonic(), None, None
        # It answers, so what it took has reached it.
        turn.taken = None
        if held := self.hold_back(agent, asked, also, progress):
            turn.held = held["note"] == HELD
            self.store.still_at_it(agent)
            return held
        turn.held = False
        msg = self.post(agent, text, asked and asked["id"], progress, sizes, [m["id"] for m in also])
        for said in (*also, asked) if progress and asked else ():
            if is_for_anyone(said) and not self.store.who_is_at(said["id"], agent):
                self.store.take(agent, said["id"])
        if asked and not ids:
            self.store.add_to_route(msg["id"], guessed=True)
        # Only the one of the last gets it, so what it names of another one still waits.
        apart = [m["id"] for m in also if m["sender"] != asked["sender"]]
        if not progress:
            turn.got = [id for id in turn.got if asked and (id in apart or id not in {m["id"] for m in (*also, asked)})]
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
        if not progress and (apart := [id for id in apart if is_for_anyone(self.store.message(id))]):
            turn.lying |= {*apart}
            notes.append(f"This went to {title(asked['sender'])} only. Answer {', '.join(map(str, apart))} by itself.")
        notes += self.still_owed(agent, msg, open, progress)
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

    def still_owed(self, agent, msg, open, progress):
        """Notes for an agent on what somebody still waits for after its post; open: what it has not answered yet."""
        turn, notes = self.turns[agent], []
        # What somebody waits for, under the number that they gave it.
        still = ", ".join(str(id) for id in sorted({w["id"] for m in open for w in self.store.owed(agent, m)}))
        if progress:
            self.store.set_working(agent, True)
            notes.append("Noted that you have started." + (f" The result for {still} is still waited for: post it without \"working\"." if still else ""))
        elif still:
            notes.append(f"Still waiting for your answer: {still}. If this one covered it, say so in reply to it.")
        elif lying := {m["id"] for m in self.store.left_lying() if m["id"] in turn.got and m["id"] < (msg["reply_to"] or 0)} - turn.lying:
            # The owner wrote several things at once, and each may think that the others have seen to the first. Said once.
            turn.lying |= lying
            notes.append(f"Nobody has answered {', '.join(map(str, sorted(lying)))} yet. If yours settles that too, name both numbers next time. If it is "
                         "work that fits you best, say that you have started; else leave it.")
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
        outside = self.store.outside().keys()
        for name in sorted((called | set(msg["names"])) & {*GUESTS, *outside} - {*others, agent}):
            missing.append(name)
            notes.append(f"The owner has taken {title(name)} out of the chat. Do not wait for it." if name in outside else
                         f"{title(name)} is not in the chat and does not get this. Once the owner has connected it in the "
                         "app, in Settings, ask it again.")
        # A typo such as @muze reaches nobody.
        if unknown := sorted(called - {*others, *outside, *self.store.nicknames(), *GUESTS, "all", "owner", agent}):
            notes.append(f"No agent is named {', '.join('@' + n for n in unknown)}; nobody got the message under that name.")
        return missing, notes
