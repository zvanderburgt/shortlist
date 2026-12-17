"""Opt-in host bridge for the existing upgrade.sh. Run as the checkout owner."""

import fcntl
import json
import os
import socket
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def revision():
    return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], text=True).strip()


class Updater:
    def __init__(self):
        self.state = "ready"
        self.revision = revision()
        self.process = None

    def request(self, command):
        if self.process is not None and self.process.poll() is not None:
            previous = self.revision
            self.state = "failed"
            result = self.process.returncode
            self.process = None
            if result == 0:
                self.revision = revision()
                self.state = "current" if previous == self.revision else "updated"
        if command == b"upgrade\n" and self.state not in ("running", "failed"):
            # Never accept arguments, refs, paths or environment from the client.
            self.state = "failed"
            self.revision = revision()
            self.process = subprocess.Popen(
                ["./upgrade.sh"],
                stdin=subprocess.DEVNULL,
                env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
            )
            self.state = "running"
        return {"state": self.state, "revision": self.revision}


def main():
    os.chdir(ROOT)
    os.umask(0o077)
    private = Path(".upgrade")
    private.mkdir(mode=0o700, exist_ok=True)
    private.chmod(0o700)
    directory = private / "socket"
    directory.mkdir(exist_ok=True)
    directory.chmod(0o711)
    path = directory / "control.sock"
    with (private / "lock").open("a") as lock, socket.socket(socket.AF_UNIX) as server:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        updater = Updater()
        path.unlink(missing_ok=True)
        server.bind(str(path))
        # Container UIDs vary; only the inner directory is mounted in the API.
        path.chmod(0o666)
        server.listen(8)
        server.settimeout(5)
        while True:
            try:
                conn, _ = server.accept()
            except socket.timeout:  # noqa: UP041 - Docker host may use Python 3.8 or 3.9
                # Reap the child even when the browser closed during the restart.
                if updater.process is not None:
                    try:
                        updater.request(b"status\n")
                    except (OSError, subprocess.SubprocessError) as exc:
                        print(f"Upgrade status failed: {exc}", flush=True)
                continue
            with conn:
                conn.settimeout(2)
                try:
                    with conn.makefile("rb") as stream:
                        command = stream.readline(16)
                    if command in (b"status\n", b"upgrade\n"):
                        response = updater.request(command)
                        conn.sendall(json.dumps(response).encode() + b"\n")
                except (OSError, subprocess.SubprocessError) as exc:
                    print(f"Updater request failed: {exc}", flush=True)


if __name__ == "__main__":
    main()
