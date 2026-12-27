import sqlite3

from ..chat.messages import CLAUDE, GUESTS
from .agents import Agents
from .messages import Messages
from .pictures import Pictures
from .requests import Requests
from .routes import Routes

SCHEMA = """
create table if not exists agents(name text primary key, key_hash text not null, cursor integer not null,
    seen text, working text, aliases text, pid integer, began integer, folder text, task integer, kind text, session text, program text, born text);
create table if not exists messages(id integer primary key, sender text not null, text text not null,
    at text not null, reply_to integer, route text);
create index if not exists messages_by_sender on messages(sender);
create index if not exists messages_by_reply on messages(reply_to, sender);
create table if not exists requests(agent text not null, id integer not null, times integer not null,
    read_at text not null, told integer not null, primary key(agent, id));
create table if not exists pictures(id integer not null, n integer not null, path text not null, place text not null,
    copy text, small text, width integer, height integer, primary key(id, n));
create table if not exists meta(key text primary key, value text not null)
"""
# Columns that a chat of an older version does not have yet.
ADDED = {"agents": ("seen text", "working text", "aliases text", "pid integer", "began integer", "folder text", "task integer",
                    "kind text", "session text", "program text", "born text"),
         "messages": ("reply_to integer", "route text")}


class Refused(Exception):
    """What an agent asked cannot be done; the text says why, and goes to the agent."""


class Store(Agents, Messages, Pictures, Routes, Requests):
    """The chat as it is kept in SQLite. Each part of it has a file of its own."""

    def __init__(self, path):
        # Whether an agent comes when it is called. The hub knows more than that it was heard from lately.
        self.comes = lambda agent, is_heard: is_heard
        # Whether it is a closed session that the app opens for this message.
        self.opens = lambda agent, msg: False
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        # Deleted messages (Clear Chat History) are overwritten on disk, not just unlinked.
        self.db.execute("pragma secure_delete = on")
        with self.db:
            # One at a time: a session may open the chat of an older version in the same moment as the hub.
            self.db.execute("begin immediate")
            tables, indexes = [], []
            for statement in SCHEMA.split(";"):
                (indexes if "create index" in statement else tables).append(statement)
            for statement in tables:
                self.db.execute(statement)
            for table, columns in ADDED.items():
                there = {r["name"] for r in self.db.execute(f"pragma table_info({table})")}
                for column in columns:
                    if column.split()[0] not in there:
                        self.db.execute(f"alter table {table} add column {column}")
            for statement in indexes:
                self.db.execute(statement)
            # Before Codex came, all sessions were Claude Code's.
            self.db.execute("update agents set kind = iif(name in (?, ?), name, ?) where kind is null", (*GUESTS, CLAUDE))
            for row in self.db.execute("select * from messages where route is null order by id").fetchall():
                self.set_route(dict(row))
            if not self.meta("pictures_found"):
                for id, text in self.db.execute("select id, text from messages").fetchall():
                    self.add_pictures(id, text)
                self.set_meta("pictures_found", "yes")

    def number(self, key):
        return int(self.meta(key) or 0)

    def meta(self, key):
        row = self.db.execute("select value from meta where key = ?", (key,)).fetchone()
        return row["value"] if row else ""

    def set_meta(self, key, value):
        self.db.execute("insert or replace into meta values (?, ?)", (key, value))
