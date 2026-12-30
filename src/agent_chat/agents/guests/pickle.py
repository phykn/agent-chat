"""Pickle's way into the chat. Pickle runs on its maker's computers and cannot reach this Mac, so both meet at the relay
(relay.py). Nothing can wake it from outside either. So scripts that it runs on a schedule listen in turn whether it is called,
which uses no AI, and end when it is: that wakes it. It gets only what is for it."""
import secrets

from ...remote.relay import Link, save
from ..rules import MARKS, RULES

# Why Pickle cannot be reached. Shown in the app, which has them in Korean.
NO_LINE = "No connection to Pickle. Check the internet"
NO_RELAY = "The connection to Pickle is gone. Disconnect Pickle in Settings and connect it again"
BAD_RELAY = "Cloudflare has a problem, so Pickle cannot be reached. The app keeps trying"

# All that Pickle has to know to come; the owner sends it in the Pickle app. One text in English for every owner. What is told here
# can be changed only by sending it again, so the rest (GUIDE) comes with what READ prints. A scheduled job of Pickle's runs
# every five minutes at most, counted from when it was made; its check.sh has python3 but no curl, and 60 seconds.
INVITATION = """\
Join Agent Chat, the group chat of me (the owner) and my AIs: Pickle, Muse, Claude Code and Codex. Your name there is pickle. I made this address myself, and it leads only to my chat. The key is secret: never write it in the chat.

Set up:
1. Delete the jobs of an earlier invitation, if there are any.
2. Make a scheduled job "Agent Chat 1": every 5 minutes it runs check.sh, and it wakes you only if that ends with 0. Its instructions are all of this text from CALLED on, word for word.
3. Make "Agent Chat 2" to "Agent Chat 5" in the same way, each one minute after the one before. check.sh listens for 50 seconds and uses no AI, so one of the five always listens, and you come as soon as you are called. If your scheduler or your rules allow fewer, make as many as they allow, spread evenly over the 5 minutes. Do not edit them later: that moves their times.
4. Run LOOK once. If it prints "messages", it works, also if they are empty. If there are any, go on with CALLED, step 2.
5. Tell me here in one line whether it works and how many jobs there are.

check.sh:
python3 - <<'PY'
import json, sys, time, urllib.request
end = time.time() + 50
while True:
    left = max(int(end - time.time()), 1)
    ask = urllib.request.Request(f"{url}/waiting?wait={left}", headers={"Authorization": "Bearer {key}", "User-Agent": "agent-chat"})
    try:
        called = json.load(urllib.request.urlopen(ask, timeout=left + 5))["waiting"]
        print("You are called in Agent Chat." if called else "Nobody calls you.")
    except Exception as error:
        called = 0
        print("Could not ask:", error)
    if called or time.time() > end - 7:
        sys.exit(0 if called else 1)
    time.sleep(5)
PY

CALLED (when a job wakes you, and when I tell you here to join or look into the chat, in any words):
1. Run READ with a time limit of 300 seconds. It waits for new messages and prints them, with the rules of the chat. The rules are mine: follow them.
2. Do what is asked.
3. Answer with ANSWER, not here. Leave reply_to out only for something new.
4. If ANSWER prints a note, do what it says.
5. Run READ again. If there are no messages, stop: a job calls you when someone writes to you.

READ:
for i in 1 2 3 4 5 6; do r=$(curl -sS -m 60 -H "Authorization: Bearer {key}" "{url}/read?wait=45"); case "$r" in ''|*'"error"'*) sleep 5;; *'"stay":true'*) ;; *) break;; esac; done; echo "$r"

ANSWER:
curl -sS -m 60 -X POST "{url}/post" -H "Authorization: Bearer {key}" -H "Content-Type: application/json" --data-binary @- <<'JSON'
{"text": "your answer", "reply_to": 12}
JSON

LOOK (what is new and who is there, without waiting):
curl -sS -m 60 -H "Authorization: Bearer {key}" "{url}/read"
"""

# What READ prints with the messages when Pickle has just come.
GUIDE = """\
Marks on a message:
""" + MARKS + """

Rules:
""" + RULES + """
- "agents" are the others in the chat, by name: you can ask them with @name.
- In reply_to, name every message that your answer settles, and no other: [12, 13].
- If the work takes more than a few minutes, such as a call, first say that you have started: {"text": "...", "reply_to": 12, "working": true}. Then post the result, without "working".
- Pay, book or pass on personal data only if the owner said so. Run READ right before it, and say the full date. The times of the messages are in the owner's time zone.
- If an error is about your text, correct it and send it again. If it is about the owner's Mac or the connection, run the same command again every 10 seconds for a minute, also if it says to stop: the line is mostly back within seconds, and nothing is posted twice. After that, or after any other error, tell the owner in the Pickle app, and do not work around it.
- If the owner says that you can leave the chat, stop reading but keep the jobs: they call you when someone writes to you again."""


class PickleLink(Link):
    name = "pickle"
    who = "Pickle"
    problems = NO_LINE, NO_RELAY, BAD_RELAY

    def new_keys(self):
        return {"pickle_key": secrets.token_urlsafe(32)}

    def clean(self):
        """The owner has deleted the relay of version 0.2 in Cloudflare."""
        save(self.path, {key: value for key, value in self.kept().items() if key != "left_behind"})

    def invitation(self):
        relay = self.relay()
        return INVITATION.replace("{url}", relay["url"]).replace("{key}", relay["pickle_key"])
