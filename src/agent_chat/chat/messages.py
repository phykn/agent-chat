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
# What is nothing but thanks or praise calls nobody: one word of the first kind, and all others of the second. A nod beside it may mean yes.
THANKS = re.compile(
    r"(?:고마(?:워|웠어)|감사(?:해|드려)|(?:수고|고생)(?:해|했어|하셨어|많았어)|잘했어|완벽해|훌륭해|대단해|멋져|귀여워|예뻐|웃겨|재밌어)요?|"
    r"(?:고맙|잘했|완벽하|훌륭하|대단하|멋지|멋있|귀엽|예쁘|웃기|재밌|최고|대박이?|짱이?)(?:다|네|네요|야|예요)|(?:고맙습|감사합|감사드립|완벽합)니다|"
    r"(?:수고|고생)(?:했다|하셨습니다)?|수고하세요|감사|최고|완벽|대박|짱|굿|나이스|땡큐|ㄱㅅ|ㄳ|역시|감동(?:적?이(?:야|다|에요|네요?)|받았(?:다|어요?))?|"
    r"thanks|thank|thx|great|perfect|awesome|amazing|excellent|nice|cute|funny|bravo")
# What says one of the first in several words.
GREAT = re.compile(r"\bwell done\b|\bgood (?:job|work)\b|빨리(?= [가-힣]*줘서)|"
                   r"\bthank(?:s| you)(?: (?:so|very) much)? (?:again|for (?:(?:the|your|all|all the|all your) )?\w+(?: (?:it|this|them))?)\b")
AROUND_THANKS = re.compile(
    r"정말|진짜|너무|아주|완전|다|다들|모두|여러분|[얘애]들아|덕분에|덕분이야|오늘|오늘도|항상|많이|많았어요?|많으셨(?:어요|습니다)|이거|그거|나|잘|받았어요?|[가-힣]*줘서|"
    r"아+|와+|우와|오+|ㅋ+|ㅎ+|푸?하하+|you|so|very|really|much|all|everyone|both|guys|folks|team|job|work|a|lot|oh|wow|lol|haha|that|it|this|is|was|s|"
    + "|".join(rf"{name}[야아님]?" for names in NICKNAMES.values() for name in names))
NOD = re.compile(r"네|넵|예|응|그래요?|ㅇㅇ|ㅇㅋ|오케이|오키|좋(?:아|네)요?|좋다|알[겠았]어요?|알겠습니다|ok|okay|yes|yep|yeah|sure|good|fine|cool")
# Laughter, smiles, hearts and applause call nobody either, if there is nothing else but tears of laughter. Other signs may mean
# yes, no or stop.
LAUGHTER = re.compile(r"[ㅋㅎ]+|푸?([하헤호히])\1+|\ba?(?:ha|he){2,}h?\b|\blo+l\b|\blmao\b|\^[_-]?\^|"
                      r"[\u263a\u2665\u2764\U0001f389\U0001f44f\U0001f493\U0001f495-\U0001f49c\U0001f600-\U0001f606\U0001f60a\U0001f60d\U0001f923\U0001f970\U0001f973]")
BESIDE_LAUGHTER = " \t\n.,!~;\u2026ㅠㅜ\ufe0f\u200d\U0001f3fb\U0001f3fc\U0001f3fd\U0001f3fe\U0001f3ff"
# After a nickname that opens a message: nothing more of the word but -ya, -a or -nim, which call someone in Korean; and no "pickle.load".
CALLING = r"[\uc57c\uc544\ub2d8]?(?![\w'\u2019-]|\.\w)"
WORD = r"[^\W_ㅠㅜ]+"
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


def is_thanks(text, is_open=False):
    """Whether a message only thanks, praises or laughs. In doubt it does not: a request must never pass for that. is_open: something may
    wait for a yes, and "ok, thanks" may be one."""
    text = GREAT.sub("great", MENTION.sub(" ", text.lower()))
    rest = LAUGHTER.sub(" ", text)
    if rest != text and not re.sub(WORD, lambda word: "" if AROUND_THANKS.fullmatch(word[0]) else word[0], rest).strip(BESIDE_LAUGHTER):
        return True
    words = re.findall(WORD, rest)
    return not is_question(text) and len(words) <= 12 and any(map(THANKS.fullmatch, words)) and all(
        THANKS.fullmatch(w) or AROUND_THANKS.fullmatch(w) or not is_open and NOD.fullmatch(w) for w in words)


def mentions(text):
    """The names after an @, outside code and quotes, whether or not somebody has them."""
    return set(MENTION.findall(QUOTED.sub(" ", text.lower())))


def asks_owner(text):
    """Whether a message turns to the owner by name and asks: then no agent has to answer it."""
    return "owner" in mentions(text) and is_question(text)


def is_for_anyone(msg):
    """Whether the owner says this to nobody in particular. Everyone gets it and may answer."""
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


def is_to(msg, agent):
    """Whether msg goes to this agent itself, and not just to everyone."""
    return agent in (*msg["names"], *msg["answers"], *msg["to"])


def concerns(msg, agent):
    """Whether msg is for this agent or goes back to it. It is handed nothing else: the rest would only fill its memory, and
    what Muse and Pickle read leaves this Mac."""
    return is_to(msg, agent) or is_to(msg, "all") or is_for_anyone(msg)


def asks(msg, agent):
    """Whether what the agent says in reply to msg is an answer that its sender waits for: msg wants something from it,
    or asks it back without a name."""
    return wants(msg, agent) or (
        not msg["names"] and not msg.get("polite") and agent in msg["answers"] and is_question(msg["text"]))


def is_request(msg):
    """Whether msg wants something from anyone."""
    return is_question(msg["text"]) or any(wants(msg, name) for name in msg["names"])
