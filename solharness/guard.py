"""Standalone group leader. No project imports or access to the job database."""
import os
import signal
import subprocess
import sys


def main():
    supervisor = int(sys.argv[1])
    # No side effects before the supervisor has persisted the process group ID.
    if os.getpgrp() != os.getpid() or os.read(0, 1) != b"!" or os.getppid() != supervisor:
        return 125
    try:
        child = subprocess.Popen(sys.argv[2:], close_fds=True)
    except OSError:
        return 127
    os.close(0)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    while os.getppid() == supervisor:
        try:
            code = child.wait(timeout=0.15)
            return code if code >= 0 else 128 - code
        except subprocess.TimeoutExpired:
            continue
    # SIGKILL cannot be caught in the supervisor. This separate leader observes
    # reparenting and stops the *registered* group, without consulting a stale PID.
    os.killpg(os.getpgrp(), signal.SIGTERM)
    try:
        child.wait(timeout=1)
    finally:
        os.killpg(os.getpgrp(), signal.SIGKILL)


if __name__ == "__main__":
    raise SystemExit(main())
