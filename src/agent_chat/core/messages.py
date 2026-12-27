"""Who the AIs of the chat are, and what a message says: whom it names, whether it asks or only thanks, and for whom it is."""
import re

# The AIs of the chat, all on the same level, and what the owner calls them. There is one Muse and one Pickle, whose names are
# these; of the other two each session is one, and the nickname means every one that is there.
MUSE, PICKLE, CLAUDE, CODEX = "muse", "pickle", "claude", "codex"
GUESTS = (MUSE, PICKLE)
NICKNAMES = {MUSE: ("muse", "뮤즈"), PICKLE: ("pickle", "피클"), CLAUDE: ("claude", "클로드"), CODEX: ("codex", "코덱스")}
# Signs the lines the hub itself writes in the chat. No agent can have this name.
HUB = "Agent Chat"
# The lookbehind keeps e-mail addresses such as x@all.com from waking agents; other scripts may touch the @.
MENTION = re.compile(r"(?<![A-Za-z0-9_./])@([a-z0-9_-]+)")
# Text in code or quotes never names anyone: a pasted log or a quoted message must not wake agents.
QUOTED = re.compile(r"```.*?(?:```|\Z)|~~~.*?(?:~~~|\Z)|`[^`\n]*`|^[ \t]*>[^\n]*", re.S | re.M)
# A question mark after a word, not the one inside a web address.
QUESTION = re.compile(r"[?\uff1f](?![A-Za-z0-9_/=&%-])")
# A question that only ends a message politely: nobody has to answer it.
CLOSING = re.compile(r"(?<!\S)(?:더|또|다른)\s+(?:필요한|궁금한|도와|도울|부탁|시키)[^.!?\n]{0,24}[?\uff1f]|\banything else\b[^.!?\n]{0,40}\?", re.I)
# What is nothing but thanks or praise calls nobody: one word of the first kind, and all others of the second.
THANKS = re.compile(r"고마(?:워|워요|웠어|웠어요)|고맙(?:다|습니다|네|네요)|감사(?:해|해요|합니다|드려요|드립니다)?|땡큐|수고(?:해|해요|하세요|했어|했어요|했다|하셨어요|하셨습니다|많았어|많았어요)?|"
                    r"잘했(?:어|어요|다|네|네요)|최고(?:야|다|예요|네|네요)?|완벽(?:해|해요|하다|하네|하네요|합니다)?|굿|나이스|thanks|thank|thx|great|perfect|awesome|excellent|nice|bravo")
AROUND_THANKS = re.compile(r"정말|진짜|너무|아주|다들|모두|역시|덕분에|덕분이야|오늘|오늘도|와+|우와|오+|ㅋ+|ㅎ+|you|so|very|really|much|all|everyone|job|work|a|lot|oh|wow|that|it|this|is|was|s")
# After a nickname that opens a message: nothing more of the word but -ya, -a or -nim, which call someone in Korean; and no "pickle.load".
CALLING = r"[\uc57c\uc544\ub2d8]?(?![\w'\u2019-]|\.\w)"
# A line of a list.
ITEM = re.compile(r"\s*(?:[-*\u2022]|\d{1,2}[.)])\s")


def is_question(text):
    return bool(QUESTION.search(QUOTED.sub(" ", text)))


def ends_with_question(text):
    """Whether a message leaves a question open. One further up in a report ("Why did it fail? The port was taken.") does
    not count, and neither does "anything else?". What there is to choose from may follow as a list."""
    lines = CLOSING.sub(" ", QUOTED.sub(" ", text)).strip().split("\n")
    while len(lines) > 1 and (not lines[-1].strip() or ITEM.match(lines[-1]) and not QUESTION.search(lines[-1])):
        lines.pop()
    last = "\n".join(lines).strip().split("\n\n")[-1]
    asked = [m.end() for m in QUESTION.finditer(last)]
    return bool(asked) and len(last) - asked[-1] <= 160


def is_thanks(text):
    """Whether a message only thanks or praises. In doubt it does not: a request must never pass for that."""
    words = re.findall(r"[^\W_]+", MENTION.sub(" ", text.lower().replace("well done", "great")))
    return len(words) <= 12 and any(map(THANKS.fullmatch, words)) and all(THANKS.fullmatch(w) or AROUND_THANKS.fullmatch(w) for w in words)


def mentions(text):
    """The names after an @, outside code and quotes, whether or not somebody has them."""
    return set(MENTION.findall(QUOTED.sub(" ", text.lower())))


def asks_owner(text):
    """Whether a message turns to the owner by name and asks: then no agent has to answer it."""
    return "owner" in mentions(text) and is_question(text)


def is_for_anyone(msg):
    """Whether the owner says this to nobody in particular. Everyone gets it, and one answer is enough."""
    return msg["sender"] == "owner" and not msg["to"]


def is_for(msg, agent):
    """Whether msg speaks to this agent. What the owner says without a name is for the one whose question it
    answers, else for everyone."""
    return bool({agent, "all"} & set(msg["names"])) or (
        msg["sender"] == "owner" and not msg["names"] and (agent in msg["to"] or not msg["to"]))


def gives(msg, agent):
    """Whether msg only hands the agent what it asked for ("@web here is the logo"), and wants nothing back."""
    return bool(msg["reply_to"]) and agent in msg["answers"] and not is_question(msg["text"])


def wants(msg, agent):
    """Whether msg wants something from this agent."""
    return is_for(msg, agent) and not gives(msg, agent) and not msg.get("polite") and not msg.get("thanks")


def concerns(msg, agent):
    """Whether msg is for this agent or goes back to it. It is handed nothing else: the rest would only fill its memory, and
    what Muse and Pickle read leaves this Mac."""
    return bool({agent, "all"} & {*msg["names"], *msg["answers"], *msg["to"]}) or is_for_anyone(msg)


def asks(msg, agent):
    """Whether what the agent says in reply to msg is an answer that its sender waits for: msg wants something from it,
    or asks it back without a name."""
    return wants(msg, agent) or (
        not msg["names"] and not msg.get("polite") and agent in msg["answers"] and is_question(msg["text"]))


def is_request(msg):
    """Whether msg wants something from anyone."""
    return is_question(msg["text"]) or any(wants(msg, name) for name in msg["names"])
