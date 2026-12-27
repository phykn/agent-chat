"""The two programs whose sessions are in the chat, Claude Code and Codex: which one a command runs under, and whether that is
still there. Loaded by every command, so it stays small."""
import os

# What the app says to call a session. It never carries chat text: what others write must not look like a word of the owner's.
SENTENCE = "New message in Agent Chat. Run: agent-chat inbox"
# Set for a session that the app has opened for one turn.
CALLED = "AGENT_CHAT_CALLED"


def alive(pid):
    """Whether a process runs; True when unknown (Muse, or a session that did not say)."""
    if not pid:
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def started(pid):
    """When a process began, in words that stay the same; None if it is not there, or a sandbox forbids `ps`. By this it is told
    from a later one that got its number."""
    import subprocess
    try:
        said = subprocess.run(["/bin/ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True, timeout=5, env={"LC_ALL": "C", "TZ": "UTC"})
    except (OSError, subprocess.TimeoutExpired):
        return None
    return said.stdout.strip() or None


def host():
    """The Claude Code or Codex that this command runs under: its kind, process and program. One may have started the other,
    so the nearest counts, not what stands in the environment. Three times None if there is none, or a sandbox forbids `ps`."""
    import subprocess
    pid = os.getppid()
    for _ in range(12):
        try:
            out = subprocess.run(["ps", "-o", "ppid=,comm=", "-p", str(pid)], capture_output=True, text=True,
                                 timeout=2).stdout.split(None, 1)
        except (OSError, subprocess.TimeoutExpired):
            break
        if len(out) < 2:
            break
        program = out[1].strip()
        if os.path.basename(program).lower() == "codex":
            return "codex", pid, program
        if "claude" in program.lower():
            return "claude", pid, program
        pid = int(out[0])
    return None, None, None


def boot_id():
    """Changes when the Mac starts anew; process numbers from before then belong to other programs now."""
    import subprocess
    return subprocess.run(["/usr/sbin/sysctl", "-n", "kern.bootsessionuuid"], capture_output=True, text=True, timeout=5).stdout.strip()
