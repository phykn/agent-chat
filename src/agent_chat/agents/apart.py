"""Starts a program that answers to macOS for itself: `python apart.py FOLDER PROGRAM ARG…`. What the app starts otherwise
counts as the app, and macOS would ask the owner whether Agent Chat may read on another disk or in their folders, and again after
each update. Claude's own app starts its sessions the same way. The process stays the same, with its number and its pipes."""
import ctypes
import os
import sys

# <spawn.h>: replace this process instead of starting another.
SETEXEC = 0x0040


def become(folder, words):
    os.chdir(folder)
    lib = ctypes.CDLL(None)
    attributes = ctypes.c_void_p()
    lib.posix_spawnattr_init(ctypes.byref(attributes))
    lib.posix_spawnattr_setflags(ctypes.byref(attributes), ctypes.c_short(SETEXEC))
    # Not in the public headers, so a later macOS may lack it.
    if hasattr(lib, "responsibility_spawnattrs_setdisclaim"):
        lib.responsibility_spawnattrs_setdisclaim(ctypes.byref(attributes), 1)
    argv = (ctypes.c_char_p * (len(words) + 1))(*map(os.fsencode, words), None)
    env = [os.fsencode(f"{key}={value}") for key, value in os.environ.items()]
    lib.posix_spawn(None, argv[0], None, ctypes.byref(attributes), argv, (ctypes.c_char_p * (len(env) + 1))(*env, None))
    # Only if that failed does this go on.
    os.execv(words[0], words)


if __name__ == "__main__":
    become(sys.argv[1], sys.argv[2:])
