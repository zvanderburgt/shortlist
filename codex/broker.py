"""Private stdio launcher. The API shares a socket, never a credentials volume."""

import fcntl
import hashlib
import os
import re
import select
import signal
import socketserver
import subprocess
import sys
import tempfile
from pathlib import Path

SOCKET = Path("/run/shortlist/codex.sock")
STATE = Path("/state")
POLICY = Path(__file__).with_name("policy.toml")
BINARY = "/usr/local/bin/codex"


def identity(name):
    # Allocate distinct unprivileged Unix identities. Reject a hash collision.
    uid = 20000 + int(hashlib.sha256(name).hexdigest()[:8], 16) % 40000
    owner = STATE / f"{uid}.owner"
    try:
        with owner.open("xb") as f:
            f.write(name)
    except FileExistsError:
        if owner.read_bytes() != name:
            raise ValueError from None
    home = STATE / name.decode()
    if not home.exists():
        home.mkdir(0o700)
        os.chown(home, uid, uid)
    stat = home.lstat()
    if stat.st_uid != uid or stat.st_gid != uid or stat.st_mode & 0o077:
        raise ValueError
    return uid, home


class Launch(socketserver.BaseRequestHandler):
    def handle(self):
        # Read only the fixed-size selector. All remaining bytes are stdio JSON-RPC.
        sock = self.request
        sock.settimeout(5)
        name = b""
        while len(name) < 36:
            chunk = sock.recv(36 - len(name))
            if not chunk:
                return
            name += chunk
        if not re.fullmatch(rb"[0-9a-f]{32}(fast|deep)", name):
            return
        sock.setblocking(True)
        with (STATE / (name.decode() + ".lock")).open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            uid, home = identity(name)
            with tempfile.TemporaryDirectory() as work:
                os.chown(work, uid, uid)
                env = {
                    "RUST_LOG": "off",
                    "HOME": str(home),
                    "CODEX_HOME": str(home),
                    "PATH": "/usr/local/bin",
                }
                child = subprocess.Popen(
                    [sys.executable, "-I", "-B", str(Path(__file__).resolve()), "launch"],
                    cwd=work,
                    env=env,
                    stdin=sock,
                    stdout=sock,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                    user=uid,
                    group=uid,
                    extra_groups=[],
                )
                try:
                    poll = select.poll()
                    poll.register(sock, select.POLLRDHUP | select.POLLHUP | select.POLLERR)
                    # The API owns request deadlines and closes this socket on cancellation.
                    while child.poll() is None and not poll.poll(1000):
                        pass
                finally:
                    if child.poll() is None:
                        os.killpg(child.pid, signal.SIGKILL)
                    child.wait()


class Broker(socketserver.ForkingMixIn, socketserver.UnixStreamServer):
    max_children = 4

    def handle_error(self, request, client_address):
        # No request data or runtime diagnostics in container logs.
        pass


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1:] == ["launch"]:
        if not 20000 <= os.getuid() < 60000:
            raise SystemExit(1)
        # Only the dropped identity touches files inside a client's home.
        home = Path.home()
        with tempfile.NamedTemporaryFile(dir=home, delete=False) as f:
            work = Path.cwd()
            f.write(f'log_dir="{work}"\nsqlite_home="{work}"\n'.encode())
            f.write(POLICY.read_bytes())
        os.replace(f.name, home / "config.toml")
        os.execv(BINARY, [BINARY, "app-server", "--stdio", "--strict-config"])
    STATE.chmod(0o711)
    SOCKET.parent.chmod(0o755)
    SOCKET.unlink(missing_ok=True)
    with Broker(str(SOCKET), Launch) as server:
        # The dedicated socket volume is mounted only in the broker and API.
        os.chown(SOCKET, 0, 10001)
        SOCKET.chmod(0o660)
        server.serve_forever()
