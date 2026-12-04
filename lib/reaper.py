"""Stop shared Serena servers that have had no MCP traffic for a while.

Idle is measured from the activity file written by serena-shared and the
stdio proxy on client-to-server messages. Open TCP sockets from abandoned
clients do not keep a server alive.

A record is actionable only when its start token still names the same
process that was spawned. Anything else is deleted and not signaled.
"""

from __future__ import annotations

import fcntl
import hashlib
import os
import re
import signal
import socket
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

SHARED_DIR = Path(os.environ.get("SERENA_SHARED_DIR", str(Path.home() / ".serena" / "shared")))
SERVERS_DIR = SHARED_DIR / "servers"
LOCK_PATH = SHARED_DIR / "reaper.lock"
IDLE_SECONDS = int(os.environ.get("SERENA_SHARED_IDLE_SECONDS", "1800"))
POLL_SECONDS = int(os.environ.get("SERENA_SHARED_REAPER_POLL", "60"))

_NONCE_RE = re.compile(r"^[0-9a-f]{32}$")
_TOKEN_RE = re.compile(r"^[A-Za-z0-9:._+-]+$")
_STOP_WAIT_SECONDS = 10.0


def _log(msg: str) -> None:
    print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)


def _parse_record(path: Path) -> dict[str, str]:
    data: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        data[key] = value.strip().strip("'\"")
    return data


def _pid_alive(pid: int) -> bool:
    """True when pid is running. Zombies count as dead.

    os.kill(pid, 0) succeeds for a zombie the parent has not reaped, which
    would make an idle reap wait out the full kill budget after SIGTERM.
    """
    if sys.platform.startswith("linux"):
        fields = _linux_stat_after_comm(pid)
        if not fields:
            return False
        return not fields[0].startswith("Z")
    try:
        os.kill(pid, 0)
    except (OSError, ProcessLookupError):
        return False
    return True


def _activity_stamp(record: Path) -> float:
    activity = Path(str(record) + ".activity")
    if activity.is_file():
        return activity.stat().st_mtime
    return record.stat().st_mtime


def _linux_stat_after_comm(pid: int) -> list[str] | None:
    try:
        text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return None
    rparen = text.rfind(")")
    if rparen < 0:
        return None
    return text[rparen + 2 :].split()


def linux_starttime(pid: int) -> str | None:
    """Kernel starttime (field 22 of /proc/pid/stat), or None."""
    fields = _linux_stat_after_comm(pid)
    if not fields or len(fields) <= 19:
        return None
    return fields[19]


def _environ_has_nonce(pid: int, nonce: str) -> bool:
    try:
        raw = Path(f"/proc/{pid}/environ").read_bytes()
    except OSError:
        return False
    needle = b"SERENA_SHARED_NONCE=" + nonce.encode()
    return (needle + b"\0") in raw or raw.endswith(needle)


def _macos_start_epoch(pid: int) -> str | None:
    """Process start as integer epoch seconds. One-second resolution."""
    try:
        out = subprocess.check_output(
            ["ps", "-o", "lstart=", "-p", str(pid)],
            env={**os.environ, "LC_ALL": "C"},
            text=True,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    text = " ".join(out.strip().split())
    if not text:
        return None
    try:
        started = datetime.strptime(text, "%a %b %d %H:%M:%S %Y")
    except ValueError:
        return None
    return str(int(started.timestamp()))


def capture_token(pid: int, nonce: str) -> str:
    """Identity of a process we just spawned, or "" if it cannot be proved.

    Linux tokens embed the kernel starttime and the nonce that must appear
    in the process's initial environment. macOS tokens embed the start
    epoch only; two processes started in the same wall-clock second can
    collide there.
    """
    if not _NONCE_RE.fullmatch(nonce or ""):
        return ""
    # /proc (and ps) can lag the exec that installs the nonce. Retry
    # briefly while the pid is still alive so a just-spawned server is
    # not reported as unidentifiable.
    deadline = time.monotonic() + 0.25
    while True:
        if sys.platform == "darwin":
            epoch = _macos_start_epoch(pid)
            if epoch is not None:
                return f"macos:{epoch}:{nonce}"
        else:
            start = linux_starttime(pid)
            if start is not None and _environ_has_nonce(pid, nonce):
                return f"linux:{start}:{nonce}"
        if not _pid_alive(pid) or time.monotonic() >= deadline:
            return ""
        time.sleep(0.01)


def token_matches(pid: int, token: str) -> bool:
    """True only when pid is still the process the token was captured from."""
    if not token or not _TOKEN_RE.fullmatch(token):
        return False
    try:
        kind, start, nonce = token.split(":")
        if not _NONCE_RE.fullmatch(nonce):
            return False
        if kind == "linux":
            return linux_starttime(pid) == start and _environ_has_nonce(pid, nonce)
        if kind == "macos":
            return _macos_start_epoch(pid) == start
    except (OSError, ValueError):
        return False
    return False


def server_key(context: str, project: str) -> str:
    """SHA-256 of context, a NUL byte, and project, as UTF-8."""
    return hashlib.sha256(context.encode() + b"\0" + project.encode()).hexdigest()


def port_is_open(port: int, timeout: float = 0.3) -> bool:
    sock = socket.socket()
    sock.settimeout(timeout)
    try:
        sock.connect(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def hold_lock(path: str) -> None:
    """Take an exclusive flock on path, write ``ok``, and hold it until stdin closes."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        sys.stdout.write("ok\n")
        sys.stdout.flush()
        while True:
            chunk = sys.stdin.read(1)
            if chunk == "":
                return
    finally:
        os.close(fd)


def classify_snapshot(pgid_by_pid: dict[int, int]) -> tuple[set[int], set[int]]:
    """Return (group ids to signal, pids to signal individually).

    A process group is signaled only when its leader is in the snapshot.
    A pid whose group leader is outside the snapshot is signaled alone.
    """
    pids = set(pgid_by_pid)
    groups: set[int] = set()
    singles: set[int] = set()
    for pid, pgid in pgid_by_pid.items():
        if pgid in pids:
            groups.add(pgid)
        else:
            singles.add(pid)
    return groups, singles


def _pgid(pid: int) -> int | None:
    if sys.platform == "darwin":
        return None
    fields = _linux_stat_after_comm(pid)
    if not fields or len(fields) < 3:
        return None
    try:
        return int(fields[2])
    except ValueError:
        return None


def _children(pid: int) -> list[int]:
    path = Path(f"/proc/{pid}/task/{pid}/children")
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return []
    return [int(part) for part in raw.split() if part.isdigit()]


def _start_id(pid: int) -> str | None:
    if sys.platform == "darwin":
        return _macos_start_epoch(pid)
    if sys.platform.startswith("linux"):
        return linux_starttime(pid)
    return None


def _snapshot_macos(root: int) -> dict[int, tuple[int, str]]:
    try:
        out = subprocess.check_output(
            ["ps", "-ax", "-o", "pid=,ppid=,pgid="],
            env={**os.environ, "LC_ALL": "C"},
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return {}
    children: dict[int, list[int]] = {}
    pgids: dict[int, int] = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        try:
            pid, ppid, pgid = int(parts[0]), int(parts[1]), int(parts[2])
        except ValueError:
            continue
        pgids[pid] = pgid
        children.setdefault(ppid, []).append(pid)
    snap: dict[int, tuple[int, str]] = {}
    queue = [root]
    while queue:
        pid = queue.pop(0)
        if pid in snap or pid not in pgids:
            continue
        start = _macos_start_epoch(pid)
        if start is None:
            continue
        snap[pid] = (pgids[pid], start)
        queue.extend(children.get(pid, []))
    return snap


def snapshot_tree(root: int) -> dict[int, tuple[int, str]]:
    """Map pid to (pgid, start id) for root and its descendants.

    Empty when the platform has no process table we know how to read, or
    when root itself cannot be identified.
    """
    if sys.platform == "darwin":
        return _snapshot_macos(root)
    if not sys.platform.startswith("linux"):
        return {}
    snap: dict[int, tuple[int, str]] = {}
    queue = [root]
    while queue:
        pid = queue.pop(0)
        if pid in snap:
            continue
        start = linux_starttime(pid)
        pgid = _pgid(pid)
        if start is None or pgid is None:
            continue
        snap[pid] = (pgid, start)
        for child in _children(pid):
            if child not in snap:
                queue.append(child)
    return snap


def _signal_checked(pid: int, sig: int, start_id: str, *, group: bool) -> None:
    if _start_id(pid) != start_id:
        return
    try:
        if group:
            os.killpg(pid, sig)
        else:
            os.kill(pid, sig)
    except (OSError, ProcessLookupError):
        pass


def _signal_snapshot(snap: dict[int, tuple[int, str]], sig: int) -> None:
    groups, singles = classify_snapshot({pid: pg for pid, (pg, _start) in snap.items()})
    for pg in groups:
        _signal_checked(pg, sig, snap[pg][1], group=True)
    for pid in singles:
        _signal_checked(pid, sig, snap[pid][1], group=False)


def _signal_group_or_pid(pid: int, sig: int) -> bool:
    try:
        os.killpg(pid, sig)
        return True
    except (OSError, ProcessLookupError):
        pass
    try:
        os.kill(pid, sig)
        return True
    except (OSError, ProcessLookupError):
        return False


def _wait_until_dead(pid: int) -> None:
    deadline = time.monotonic() + _STOP_WAIT_SECONDS
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return
        time.sleep(0.2)


def _stop(pid: int, token: str) -> None:
    if not token_matches(pid, token):
        return
    snap = snapshot_tree(pid)
    if not snap:
        if not _signal_group_or_pid(pid, signal.SIGTERM):
            return
        _wait_until_dead(pid)
        if _pid_alive(pid):
            _signal_group_or_pid(pid, signal.SIGKILL)
        return
    _signal_snapshot(snap, signal.SIGTERM)
    _wait_until_dead(pid)
    _signal_snapshot(snap, signal.SIGKILL)


def _drop_record(record: Path) -> None:
    activity = Path(str(record) + ".activity")
    try:
        record.unlink(missing_ok=True)
        activity.unlink(missing_ok=True)
    except OSError:
        pass


def reap_once(now: float | None = None) -> int:
    if not SERVERS_DIR.is_dir():
        return 0
    now = time.time() if now is None else now
    stopped = 0
    for record in SERVERS_DIR.iterdir():
        if record.suffix == ".activity" or not record.is_file():
            continue
        try:
            data = _parse_record(record)
            pid = int(data.get("pid") or "0")
        except (OSError, ValueError):
            continue
        token = data.get("start", "")
        if pid <= 0 or not token_matches(pid, token):
            _drop_record(record)
            continue
        idle = now - _activity_stamp(record)
        if idle < IDLE_SECONDS:
            continue
        project = data.get("project", "?")
        context = data.get("context", "?")
        _log(f"stopping idle {context} {project} pid={pid} idle={int(idle)}s")
        _stop(pid, token)
        if not _pid_alive(pid) or not token_matches(pid, token):
            _drop_record(record)
            stopped += 1
        else:
            _log(f"pid {pid} survived reap")
    return stopped


def _daemonize() -> None:
    """Detach into a new session. The parent returns to the caller via _exit.

    Stdio is left alone so a redirection set up by the launcher still
    receives the reaper log.
    """
    if os.fork() > 0:
        os._exit(0)
    os.setsid()


def _dispatch(argv: list[str]) -> bool:
    """Handle one-shot subcommands. Return True when main() should stop."""
    if len(argv) >= 4 and argv[1] == "--capture":
        try:
            pid = int(argv[2])
        except ValueError:
            sys.exit(1)
        token = capture_token(pid, argv[3])
        if not token:
            sys.exit(1)
        print(token)
        return True
    if len(argv) >= 4 and argv[1] == "--matches":
        try:
            pid = int(argv[2])
        except ValueError:
            sys.exit(1)
        sys.exit(0 if token_matches(pid, argv[3]) else 1)
    if len(argv) >= 4 and argv[1] == "--key":
        print(server_key(argv[2], argv[3]))
        return True
    if len(argv) >= 3 and argv[1] == "--port-open":
        try:
            port = int(argv[2])
        except ValueError:
            sys.exit(1)
        sys.exit(0 if port_is_open(port) else 1)
    if len(argv) >= 3 and argv[1] == "--hold-lock":
        hold_lock(argv[2])
        return True
    return False


def main() -> None:
    if _dispatch(sys.argv):
        return
    if "--once" not in sys.argv:
        _daemonize()
    SHARED_DIR.mkdir(parents=True, exist_ok=True)
    lock = open(LOCK_PATH, "w", encoding="utf-8")
    try:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit(0)
    once = "--once" in sys.argv
    _log(f"reaper start idle={IDLE_SECONDS}s poll={POLL_SECONDS}s")
    while True:
        try:
            reap_once()
        except Exception as exc:
            _log(f"reaper error: {exc}")
        if once:
            return
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
