"""Unit tests for serena-shared proxy.py and reaper.py."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import anyio
from mcp.shared.message import SessionMessage
from mcp.types import (
    METHOD_NOT_FOUND,
    JSONRPCError,
    JSONRPCMessage,
    JSONRPCNotification,
    JSONRPCRequest,
    JSONRPCResponse,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "lib"))

import proxy  # noqa: E402
import reaper  # noqa: E402


class TestProxy(unittest.TestCase):
    def test_pre_init_request_replied_locally_and_notification_dropped(self) -> None:
        async def scenario() -> None:
            client_in_w, client_in_r = anyio.create_memory_object_stream(10)
            server_out_w, server_out_r = anyio.create_memory_object_stream(10)
            client_out_w, client_out_r = anyio.create_memory_object_stream(10)

            session_id: list[str | None] = [None]
            init_state = {"initialized": False, "init_id": None, "terminated": False}

            # Enqueue: server/discover (pre-init), notification (pre-init), initialize
            await client_in_w.send(
                SessionMessage(
                    JSONRPCMessage(
                        JSONRPCRequest(jsonrpc="2.0", id=1, method="server/discover", params={})
                    )
                )
            )
            await client_in_w.send(
                SessionMessage(
                    JSONRPCMessage(
                        JSONRPCNotification(
                            jsonrpc="2.0", method="notifications/roots/list_changed", params={}
                        )
                    )
                )
            )
            await client_in_w.send(
                SessionMessage(
                    JSONRPCMessage(
                        JSONRPCRequest(jsonrpc="2.0", id=2, method="initialize", params={})
                    )
                )
            )
            await client_in_w.aclose()

            with mock.patch("proxy.os._exit") as mock_exit, mock.patch("proxy.httpx.delete"):
                await proxy._pump_client_to_server(
                    client_in_r,
                    server_out_w,
                    client_out_w,
                    "http://127.0.0.1:29100/mcp",
                    lambda: session_id[0],
                    init_state,
                )
                mock_exit.assert_called_once_with(0)

            # Client should receive local -32601 error for server/discover
            reply = client_out_r.receive_nowait()
            self.assertIsInstance(reply.message.root, JSONRPCError)
            self.assertEqual(reply.message.root.id, 1)
            self.assertEqual(reply.message.root.error.code, METHOD_NOT_FOUND)

            # Server should ONLY receive the initialize request (notification was dropped)
            forwarded = server_out_r.receive_nowait()
            self.assertIsInstance(forwarded.message.root, JSONRPCRequest)
            self.assertEqual(forwarded.message.root.method, "initialize")
            self.assertEqual(init_state["init_id"], 2)
            with self.assertRaises(anyio.WouldBlock):
                server_out_r.receive_nowait()

            for stream in (client_in_r, server_out_w, server_out_r, client_out_w, client_out_r):
                await stream.aclose()

        anyio.run(scenario)

    def test_server_to_client_marks_initialized(self) -> None:
        async def scenario() -> None:
            server_in_w, server_in_r = anyio.create_memory_object_stream(10)
            client_out_w, client_out_r = anyio.create_memory_object_stream(10)
            init_state = {"initialized": False, "init_id": 2, "terminated": False}

            await server_in_w.send(
                SessionMessage(
                    JSONRPCMessage(JSONRPCResponse(jsonrpc="2.0", id=2, result={"ok": True}))
                )
            )
            await server_in_w.aclose()

            with mock.patch("proxy.os._exit"), mock.patch("proxy.httpx.delete"):
                await proxy._pump_server_to_client(
                    server_in_r,
                    client_out_w,
                    "http://127.0.0.1:29100/mcp",
                    lambda: "sess-123",
                    init_state,
                )

            self.assertTrue(init_state["initialized"])
            msg = client_out_r.receive_nowait()
            self.assertIsInstance(msg.message.root, JSONRPCResponse)
            self.assertEqual(msg.message.root.id, 2)

            for stream in (server_in_r, client_out_w, client_out_r):
                await stream.aclose()

        anyio.run(scenario)

    def test_terminate_session_fires_once(self) -> None:
        init_state = {"terminated": False}
        with mock.patch("proxy.httpx.delete") as mock_delete:
            proxy._terminate_session("http://127.0.0.1:29100/mcp", "abc123", init_state)
            proxy._terminate_session("http://127.0.0.1:29100/mcp", "abc123", init_state)
            mock_delete.assert_called_once_with(
                "http://127.0.0.1:29100/mcp",
                headers={"mcp-session-id": "abc123"},
                timeout=1.0,
            )


class TestReaper(unittest.TestCase):
    def test_parse_record_and_reap_stale_and_idle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            servers = Path(tmp) / "servers"
            servers.mkdir()
            token = "linux:100:0123456789abcdef0123456789abcdef"

            dead = servers / "deadkey"
            dead.write_text("port=29100\npid=99999999\ncontext='antigravity'\nproject='/tmp/p'\n")
            dead_act = servers / "deadkey.activity"
            dead_act.touch()

            # _stop is mocked, so a verified idle server is still the same process.
            idle = servers / "idlekey"
            idle.write_text(
                f"port=29101\npid=12345\nstart={token}\ncontext='codex'\nproject='/tmp/p2'\n"
            )
            idle_act = servers / "idlekey.activity"
            idle_act.touch()
            os.utime(idle_act, (1000.0, 1000.0))

            def matches(pid: int, got: str) -> bool:
                return pid == 12345 and got == token

            with (
                mock.patch.object(reaper, "SERVERS_DIR", servers),
                mock.patch.object(reaper, "IDLE_SECONDS", 1800),
                mock.patch.object(reaper, "_pid_alive", side_effect=lambda p: p == 12345),
                mock.patch.object(reaper, "token_matches", side_effect=matches),
                mock.patch.object(reaper, "_stop") as mock_stop,
            ):
                stopped = reaper.reap_once(now=5000.0)

            self.assertEqual(stopped, 0)
            mock_stop.assert_called_once_with(12345, token)
            self.assertFalse(dead.exists())
            self.assertFalse(dead_act.exists())
            self.assertTrue(idle.exists())
            self.assertTrue(idle_act.exists())

    def test_reap_removes_record_when_stop_clears_the_process(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            servers = Path(tmp) / "servers"
            servers.mkdir()
            token = "linux:100:0123456789abcdef0123456789abcdef"
            idle = servers / "idlekey"
            idle.write_text(f"port=29101\npid=12345\nstart={token}\ncontext='codex'\nproject='/tmp/p2'\n")
            idle_act = servers / "idlekey.activity"
            idle_act.touch()
            os.utime(idle_act, (1000.0, 1000.0))
            alive = {"value": True}

            def stop(pid: int, got: str) -> None:
                self.assertEqual((pid, got), (12345, token))
                alive["value"] = False

            with (
                mock.patch.object(reaper, "SERVERS_DIR", servers),
                mock.patch.object(reaper, "IDLE_SECONDS", 1800),
                mock.patch.object(reaper, "_pid_alive", side_effect=lambda _p: alive["value"]),
                mock.patch.object(reaper, "token_matches", return_value=True),
                mock.patch.object(reaper, "_stop", side_effect=stop),
            ):
                stopped = reaper.reap_once(now=5000.0)

            self.assertEqual(stopped, 1)
            self.assertFalse(idle.exists())
            self.assertFalse(idle_act.exists())

    def test_reap_drops_mismatched_identity_without_signaling(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            servers = Path(tmp) / "servers"
            servers.mkdir()
            token = "linux:1:0123456789abcdef0123456789abcdef"
            record = servers / "mine"
            record.write_text(f"port=1\npid={os.getpid()}\nstart={token}\n")
            activity = servers / "mine.activity"
            activity.touch()
            os.utime(activity, (1000.0, 1000.0))
            with (
                mock.patch.object(reaper, "SERVERS_DIR", servers),
                mock.patch.object(reaper, "IDLE_SECONDS", 1800),
                mock.patch.object(reaper, "_stop") as mock_stop,
                mock.patch("reaper.os.kill") as mock_kill,
                mock.patch("reaper.os.killpg") as mock_killpg,
            ):
                stopped = reaper.reap_once(now=5000.0)
            self.assertEqual(stopped, 0)
            mock_stop.assert_not_called()
            mock_kill.assert_not_called()
            mock_killpg.assert_not_called()
            self.assertFalse(record.exists())
            self.assertFalse(activity.exists())

    def test_reap_keeps_verified_fresh_server(self) -> None:
        nonce = "abcdef0123456789abcdef0123456789"
        env = os.environ.copy()
        env["SERENA_SHARED_NONCE"] = nonce
        proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            env=env,
            start_new_session=True,
        )
        try:
            token = reaper.capture_token(proc.pid, nonce)
            self.assertTrue(token.startswith("linux:"))
            self.assertTrue(reaper.token_matches(proc.pid, token))
            with tempfile.TemporaryDirectory() as tmp:
                servers = Path(tmp) / "servers"
                servers.mkdir()
                record = servers / "fresh"
                record.write_text(f"port=9\npid={proc.pid}\nstart={token}\ncontext=c\nproject=/p\n")
                activity = servers / "fresh.activity"
                activity.touch()
                with (
                    mock.patch.object(reaper, "SERVERS_DIR", servers),
                    mock.patch.object(reaper, "IDLE_SECONDS", 1800),
                    mock.patch.object(reaper, "_stop") as mock_stop,
                ):
                    stopped = reaper.reap_once(now=time.time())
                self.assertEqual(stopped, 0)
                mock_stop.assert_not_called()
                self.assertTrue(record.exists())
                self.assertTrue(activity.exists())
        finally:
            proc.kill()
            proc.wait(timeout=5)

    def test_reap_stops_verified_idle_process(self) -> None:
        nonce = "fedcba9876543210fedcba9876543210"
        env = os.environ.copy()
        env["SERENA_SHARED_NONCE"] = nonce
        proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            env=env,
            start_new_session=True,
        )
        try:
            token = reaper.capture_token(proc.pid, nonce)
            self.assertNotEqual(token, "")
            with tempfile.TemporaryDirectory() as tmp:
                servers = Path(tmp) / "servers"
                servers.mkdir()
                record = servers / "old"
                record.write_text(f"port=9\npid={proc.pid}\nstart={token}\ncontext=c\nproject=/p\n")
                activity = servers / "old.activity"
                activity.touch()
                os.utime(activity, (1000.0, 1000.0))
                with (
                    mock.patch.object(reaper, "SERVERS_DIR", servers),
                    mock.patch.object(reaper, "IDLE_SECONDS", 1800),
                ):
                    stopped = reaper.reap_once(now=5000.0)
                self.assertEqual(stopped, 1)
                self.assertFalse(record.exists())
            proc.wait(timeout=5)
            self.assertIsNotNone(proc.returncode)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)

    def test_reap_drops_record_without_pid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            servers = Path(tmp) / "servers"
            servers.mkdir()
            record = servers / "empty"
            record.write_text("context='x'\n")
            with (
                mock.patch.object(reaper, "SERVERS_DIR", servers),
                mock.patch.object(reaper, "_stop") as mock_stop,
            ):
                stopped = reaper.reap_once(now=1.0)
            self.assertEqual(stopped, 0)
            mock_stop.assert_not_called()
            self.assertFalse(record.exists())

    def test_reap_leaves_non_numeric_pid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            servers = Path(tmp) / "servers"
            servers.mkdir()
            record = servers / "bad"
            record.write_text("pid=abc\n")
            with (
                mock.patch.object(reaper, "SERVERS_DIR", servers),
                mock.patch.object(reaper, "_stop") as mock_stop,
            ):
                stopped = reaper.reap_once(now=1.0)
            self.assertEqual(stopped, 0)
            mock_stop.assert_not_called()
            self.assertTrue(record.exists())

    def test_capture_token_round_trip_and_cli(self) -> None:
        nonce = "0123456789abcdef0123456789abcdef"
        env = os.environ.copy()
        env["SERENA_SHARED_NONCE"] = nonce
        proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            env=env,
            start_new_session=True,
        )
        reaper_py = REPO_ROOT / "lib" / "reaper.py"
        try:
            token = reaper.capture_token(proc.pid, nonce)
            self.assertRegex(token, r"^linux:[0-9]+:" + nonce + r"$")
            self.assertTrue(reaper.token_matches(proc.pid, token))
            flipped = token[:-1] + ("0" if token[-1] != "0" else "1")
            self.assertFalse(reaper.token_matches(proc.pid, flipped))
            matched = subprocess.run(
                [sys.executable, str(reaper_py), "--matches", str(proc.pid), token],
                check=False,
            )
            self.assertEqual(matched.returncode, 0)
            missing = subprocess.run(
                [sys.executable, str(reaper_py), "--matches", "2147483647", token],
                check=False,
            )
            self.assertEqual(missing.returncode, 1)
            captured = subprocess.run(
                [sys.executable, str(reaper_py), "--capture", str(proc.pid), nonce],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(captured.returncode, 0)
            self.assertEqual(captured.stdout.strip(), token)
        finally:
            proc.kill()
            proc.wait(timeout=5)

    def test_server_key_is_sha256_of_context_nul_project(self) -> None:
        import hashlib

        digest = reaper.server_key("ctx", "proj ect")
        self.assertEqual(digest, hashlib.sha256(b"ctx\0proj ect").hexdigest())
        sha = shutil.which("sha256sum")
        if sha:
            proc = subprocess.run(
                [sha],
                input=b"ctx\0proj ect",
                capture_output=True,
                check=True,
            )
            self.assertEqual(proc.stdout.split()[0].decode(), digest)

    def test_port_is_open_against_a_real_listener(self) -> None:
        import socket

        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        port = sock.getsockname()[1]
        try:
            self.assertTrue(reaper.port_is_open(port))
        finally:
            sock.close()
        self.assertFalse(reaper.port_is_open(port))

    def test_hold_lock_excludes_a_second_holder(self) -> None:
        reaper_py = REPO_ROOT / "lib" / "reaper.py"
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "lock")
            first = subprocess.Popen(
                [sys.executable, str(reaper_py), "--hold-lock", path],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
            )
            second = None
            try:
                self.assertEqual(first.stdout.readline(), "ok\n")
                second = subprocess.Popen(
                    [sys.executable, str(reaper_py), "--hold-lock", path],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    text=True,
                )
                got: list[str] = []

                def read_second() -> None:
                    assert second is not None and second.stdout is not None
                    got.append(second.stdout.readline())

                waiter = threading.Thread(target=read_second)
                waiter.start()
                waiter.join(0.4)
                self.assertTrue(waiter.is_alive())
                self.assertEqual(got, [])
                assert first.stdin is not None
                first.stdin.close()
                first.wait(timeout=5)
                waiter.join(2)
                self.assertEqual(got, ["ok\n"])
            finally:
                for proc in (first, second):
                    if proc is None:
                        continue
                    for stream in (proc.stdin, proc.stdout):
                        if stream is not None:
                            stream.close()
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=5)

    def test_classify_snapshot_keeps_foreign_groups_inside_the_tree(self) -> None:
        groups, singles = reaper.classify_snapshot({10: 10, 20: 20, 21: 20, 30: 99})
        self.assertEqual(groups, {10, 20})
        self.assertEqual(singles, {30})

    def test_snapshot_tree_includes_self(self) -> None:
        snap = reaper.snapshot_tree(os.getpid())
        self.assertIn(os.getpid(), snap)
        pgid, start = snap[os.getpid()]
        self.assertIsInstance(pgid, int)
        self.assertTrue(start.isdigit())

    def test_stop_signals_only_snapshot_leaders_and_outside_singles(self) -> None:
        snap = {10: (10, "s10"), 20: (20, "s20"), 21: (20, "s20"), 30: (99, "s30")}

        def start_id(pid: int) -> str:
            return snap[pid][1]

        with (
            mock.patch.object(reaper, "token_matches", return_value=True),
            mock.patch.object(reaper, "snapshot_tree", return_value=snap) as snap_mock,
            mock.patch.object(reaper, "_start_id", side_effect=start_id),
            mock.patch.object(reaper, "_pid_alive", return_value=False),
            mock.patch("reaper.os.killpg") as killpg,
            mock.patch("reaper.os.kill") as kill,
        ):
            reaper._stop(10, "linux:1:0123456789abcdef0123456789abcdef")

        self.assertEqual(snap_mock.call_count, 1)
        term_groups = sorted(c.args[0] for c in killpg.call_args_list if c.args[1] == signal.SIGTERM)
        kill_groups = sorted(c.args[0] for c in killpg.call_args_list if c.args[1] == signal.SIGKILL)
        self.assertEqual(term_groups, [10, 20])
        self.assertEqual(kill_groups, [10, 20])
        self.assertNotIn(99, [c.args[0] for c in killpg.call_args_list])
        term_singles = sorted(c.args[0] for c in kill.call_args_list if c.args[1] == signal.SIGTERM)
        kill_singles = sorted(c.args[0] for c in kill.call_args_list if c.args[1] == signal.SIGKILL)
        self.assertEqual(term_singles, [30])
        self.assertEqual(kill_singles, [30])

    def test_stop_does_nothing_when_identity_mismatches(self) -> None:
        with (
            mock.patch.object(reaper, "token_matches", return_value=False),
            mock.patch.object(reaper, "snapshot_tree") as snap,
            mock.patch("reaper.os.killpg") as killpg,
            mock.patch("reaper.os.kill") as kill,
        ):
            reaper._stop(10, "linux:1:0123456789abcdef0123456789abcdef")
        snap.assert_not_called()
        killpg.assert_not_called()
        kill.assert_not_called()


if __name__ == "__main__":
    unittest.main()
