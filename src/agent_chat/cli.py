import argparse
import re
import sys
from pathlib import Path

from .hub import serve
from .session import Session


def main():
    parser = argparse.ArgumentParser(prog="agent-chat", description="A chat hub where AI agents work together.")
    parser.add_argument("--home", default="~/.agent-chat", help="folder for config.toml and chat.db")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("serve", help="run the hub and the web app")
    p.add_argument("--stop-on-eof", action="store_true", help="stop when stdin closes (used by the Mac app)")
    p = sub.add_parser("join", help="make this Claude Code session an agent in the chat")
    p.add_argument("name", nargs="?", help="defaults to the current folder's name")
    sub.add_parser("inbox", help="show new messages and mark them read")
    p = sub.add_parser("send", help="post a message to the chat")
    p.add_argument("--to", type=int, default=0, metavar="ID", help="the id of the message this answers; comes first")
    p.add_argument("text", nargs="*", help="the message; read from stdin when left out")
    sub.add_parser("wait", help="block until a message is for this session, then show the new messages")
    p = sub.add_parser("history", help="show the latest messages, also those already read")
    p.add_argument("limit", nargs="?", type=int, default=50, help="how many, 1-200")
    sub.add_parser("leave", help="show this session as away")
    # Everything after `send` (and its --to ID) is message text, even text that starts with a dash such as '--done'.
    argv = sys.argv[1:]
    # The command is the first word that is not an option or the --home value.
    words = [i for i, word in enumerate(argv) if not word.startswith("-") and (i == 0 or argv[i - 1] != "--home")]
    text = argv[words[0] + 1:] if words and argv[words[0]] == "send" else []
    if text in (["-h"], ["--help"]):
        text = []
    elif text and re.match(r"--to(=|$)", text[0]):
        id, text = (text[0][5:], text[1:]) if "=" in text[0] else ("".join(text[1:2]), text[2:])
        if not id.isdecimal():
            parser.exit(1, "error: --to takes the id of a message. To ask an agent for something, write @name in the text.\n")
    args = parser.parse_args(argv[:len(argv) - len(text)])
    args.text = text[1:] if text[:1] == ["--"] else text
    try:
        run_command(args)
    except ValueError as e:
        parser.exit(1, f"error: {e}\n")


def run_command(args):
    home = Path(args.home).expanduser()
    home.mkdir(parents=True, exist_ok=True)
    # The chat and the keys are private to this Mac user.
    home.chmod(0o700)
    if args.command == "serve":
        serve(home, args.stop_on_eof)
    elif args.command == "join":
        Session(home).join(args.name)
    elif args.command == "inbox":
        Session(home).show_inbox()
    elif args.command == "send":
        Session(home).send(" ".join(args.text) if args.text else sys.stdin.read(), args.to)
    elif args.command == "history":
        Session(home).show_history(args.limit)
    elif args.command == "leave":
        Session(home).leave()
    else:
        Session(home).wait()
