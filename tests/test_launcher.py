"""Launcher tests for bin/serena-shared.

Serena, the proxy, and the long-running reaper are stubs. Identity, port,
key, and lock subcommands are delegated to the real lib/reaper.py.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = REPO_ROOT / "bin" / "serena-shared"
REAL_REAPER = REPO_ROOT / "lib" / "reaper.py"


class LauncherTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.root = root
        self.shared = root / "shared"
        self.shared.mkdir()
        self.lib = root / "lib"
        self.lib.mkdir()
        for src in (REPO_ROOT / "lib").glob("*.py"):
            shutil.copy(src, self.lib / src.name)
        self.stub_log = root / "serena.log"
        self.proxy_log = root / "proxy.log"
        self.reaper_log = root / "reaper-invocations.log"
        self.stub = root / "serena-stub"
        self.stub.write_text(self._stub_serena())
        self.stub.chmod(0o755)
        (self.lib / "proxy.py").write_text(self._stub_proxy())
        (self.lib / "reaper.py").write_text(self._stub_reaper())
        self.env = os.environ.copy()
        self.env.update(
            {
                "SERENA_BIN": str(self.stub),
                "SERENA_PYTHON": sys.executable,
                "SERENA_SHARED_LIB": str(self.lib),
                "SERENA_SHARED_DIR": str(self.shared),
                "SERENA_SHARED_PORT_FIRST": "45100",
                "SERENA_SHARED_PORT_LAST": "45140",
                "SERENA_SHARED_READY_TIMEOUT": "5",
                "SERENA_STUB_LOG": str(self.stub_log),
                "PROXY_LOG": str(self.proxy_log),
                "REAPER_LOG": str(self.reaper_log),
                "REAL_REAPER": str(REAL_REAPER),
            }
        )
        self.addCleanup(self._kill_recorded)

    def _stub_serena(self) -> str:
        return textwrap.dedent(
            f"""\
            #!{sys.executable}
            import os, sys, socket, time
            log = os.environ["SERENA_STUB_LOG"]
            with open(log, "a", encoding="utf-8") as fh:
                fh.write("\\t".join(sys.argv[1:]) + "\\n")
            if "streamable-http" in sys.argv:
                delay = float(os.environ.get("SERENA_STUB_DELAY", "0") or "0")
                if delay:
                    with open(log, "a", encoding="utf-8") as fh:
                        fh.write("bound-wait\\n")
                    time.sleep(delay)
                port = int(sys.argv[sys.argv.index("--port") + 1])
                sock = socket.socket()
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind(("127.0.0.1", port))
                sock.listen(8)
                # Drain accepted connections. A listen socket that never
                # accept()s fills its backlog, and later connects time out,
                # which makes the port look closed.
                while True:
                    try:
                        conn, _addr = sock.accept()
                    except OSError:
                        time.sleep(0.2)
                        continue
                    conn.close()
            """
        )

    def _stub_proxy(self) -> str:
        return textwrap.dedent(
            """\
            import os, sys
            with open(os.environ["PROXY_LOG"], "a", encoding="utf-8") as fh:
                fh.write("\\t".join(sys.argv[1:]) + "\\n")
            """
        )

    def _stub_reaper(self) -> str:
        return textwrap.dedent(
            """\
            import os, sys
            with open(os.environ["REAPER_LOG"], "a", encoding="utf-8") as fh:
                fh.write(" ".join(sys.argv[1:]) + "\\n")
            if len(sys.argv) > 1 and sys.argv[1] in {
                "--capture", "--matches", "--once", "--key", "--port-open", "--hold-lock"
            }:
                real = os.environ["REAL_REAPER"]
                os.execv(sys.executable, [sys.executable, real, *sys.argv[1:]])
            raise SystemExit(0)
            """
        )

    def _kill_recorded(self) -> None:
        # Records may live under SERENA_SHARED_DIR overrides (the $HOME
        # cases), not only self.shared. Also kill any leftover stub whose
        # argv points at this test's binary, even if no record was written.
        if self.root.is_dir():
            for servers in self.root.rglob("servers"):
                if not servers.is_dir():
                    continue
                for rec in servers.iterdir():
                    if not rec.is_file() or rec.suffix == ".activity":
                        continue
                    self._kill_pid(_record_pid(rec))
        needle = str(self.stub).encode()
        proc = Path("/proc")
        if not proc.is_dir():
            return
        for entry in proc.iterdir():
            if not entry.name.isdigit():
                continue
            try:
                cmd = (entry / "cmdline").read_bytes()
            except OSError:
                continue
            if needle in cmd:
                self._kill_pid(int(entry.name))

    @staticmethod
    def _kill_pid(pid: int | None) -> None:
        if pid is None or pid <= 1:
            return
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass

    def run_launcher(
        self,
        args: list[str],
        *,
        cwd: Path,
        env: dict[str, str] | None = None,
        timeout: float = 15,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(LAUNCHER), *args],
            cwd=cwd,
            env=self.env if env is None else env,
            timeout=timeout,
            check=False,
            capture_output=True,
            text=True,
        )

    def test_unknown_argument_exits_2(self) -> None:
        result = self.run_launcher(["--bogus"], cwd=self.root)
        self.assertEqual(result.returncode, 2)
        self.assertIn("unknown argument", result.stderr)
        self.assertFalse(self.stub_log.exists())

    def test_shared_zero_uses_private_stdio(self) -> None:
        project = self.root / "proj"
        project.mkdir()
        (project / ".git").mkdir()
        env = self.env.copy()
        env["SERENA_SHARED"] = "0"
        result = self.run_launcher(["--context", "testctx"], cwd=project, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        line = self.stub_log.read_text(encoding="utf-8").strip()
        self.assertIn("start-mcp-server", line)
        self.assertIn("--project-from-cwd", line)
        self.assertNotIn("streamable-http", line)
        servers = self.shared / "servers"
        self.assertFalse(servers.exists() and any(servers.iterdir()))

    def test_no_project_marker_uses_private_stdio(self) -> None:
        project = self.root / "loose"
        project.mkdir()
        result = self.run_launcher(["--context", "testctx"], cwd=project)
        self.assertEqual(result.returncode, 0, result.stderr)
        line = self.stub_log.read_text(encoding="utf-8").strip()
        self.assertIn("--project-from-cwd", line)
        self.assertNotIn("streamable-http", line)

    def test_second_client_reuses_server(self) -> None:
        project = self.root / "proj"
        project.mkdir()
        (project / ".git").mkdir()
        first = self.run_launcher(["--context", "testctx"], cwd=project)
        self.assertEqual(first.returncode, 0, first.stderr)
        lines = [ln for ln in self.stub_log.read_text(encoding="utf-8").splitlines() if ln and ln != "bound-wait"]
        self.assertEqual(len(lines), 1)
        fields = lines[0].split("\t")
        self.assertIn("--transport", fields)
        self.assertIn("streamable-http", fields)
        self.assertIn("--host", fields)
        self.assertIn("127.0.0.1", fields)
        self.assertIn("--enable-web-dashboard", fields)
        self.assertIn("false", fields)
        self.assertEqual(fields[fields.index("--project") + 1], str(project.resolve()))
        record = _only_record(self.shared)
        data = _parse_record(record)
        port = int(data["port"])
        self.assertGreaterEqual(port, 45100)
        self.assertLessEqual(port, 45140)
        self.assertTrue(data["pid"].isdigit())
        self.assertRegex(data["start"], r"^linux:[0-9]+:[0-9a-f]{32}$")
        key = subprocess.check_output(
            [sys.executable, str(REAL_REAPER), "--key", "testctx", str(project.resolve())],
            text=True,
        ).strip()
        self.assertEqual(record.name, key)
        self.assertEqual(
            key,
            hashlib.sha256(b"testctx\0" + str(project.resolve()).encode()).hexdigest(),
        )
        proxy_lines = self.proxy_log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(proxy_lines, [f"http://127.0.0.1:{port}/mcp\t{record}.activity"])
        self.assertTrue(self.reaper_log.read_text(encoding="utf-8").strip())

        second = self.run_launcher(["--context", "testctx"], cwd=project)
        self.assertEqual(second.returncode, 0, second.stderr)
        again = [ln for ln in self.stub_log.read_text(encoding="utf-8").splitlines() if ln and ln != "bound-wait"]
        self.assertEqual(len(again), 1)
        self.assertEqual(len(self.proxy_log.read_text(encoding="utf-8").splitlines()), 2)

    def test_two_projects_get_different_ports(self) -> None:
        ports = []
        for name in ("one", "two"):
            project = self.root / name
            project.mkdir()
            (project / ".git").mkdir()
            result = self.run_launcher(["--context", "testctx"], cwd=project)
            self.assertEqual(result.returncode, 0, result.stderr)
        records = [p for p in (self.shared / "servers").iterdir() if p.is_file() and p.suffix != ".activity"]
        self.assertEqual(len(records), 2)
        ports = [_parse_record(p)["port"] for p in records]
        self.assertEqual(len(set(ports)), 2)
        http_lines = [
            ln for ln in self.stub_log.read_text(encoding="utf-8").splitlines() if "streamable-http" in ln
        ]
        self.assertEqual(len(http_lines), 2)

    def test_project_path_with_space(self) -> None:
        project = self.root / "proj ect"
        project.mkdir()
        (project / ".git").mkdir()
        result = self.run_launcher(["--context", "testctx"], cwd=project)
        self.assertEqual(result.returncode, 0, result.stderr)
        fields = self.stub_log.read_text(encoding="utf-8").splitlines()[0].split("\t")
        self.assertEqual(fields[fields.index("--project") + 1], str(project.resolve()))

    def test_stale_pid_starts_a_new_server(self) -> None:
        project = self.root / "proj"
        project.mkdir()
        (project / ".git").mkdir()
        key = subprocess.check_output(
            [sys.executable, str(REAL_REAPER), "--key", "testctx", str(project.resolve())],
            text=True,
        ).strip()
        servers = self.shared / "servers"
        servers.mkdir()
        (servers / key).write_text(
            "port=1\npid=2147483647\nstart=linux:1:0123456789abcdef0123456789abcdef\n",
            encoding="utf-8",
        )
        result = self.run_launcher(["--context", "testctx"], cwd=project)
        self.assertEqual(result.returncode, 0, result.stderr)
        http_lines = [
            ln for ln in self.stub_log.read_text(encoding="utf-8").splitlines() if "streamable-http" in ln
        ]
        self.assertEqual(len(http_lines), 1)
        self.assertNotEqual(_parse_record(servers / key)["pid"], "2147483647")

    def test_recorded_port_is_not_reused(self) -> None:
        project = self.root / "proj"
        project.mkdir()
        (project / ".git").mkdir()
        servers = self.shared / "servers"
        servers.mkdir()
        (servers / "othermachine").write_text("port=45100\npid=1\nstart=linux:1:0123456789abcdef0123456789abcdef\n")
        env = self.env.copy()
        env["SERENA_SHARED_PORT_FIRST"] = "45100"
        env["SERENA_SHARED_PORT_LAST"] = "45105"
        result = self.run_launcher(["--context", "testctx"], cwd=project, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        records = [p for p in servers.iterdir() if p.is_file() and p.name != "othermachine" and p.suffix != ".activity"]
        self.assertEqual(len(records), 1)
        self.assertNotEqual(_parse_record(records[0])["port"], "45100")

    def test_slow_start_does_not_block_other_project(self) -> None:
        project_a = self.root / "slow"
        project_b = self.root / "fast"
        project_a.mkdir()
        project_b.mkdir()
        (project_a / ".git").mkdir()
        (project_b / ".git").mkdir()
        env_a = self.env.copy()
        env_a["SERENA_STUB_DELAY"] = "3"
        env_a["SERENA_SHARED_READY_TIMEOUT"] = "10"
        proc = subprocess.Popen(
            ["bash", str(LAUNCHER), "--context", "testctx"],
            cwd=project_a,
            env=env_a,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(lambda: _finish(proc))
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and not _records(self.shared):
            if proc.poll() is not None:
                err = proc.stderr.read() if proc.stderr else ""
                self.fail(f"slow launcher exited early ({proc.returncode}): {err}")
            time.sleep(0.05)
        self.assertTrue(_records(self.shared), "slow project did not write a record")
        started = time.monotonic()
        result = self.run_launcher(["--context", "testctx"], cwd=project_b, timeout=8)
        elapsed = time.monotonic() - started
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertLess(elapsed, 2.0, f"second project waited {elapsed:.2f}s")
        ports = {_parse_record(p)["port"] for p in _records(self.shared)}
        self.assertEqual(len(ports), 2)
        _finish(proc)

    def test_home_marker_does_not_start_serena(self) -> None:
        home = self.root / "home"
        (home / ".serena").mkdir(parents=True)
        (home / ".serena" / "project.yml").write_text("\n", encoding="utf-8")
        (home / "sub").mkdir()
        env = self.env.copy()
        env["HOME"] = str(home)
        env["SERENA_SHARED_DIR"] = str(home / "state")
        result = self.run_launcher(["--context", "testctx"], cwd=home / "sub", env=env)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("refusing to index", result.stderr)
        self.assertFalse(self.stub_log.exists() and self.stub_log.read_text(encoding="utf-8").strip())

    def test_explicit_home_project_is_refused(self) -> None:
        home = self.root / "home"
        work = home / "work"
        work.mkdir(parents=True)
        (work / ".git").mkdir()
        env = self.env.copy()
        env["HOME"] = str(home)
        env["SERENA_SHARED_DIR"] = str(home / "state")
        result = self.run_launcher(
            ["--context", "testctx", "--project", str(home)],
            cwd=work,
            env=env,
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("refusing to index", result.stderr)
        self.assertFalse(self.stub_log.exists() and self.stub_log.read_text(encoding="utf-8").strip())

    def test_project_inside_home_still_starts(self) -> None:
        home = self.root / "home"
        work = home / "work"
        work.mkdir(parents=True)
        (work / ".git").mkdir()
        env = self.env.copy()
        env["HOME"] = str(home)
        env["SERENA_SHARED_DIR"] = str(home / "state")
        result = self.run_launcher(["--context", "testctx"], cwd=work, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        fields = self.stub_log.read_text(encoding="utf-8").splitlines()[0].split("\t")
        self.assertIn("streamable-http", fields)
        self.assertEqual(fields[fields.index("--project") + 1], str(work.resolve()))


def _parse_record(path: Path) -> dict[str, str]:
    data: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        data[key] = value
    return data


def _record_pid(path: Path) -> int | None:
    pid = _parse_record(path).get("pid", "")
    return int(pid) if pid.isdigit() else None


def _records(shared: Path) -> list[Path]:
    servers = shared / "servers"
    if not servers.is_dir():
        return []
    return [p for p in servers.iterdir() if p.is_file() and p.suffix != ".activity"]


def _only_record(shared: Path) -> Path:
    records = _records(shared)
    if len(records) != 1:
        raise AssertionError(f"expected one record, found {records}")
    return records[0]


def _finish(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is None:
        proc.kill()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)
    for stream in (proc.stdout, proc.stderr):
        if stream is not None:
            stream.close()


if __name__ == "__main__":
    unittest.main()
