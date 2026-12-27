"""The pictures that messages hand over as paths on this Mac. The app shows copies of them, so they are still there when a disk
is not, or when the next version has the same name.

Whoever may read a picture makes the copy: the hub itself, or, where macOS would ask the owner first (and again after each
update of the app), a Claude Code session that works in that place anyway."""
import contextlib
import hashlib
import os
import re
import stat
import struct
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


def size(path):
    """How wide and high a picture shows, by its first bytes, so that the page keeps its room before there is a copy. None if they
    do not tell."""
    path = os.path.expanduser(path)
    try:
        # Whoever opens a pipe waits for its other end.
        if not stat.S_ISREG(os.stat(path).st_mode):
            return None
        with open(path, "rb") as file:
            head = file.read(30)
            if head.startswith(b"\x89PNG"):
                found = struct.unpack(">II", head[16:24])
            elif head.startswith(b"GIF8"):
                found = struct.unpack("<HH", head[6:10])
            elif head.startswith(b"\xff\xd8"):
                found = jpeg_size(file)
            elif head[8:15] == b"WEBPVP8":
                found = webp_size(head)
            else:
                return None
    except (OSError, ValueError, struct.error):
        return None
    return found if found and min(found) > 0 else None


def jpeg_size(file):
    """The size stands behind other parts, and one of those says whether the camera was held upright."""
    file.seek(2)
    is_turned = False
    while True:
        mark, kind, length = struct.unpack(">BBH", file.read(4))
        if mark != 0xFF or length < 2:
            return None
        if 0xC0 <= kind <= 0xCF and kind not in (0xC4, 0xC8, 0xCC):
            high, wide = struct.unpack(">xHH", file.read(5))
            return (high, wide) if is_turned else (wide, high)
        part = file.read(length - 2)
        if kind == 0xE1 and part.startswith(b"Exif\0\0"):
            facts, order = part[6:], "<" if part[6:8] == b"II" else ">"
            with contextlib.suppress(struct.error):
                [at] = struct.unpack_from(order + "I", facts, 4)
                [many] = struct.unpack_from(order + "H", facts, at)
                said = dict(struct.unpack_from(order + "H6xH", facts, at + 2 + 12 * i) for i in range(many))
                is_turned |= said.get(0x0112, 1) > 4


def webp_size(head):
    if head[15:16] == b"X":
        return int.from_bytes(head[24:27], "little") + 1, int.from_bytes(head[27:30], "little") + 1
    if head[15:16] == b"L":
        bits = int.from_bytes(head[21:25], "little")
        return (bits & 0x3FFF) + 1, (bits >> 14 & 0x3FFF) + 1
    return tuple(side & 0x3FFF for side in struct.unpack("<HH", head[26:30]))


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
                    fit = ("-Z", str(longest)) if max(width, height) > longest else ()
                    form = ("png",) if clear else ("jpeg", "-s", "formatOptions", "80")
                    sips(*fit, "-s", "format", *form, source, "--out", made)
                if not os.path.exists(made):
                    return None
                os.replace(made, folder / target)
    # A photo that was taken upright lies on its side in the file, and only the copy says how it shows.
    if (shows := size(folder / large)) and (shows[0] > shows[1]) != (width > height):
        width, height = height, width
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
