"""The pictures that messages hand over as paths on this Mac. The app shows copies of them, so they are still there when a disk
is not, or when the next version has the same name.

Whoever may read a picture makes the copy: the hub itself, or, where macOS would ask the owner first (and again after each
update of the app), a Claude Code session that works in that place anyway."""
import contextlib
import hashlib
import os
import re
import time
from pathlib import Path

KINDS = r"\.(?:png|jpe?g|gif|webp|heic|avif)(?![A-Za-z0-9])"
ROOTS = r"(?:~|/(?:Users|Volumes|private|tmp|var))/"
# A path with a space in it counts only in quotes or alone on its line: elsewhere the words that follow a folder would pass
# for a part of it.
PATH = re.compile(rf"""(?<=[`"']){ROOTS}[^`"'\n<>|]*?{KINDS}(?=[`"'])
    |(?:^|(?<=^[-*][ ])){ROOTS}(?:(?![ ][~/]|{KINDS}\s)[^`"'\n<>|])*?{KINDS}(?=[ \t]*$)
    |(?<![\w/.:~]){ROOTS}[^\s`"'<>|()\[\],;*]*?{KINDS}""", re.I | re.M | re.X)
COPY = re.compile(r"[0-9a-f]{20}(?:-small)?\.(?:png|jpg|gif)")
MOST = 24
# The longer side in points of the screen, times two: in the viewer, and in the chat.
LARGE, SMALL = 2048, 640
# What is no larger than this many bytes is copied as it is.
LIGHT = 600_000
# macOS asks before a program reads in these folders of the owner's.
PRIVATE = ("Desktop", "Documents", "Downloads", "Library/Mobile Documents", "Library/CloudStorage", "Library/Containers",
           "Library/Group Containers")


def find(text):
    """The paths of pictures in a message, each once."""
    return list(dict.fromkeys(PATH.findall(text)))[:MOST]


def place(path):
    """The part of the Mac that macOS guards and the path lies in; "" where everyone may read."""
    path, home = os.path.abspath(os.path.expanduser(path)), os.path.expanduser("~")
    if path.startswith("/Volumes/"):
        return "/".join(path.split("/")[:3])
    return next((f"{home}/{name}" for name in PRIVATE if f"{path}/".startswith(f"{home}/{name}/")), "")


def sips(*args):
    """Runs the picture tool that comes with macOS."""
    import subprocess
    return subprocess.run(["/usr/bin/sips", *args], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)


def keep(folder, path):
    """Copies a picture for the app, large and small. Returns what the app has to know of the copy, or None if there is no
    such picture."""
    # Loaded only for a picture: this module is part of every command.
    import shutil
    import tempfile
    source = os.path.abspath(os.path.expanduser(path))
    try:
        with open(source, "rb") as file:
            # The same picture is copied once, however many messages and files hold it; changed, it is another one.
            name = hashlib.file_digest(file, "sha1").hexdigest()[:20]
            weight = file.tell()
    except (OSError, ValueError):
        return None
    said = dict(re.findall(r"^  (\w+): (.+)$", sips("-g", "pixelWidth", "-g", "pixelHeight", "-g", "hasAlpha", "-g", "format", source).stdout, re.M))
    if not (said.get("pixelWidth", "").isdigit() and said.get("pixelHeight", "").isdigit()):
        return None
    width, height, kind = int(said["pixelWidth"]), int(said["pixelHeight"]), said.get("format")
    clear = said.get("hasAlpha") == "yes"
    small = f"{name}-small.{'png' if clear else 'jpg'}"
    as_it_is = kind in ("png", "jpeg", "gif") and max(width, height) <= LARGE and weight <= (LIGHT if kind != "gif" else 20 * LIGHT)
    large = f"{name}.{'gif' if as_it_is and kind == 'gif' else 'png' if clear or as_it_is and kind == 'png' else 'jpg'}"
    folder = Path(folder)
    if not ((folder / large).exists() and (folder / small).exists()):
        folder.mkdir(mode=0o700, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=folder, prefix=".new-") as fresh:
            for target, longest in ((large, LARGE), (small, SMALL)):
                made = os.path.join(fresh, target)
                if target == large and as_it_is:
                    shutil.copyfile(source, made)
                else:
                    # sips would enlarge a picture that is smaller.
                    size = ("-Z", str(longest)) if max(width, height) > longest else ()
                    form = ("png",) if clear else ("jpeg", "-s", "formatOptions", "80")
                    sips(*size, "-s", "format", *form, source, "--out", made)
                if not os.path.exists(made):
                    return None
                os.replace(made, folder / target)
    return {"copy": large, "small": small, "width": width, "height": height}


def tidy(folder, copies, most):
    """Deletes what no message shows any more, what a copy that broke off left, and the oldest once all take more than
    this many bytes. copies: the files of all pictures in the chat, the latest first."""
    import shutil
    folder = Path(folder)
    if not folder.exists():
        return
    size, keep = 0, set()
    for name in copies:
        with contextlib.suppress(OSError):
            size += (folder / name).stat().st_size if name not in keep else 0
            if size <= most:
                keep.add(name)
    for file in folder.iterdir():
        # Not what a session may be copying right now.
        if file.name not in keep and time.time() - file.stat().st_mtime > 3600:
            shutil.rmtree(file) if file.is_dir() else file.unlink()
