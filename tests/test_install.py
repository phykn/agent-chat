"""install.sh, which installs the app and brings its new versions: with releases of its own, and with stand-ins for what it would
open and close on this Mac."""
import functools
import http.server
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="install.sh is for Macs")
# open runs what it opens: whatever ends well there counts as an app that runs.
STAND_INS = {
    "open": 'echo "$@" >> "$LAB/opened"; for word; do [ -d "$word" ] && { "$word/Contents/MacOS/AgentChat" && touch "$LAB/runs"; }; done; true',
    "pgrep": 'case "$*" in *-x*) [ -e "$LAB/runs" ] ;; *) false ;; esac',
    "osascript": 'rm -f "$LAB/runs"; echo quit >> "$LAB/opened"',
    "pkill": 'rm -f "$LAB/runs"; echo ended >> "$LAB/opened"',
    "sleep": "exec /bin/sleep 0.002",
    # macOS may forbid that an app is moved: one of those named in "stuck".
    "mv": 'if [ -e "$LAB/stuck" ] && grep -qxF "$1" "$LAB/stuck"; then exit 1; fi; exec /bin/mv "$@"',
}


class Lab:
    def __init__(self, home):
        self.home, self.apps, self.releases = home, home / "Applications", home / "releases"
        for folder in (self.apps, self.releases / "latest" / "download", home / "bin"):
            folder.mkdir(parents=True)
        for name, does in STAND_INS.items():
            (home / "bin" / name).write_text(f"#!/bin/sh\n{does}\n")
            (home / "bin" / name).chmod(0o755)
        for key in ("key", "other"):
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", home / key], check=True)
        text = re.sub(r'^key=".*"$', f'key="{" ".join((home / "key.pub").read_text().split()[:2])}"', (ROOT / "install.sh").read_text(), flags=re.M)
        assert "dest=/Applications\n" in text
        self.script = home / "install.sh"
        self.script.write_text(text.replace("dest=/Applications\n", f"dest={self.apps}\n"))
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(http.server.SimpleHTTPRequestHandler, directory=home))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def app(self, folder, version, starts=True, answers=True):
        program = folder / "Agent Chat.app" / "Contents" / "MacOS" / "AgentChat"
        program.parent.mkdir(parents=True)
        # One whose chat answers says so in the folder of the update, if there is one.
        does = "false" if not starts else '[ ! -d "$LAB/new" ] || touch "$LAB/new/works"' if answers else "true"
        program.write_text(f"#!/bin/sh\n{does}\n")
        program.chmod(0o755)
        (program.parents[1] / "version").write_text(version)

    def release(self, version, key="key", **how):
        folder, at = self.home / f"made-{version}", self.releases / "latest" / "download"
        self.app(folder, version, **how)
        subprocess.run(["ditto", "-c", "-k", "--keepParent", folder / "Agent Chat.app", at / "Agent-Chat.zip"], check=True)
        (at / "Agent-Chat.zip.sig").unlink(missing_ok=True)
        subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", self.home / key, "-n", "agent-chat", at / "Agent-Chat.zip"], check=True, capture_output=True)

    def env(self):
        return {"PATH": f"{self.home / 'bin'}:/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(self.home), "LAB": str(self.home),
                "AGENT_CHAT_RELEASES": f"http://127.0.0.1:{self.server.server_port}/releases"}

    def run(self, *words):
        return subprocess.run(["sh", self.script, *map(str, words)], env=self.env(), capture_output=True, text=True, timeout=30)

    def updated(self, **how):
        """Version 2 is fetched and has taken the place of 1, as the app does it before it quits."""
        self.app(self.apps, "1")
        self.release("2", **how)
        new = self.home / "new"
        new.mkdir()
        assert self.run("get", new).returncode == 0
        (self.apps / "Agent Chat.app").rename(self.apps / ".Agent Chat.app.old")
        (new / "Agent Chat.app").rename(self.apps / "Agent Chat.app")
        return new

    def version(self):
        return (self.apps / "Agent Chat.app" / "Contents" / "version").read_text()

    def opened(self):
        file = self.home / "opened"
        return file.read_text().splitlines() if file.exists() else []


@pytest.fixture
def lab(tmp_path):
    lab = Lab(tmp_path)
    yield lab
    lab.server.shutdown()
    lab.server.server_close()


def gone():
    """The number of a process that has ended, such as the app after it has quit."""
    with subprocess.Popen(["true"]) as app:
        pass
    return app.pid


def test_it_installs_over_the_app_that_runs(lab):
    lab.app(lab.apps, "1")
    (lab.home / "runs").touch()
    lab.release("2")
    done = lab.run()
    assert done.returncode == 0, done.stdout + done.stderr
    assert lab.version() == "2"
    assert lab.opened() == ["quit", f"{lab.apps}/Agent Chat.app"]
    assert [file.name for file in lab.apps.iterdir()] == ["Agent Chat.app"]


def test_without_the_internet_it_says_so(lab):
    done = lab.run()
    assert done.returncode == 1 and "Check the internet" in done.stdout


@pytest.mark.parametrize("key, spoil", [("other", False), ("key", True)])
def test_what_the_maker_did_not_sign_changes_nothing(lab, key, spoil):
    lab.app(lab.apps, "1")
    (lab.home / "runs").touch()
    lab.release("2", key)
    if spoil:
        with open(lab.releases / "latest" / "download" / "Agent-Chat.zip", "ab") as file:
            file.write(b"more")
    done = lab.run()
    assert done.returncode == 3 and "not signed" in done.stdout
    assert lab.version() == "1" and lab.opened() == []


def test_an_update_waits_until_the_app_has_quit(lab):
    new = lab.updated()
    app = subprocess.Popen(["/bin/sleep", "60"])
    put = subprocess.Popen(["sh", lab.script, "change", new, lab.apps, str(app.pid), "closed"], env=lab.env())
    time.sleep(0.3)
    assert lab.opened() == []
    app.kill()
    app.wait()
    assert put.wait(20) == 0
    assert lab.version() == "2"
    # Its window was closed, so nothing comes to the front.
    assert lab.opened() == [f"-g {lab.apps}/Agent Chat.app --args closed"]
    assert [file.name for file in lab.apps.iterdir()] == ["Agent Chat.app"] and not new.exists()


@pytest.mark.parametrize("stuck", ["Agent Chat.app", ".Agent Chat.app.new"])
def test_when_macos_does_not_let_it_the_old_one_stays(lab, stuck):
    lab.app(lab.apps, "1")
    lab.release("2")
    (lab.home / "stuck").write_text(f"{lab.apps}/{stuck}\n")
    done = lab.run()
    assert done.returncode == 1 and "could not take its place" in done.stdout and lab.version() == "1"
    assert [file.name for file in lab.apps.iterdir()] == ["Agent Chat.app"]


@pytest.mark.parametrize("how", [{"starts": False}, {"answers": False}])
def test_a_version_that_does_not_start_gives_way_to_the_one_before(lab, how):
    """Also if the app is there and only its chat is not."""
    new = lab.updated(**how)
    assert lab.run("change", new, lab.apps, gone(), "front").returncode == 0
    assert lab.version() == "1" and not new.exists()
    assert lab.opened() == [f"{lab.apps}/Agent Chat.app", "ended", f"{lab.apps}/Agent Chat.app --args failed front"]
    assert [file.name for file in lab.apps.iterdir()] == ["Agent Chat.app"]


def test_the_app_and_the_script_ask_at_the_same_place():
    """Swift and the shell each have the address of the releases, and the way they call each other."""
    app, script = (ROOT / "mac" / "app" / "Updates.swift").read_text(), (ROOT / "install.sh").read_text()
    assert "AGENT_CHAT_RELEASES" in app and "AGENT_CHAT_RELEASES" in script
    address = "https://github.com/phykn/agent-chat/releases"
    assert address in app and address in script
    assert '"get", folder.path]' in app and '"change", folder.path, place.path' in app
    for name in ('.appending(path: "works")', '"failed"', '".\\(name).old"'):
        assert name in app
