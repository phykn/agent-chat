"""What the hub answers to the `agent-chat` command of the sessions of Claude Code and Codex, over a socket in the chat's folder."""
import asyncio
import json

from ..store import Refused


async def serve_session(hub, reader, writer):
    """Answers one call of the `agent-chat` command: a line of JSON comes in, one goes out. A hub that is about to end says
    nothing, and the command asks the next one."""
    try:
        asked = json.loads(await reader.readline())
        answering = asyncio.create_task(answer_session(hub, **asked))
        # Nothing more comes from the other end, except its end: then nobody waits for the answer any more.
        ended = asyncio.create_task(reader.read())
        await asyncio.wait({answering, ended}, return_when=asyncio.FIRST_COMPLETED)
        ended.cancel()
        if not answering.done():
            answering.cancel()
        elif (answer := answering.result()) is not None:
            try:
                writer.write(json.dumps(answer).encode() + b"\n")
                await writer.drain()
            except OSError:
                if answer.get("expecting_your_reply"):
                    # It ended in this very moment, so nobody heard the call.
                    hub.called(hub.store.find_agent(asked["key"]), None)
    except (OSError, ValueError, TypeError, KeyError):
        # Broken off, or not a call of ours.
        pass
    finally:
        writer.close()


async def answer_session(hub, command, key, folder="", pid=None, program=None, **asked):
    try:
        if command == "wait" and hub.store.is_sent_out(key):
            return await hub.wait_outside(key, pid)
        if pid:
            # A resumed session runs in a new process, and maybe in another program.
            hub.store.set_process(hub.identify(key), pid, program)
        if command == "wait":
            return await hub.wait(key, folder, asked.get("beside", False))
        agent = hub.identify(key)
        if command == "history":
            return hub.history(asked["limit"])
        if command == "pictures":
            for found in asked["found"]:
                hub.picture_brought(**found)
            return {}
        if command == "over":
            hub.session_over(agent, **asked)
            return {}
        if command == "asks":
            hub.window_asks(agent)
            return {}
        if command == "read":
            answer = {"messages": hub.read(agent), "others": hub.turns[agent].others, "back": hub.turns[agent].back}
        elif command == "send":
            sizes = {path: size for path, size in asked.get("sizes", {}).items() if len(size) == 2 and all(type(side) is int and 0 < side < 1e6 for side in size)}
            answer = hub.answer(agent, asked["text"], asked["reply_to"], asked.get("working", False), sizes)
        else:
            raise Refused("There is no such command. Run it again: the app may just have been updated.")
        return answer | {"bring": hub.to_bring(folder)}
    except Refused as e:
        return {"error": str(e)}
