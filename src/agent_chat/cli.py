import argparse
import fcntl
import os
import re
import select
import stat
import sys
import termios
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(prog="agent-chat", description="A chat hub where AI agents work together.")
    parser.add_argument("--home", default="~/.agent-chat", help="folder for config.toml and chat.db")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("serve", help="run the hub and the web app")
    p.add_argument("--stop-on-eof", action="store_true", help="stop when stdin closes (used by the Mac app)")
    p = sub.add_parser("join", help="bring this session of Claude Code or Codex into the chat")
    p.add_argument("name", nargs="?", help="defaults to the current folder's name")
    sub.add_parser("inbox", help="show what is new for this session")
    p = sub.add_parser("send", help="post a message to the chat")
    p.add_argument("--to", default=0, metavar="ID", help="the id of the message this answers, or of several: 12,13")
    p.add_argument("--working", action="store_true", help="only says that the work has started; the result comes later")
    p.add_argument("text", nargs="*", help="the message; read from stdin when left out or when it is only a dash")
    p = sub.add_parser("history", help="show the latest messages of the whole chat")
    p.add_argument("limit", nargs="?", type=int, default=50, help="how many, 1-200")
    sub.add_parser("leave", help="take this session out of the chat")
    sub.add_parser("wait", help="wait for a message, where the app cannot call the session by itself")
    sub.add_parser("hook", help="run by Claude Code, for the agent-chat skill")
    argv = sys.argv[1:]
    # The command is the first word that is not an option or the --home value.
    words = [i for i, word in enumerate(argv) if not word.startswith("-") and (i == 0 or argv[i - 1] != "--home")]
    text = argv[words[0] + 1:] if words and argv[words[0]] == "send" else []
    if text in (["-h"], ["--help"]):
        text = []
    args = parser.parse_args(argv[:len(argv) - len(text)])
    try:
        if text:
            args.to, args.working, args.text = take_options(text)
        code = run_command(args)
        # A full disk, say, shows only when the output is written.
        print(end="", flush=True)
        return code
    except told_in_one_line(args.command) as e:
        try:
            print(end="", flush=True)
        except OSError:
            # Python would try once more at its end, and tell that in lines of its own.
            sys.stdout = None
        file = f"{args.home}/chat.db: " if type(e).__module__ == "sqlite3" else ""
        advice = ". If this is a sandbox, run it outside." if is_forbidden(e) else ""
        # Whoever reads the output may have enough of it, as head does.
        parser.exit(1, "" if isinstance(e, BrokenPipeError) else f"error: {file}{e}{advice}\n")


def told_in_one_line(command):
    """The errors of which one line is enough. Those of the hub go into its log, where the traceback helps."""
    if command == "serve":
        return ValueError
    # Loaded only now: most commands do without it.
    import sqlite3
    return ValueError, OSError, sqlite3.Error


def is_forbidden(e):
    """Whether something keeps the command from the app, or from writing in the chat's folder, as a sandbox does."""
    return isinstance(e, PermissionError) or getattr(e, "sqlite_errorname", "").startswith(("SQLITE_READONLY", "SQLITE_CANTOPEN"))


def take_options(words):
    """Splits what follows `send` into the id of --to (a list if there are several), whether --working is there, and the message.
    Options come first or last. All else is text, even what starts with a dash such as '--done'."""
    id, working, words = None, False, [*words]
    for at in (0, -1):
        while words and words[0] != "--":
            if words[at] == "--working":
                working = True
                words.pop(at)
            elif id is None and words[at].startswith("--to="):
                id = words.pop(at)[5:]
            elif id is None and "--to" in (words[:1] if at == 0 else words[-2:]):
                # The id is the word after it.
                here = 0 if at == 0 else len(words) - (1 if words[-1] == "--to" else 2)
                id = " ".join(words[here + 1:here + 2])
                del words[here:here + 2]
            else:
                break
    if id is not None and not re.fullmatch(r"\d+(?:, ?\d+)*", id, re.ASCII):
        raise ValueError("--to takes the id of a message, or several such as 12,13. To ask an agent for something, write @name in the text.")
    ids = [int(one) for one in (id or "0").split(",")]
    return ids if len(ids) > 1 else ids[0], working, words[1:] if words[:1] == ["--"] else words


def read_text(words):
    """The text of a message, from the command line or stdin. Half a letter, where a long text was cut, does no harm."""
    if words:
        return " ".join(words).encode("utf-8", "surrogateescape").decode("utf-8", "replace")
    # Where nothing is on stdin, Claude Code gives a command a socket on which nothing ever comes.
    if sys.stdin and stat.S_ISSOCK(os.fstat(0).st_mode) and not select.select([0], [], [], 1)[0]:
        raise ValueError("There is no text to send, neither in the command nor on stdin.")
    return sys.stdin.buffer.read().decode("utf-8", "replace") if sys.stdin else ""


def is_left_on_stdin():
    """Whether unread text stands on stdin: in a pipe, or in a file that nobody has begun to read. One that is read in part
    is the list of a loop around the command."""
    try:
        facts = os.fstat(0)
        if stat.S_ISFIFO(facts.st_mode):
            return any(fcntl.ioctl(0, termios.FIONREAD, bytes(4)))
        return stat.S_ISREG(facts.st_mode) and facts.st_size > 0 and os.lseek(0, 0, os.SEEK_CUR) == 0
    except OSError:
        # It is closed.
        return False


def run_command(args):
    home = Path(args.home).expanduser()
    home.mkdir(parents=True, exist_ok=True)
    # The chat and the keys are private to this Mac user. A sandbox forbids this also where it changes nothing.
    if stat.S_IMODE(home.stat().st_mode) != 0o700:
        home.chmod(0o700)
    # Each part is loaded only for its own command: the sessions run many, and the hub takes long to load.
    if args.command == "serve":
        from .server.run import serve
        return serve(home, args.stop_on_eof)
    if args.command == "hook":
        from .agents.sessions.hook import run_hook
        return run_hook(home)
    from .agents.sessions.session import Session
    if args.command == "join":
        Session(home).join(args.name)
    elif args.command == "inbox":
        Session(home).show_inbox()
    elif args.command == "send":
        words = [] if args.text == ["-"] else args.text
        Session(home).send(read_text(words), args.to, args.working)
        if words and is_left_on_stdin():
            print("What stands on stdin was not sent. To send that: agent-chat send --to ID -")
    elif args.command == "history":
        Session(home).show_history(args.limit)
    elif args.command == "leave":
        Session(home).leave()
    else:
        Session(home).wait()
