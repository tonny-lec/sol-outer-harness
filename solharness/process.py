"""Bounded, interruptible POSIX children. No shell, transcripts or inherited stdin."""
import hashlib
import os
from pathlib import Path
import selectors
import signal
import subprocess
import sys
import time

from .common import Problem, require


_GUARD = str(Path(__file__).with_name("guard.py").resolve())
MAX_LINE = 2 * 1024 * 1024
MAX_STREAM = 128 * 1024 * 1024


def _signal(pid, sig, *, group):
    require(type(pid) is int and pid > 1, "invalid process identity")
    try:
        (os.killpg if group else os.kill)(pid, sig)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        if sig == 0:
            return True
        raise Problem("cannot stop child process group") from None


def group_alive(pid):
    return _signal(pid, 0, group=True)


def alive(pid):
    return _signal(pid, 0, group=False)


def _terminate(p):
    if _signal(p.pid, signal.SIGTERM, group=True):
        try:
            p.wait(timeout=1)
        except subprocess.TimeoutExpired:
            _signal(p.pid, signal.SIGKILL, group=True)
        if group_alive(p.pid):
            _signal(p.pid, signal.SIGKILL, group=True)
    p.wait(timeout=3)


def execute(argv, cwd, env, *, timeout, register, data=b"", on_line=None, expect=None,
            stop=lambda: False):
    """Feed stdin while draining both output pipes. Only approved metrics escape."""
    start = time.monotonic()
    require(os.path.isabs(argv[0]), "executable path must be absolute")
    require(len(data) <= 262144, "prompt too large")
    incoming = memoryview(b"!" + data)
    line = bytearray()
    needle = expect.encode() if expect else b""
    matched, tail = not needle, b""
    sizes = {"stdout": 0, "stderr": 0}
    hashes = {k: hashlib.sha256() for k in sizes}
    reason = ""
    try:
        p = subprocess.Popen([sys.executable, "-I", "-B", _GUARD, str(os.getpid()), *argv],
                             cwd=cwd, env=env, start_new_session=True, bufsize=0,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as exc:
        raise Problem("could not launch child") from exc
    with p, selectors.DefaultSelector() as selector:
        try:
            register(p.pid)
            os.set_blocking(p.stdin.fileno(), False)
            selector.register(p.stdin, selectors.EVENT_WRITE, "stdin")
            selector.register(p.stdout, selectors.EVENT_READ, "stdout")
            selector.register(p.stderr, selectors.EVENT_READ, "stderr")
            while selector.get_map() or p.poll() is None:
                if stop():
                    reason = "cancelled"
                    break
                remaining = start + timeout - time.monotonic()
                if remaining <= 0:
                    reason = "timeout"
                    break
                for key, _ in selector.select(min(remaining, 0.1)):
                    stream, name = key.fileobj, key.data
                    if name == "stdin":
                        try:
                            incoming = incoming[os.write(key.fd, incoming[:4096]):]
                        except BlockingIOError:
                            continue
                        except BrokenPipeError:
                            incoming = incoming[:0]
                            reason = "stdin_closed"
                        if not incoming:
                            selector.unregister(stream)
                            stream.close()
                        continue
                    chunk = os.read(key.fd, 65536)
                    if not chunk:
                        selector.unregister(stream)
                        stream.close()
                        if name == "stdout" and on_line and line:
                            on_line(bytes(line))
                            line.clear()
                        continue
                    sizes[name] += len(chunk)
                    require(sizes[name] <= MAX_STREAM, "child output exceeded limit")
                    hashes[name].update(chunk)
                    if name != "stdout":
                        continue
                    if not matched:
                        combined = tail + chunk
                        matched = needle in combined
                        tail = combined[-len(needle):]
                    if on_line:
                        line.extend(chunk)
                        while (end := line.find(b"\n")) >= 0:
                            require(end <= MAX_LINE, "event too large")
                            on_line(bytes(line[:end]))
                            del line[:end+1]
                        require(len(line) <= MAX_LINE, "event too large")
        finally:
            if p.poll() is None or group_alive(p.pid):
                _terminate(p)
    return {"exit": p.returncode, "reason": reason, "matched": matched,
            "elapsed_ms": round((time.monotonic() - start) * 1000),
            **{k + "_bytes": size for k, size in sizes.items()},
            **{k + "_sha256": h.hexdigest() for k, h in hashes.items()}}
