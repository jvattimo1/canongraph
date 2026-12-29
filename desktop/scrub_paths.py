"""Take the build machine's home path out of what the app ships.

It reached the app in three ways, none of which the engine reads: the ONNX exporter writes the script's
path beside every operation, Python's build settings (`_sysconfigdata_*`) name the folder Python was
installed in, and an extension compiled here names its build folder (build.sh, before signing).

    python desktop/scrub_paths.py <folder> [...]     every .onnx below it, in place
"""
from __future__ import annotations

import os
import sys


def neutral(home: str) -> str:
    """A stand-in of the SAME length, so a length-prefixed file (protobuf) stays valid."""
    n = len(home.encode())
    if n < 2:
        raise ValueError("not a home folder")
    return ("/build" + "_" * n)[:n]


def scrub_bytes(data: bytes, home: str) -> bytes:
    return data.replace(home.encode() + b"/", neutral(home).encode() + b"/")


def scrub_onnx(folder: str, home: str) -> list:
    done = []
    for root, _dirs, files in os.walk(folder):
        for f in sorted(files):
            p = os.path.join(root, f)
            if not f.endswith(".onnx") or os.path.islink(p):
                continue
            with open(p, "rb") as fh:
                old = fh.read()
            new = scrub_bytes(old, home)
            if new != old:
                assert len(new) == len(old)
                tmp = p + ".tmp"                      # a new file: never write through a shared one
                with open(tmp, "wb") as fh:
                    fh.write(new)
                os.replace(tmp, p)
                done.append(p)
    return done


def scrub_modules(pure, code_cache: dict, home: str) -> list:
    """PyInstaller: the build settings modules, compiled again without the path."""
    done = []
    for name, src, _kind in pure:
        if name.rsplit(".", 1)[-1].startswith("_sysconfigdata") and src and os.path.isfile(src):
            with open(src, encoding="utf-8") as fh:
                text = fh.read()
            code_cache[name] = compile(text.replace(home + "/", neutral(home) + "/"), name + ".py", "exec",
                                       dont_inherit=True)
            done.append(name)
    return done


if __name__ == "__main__":
    for d in sys.argv[1:]:
        for p in scrub_onnx(d, os.path.expanduser("~")):
            print(f"  dropped the build paths from {os.path.basename(p)}")
