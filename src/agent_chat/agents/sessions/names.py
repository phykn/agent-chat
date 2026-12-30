"""Which name a session gets in the chat: that of its folder, in Latin letters, unless another one has it."""
import fcntl
import re
import unicodedata
from pathlib import Path

# Hangul in Latin letters: a syllable begins with one of the first, goes on with one of the second and ends with one of the third.
FIRST = "g kk n d tt r m b pp s ss  j jj ch k t p h".split(" ")
SECOND = "a ae ya yae eo e yeo ye o wa wae oe yo u wo we wi yu eu ui i".split(" ")
THIRD = " k k k n n n t l k m l l l p l m p p t t ng t t k t p t".split(" ")


def in_latin(text):
    def spell(char):
        n = ord(char) - ord("가")
        return FIRST[n // 588] + SECOND[n % 588 // 28] + THIRD[n % 28] if 0 <= n < 11172 else char
    return "".join(map(spell, unicodedata.normalize("NFC", text)))


def is_waiting(key_path):
    """Whether an `agent-chat wait` holds the lock on this key."""
    with open(key_path) as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def busy_names(store, home, pid=None):
    """The names of agents that are there: heard from lately, open in Codex or, while the app is closed, waiting. The name of
    a Claude Code that only sits open is free. What this same Claude Code (pid) used before /clear is its own."""
    from ...chat.messages import CODEX, GUESTS
    from ...store.agents import RESERVED
    from .codex import is_open
    rows = store.rows()
    mine = {r["name"] for r in rows if pid and r["pid"] == pid and r["kind"] != CODEX}
    keys = [path for path in (home / "sessions").glob("*") if not path.suffix]
    waiting = {store.find_agent(path.read_text()) for path in keys if is_waiting(path)} - {None}
    open_here = {r["name"] for r in rows if r["kind"] == CODEX and r["key_hash"] and is_open(r)}
    return ({a["name"] for a in store.list_agents() if a["state"] != "away"} | waiting | open_here) - mine | {*GUESTS, *RESERVED}


def project(folder):
    # Claude Code keeps worktrees in <project>/.claude/worktrees, under made-up names.
    return re.sub(r"/\.claude/worktrees/.*", "", str(folder))


def pick_name(store, home, folder, kind, pid=None):
    from ...chat.messages import CODEX
    folder = project(folder)
    base = re.sub(r"[^a-z0-9_]+", "-", in_latin(Path(folder).name).lower()).strip("-")[:28].strip("-") or kind
    out = store.outside()
    rows = out | {r["name"]: r for r in store.rows()}
    if base in rows and rows[base]["kind"] not in (kind, None) and rows[base]["folder"] == folder:
        # Claude Code and Codex work in the same project.
        base = f"{base[:22].strip('-')}-{kind}"
    # The next session in a folder goes on for the last one; one of another project or program with the same name does not. Nor does
    # one in another window if the owner has sent the last one out, or they could not bring it back.
    taken = busy_names(store, home, pid) | {name for name, r in rows.items() if r["folder"] not in (None, folder) or r["kind"] != kind
                                            or name in out and not (pid and r["pid"] == pid and kind != CODEX)}
    name, n = base, 2
    while name in taken:
        name, n = f"{base}-{n}", n + 1
    return name
