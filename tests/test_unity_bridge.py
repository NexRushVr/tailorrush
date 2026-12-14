# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/mcp/unity_bridge.py (no Unity, no network).

The bridge client is exercised against a fake socket that speaks the editor bridge's
protocol (WELCOME line, 8-byte big-endian length frames).

Run:  python -m unittest tests.test_unity_bridge -v   (from the repo root)
"""
from __future__ import annotations

import json
import struct
import sys
import unittest

from helpers import HermeticTestCase, REPO_ROOT, write

MCP_DIR = REPO_ROOT / "tools" / "mcp"
if str(MCP_DIR) not in sys.path:
    sys.path.insert(0, str(MCP_DIR))

import unity_bridge  # noqa: E402


class FakeSocket:
    """Serves a scripted byte stream in small chunks and records what was sent."""

    def __init__(self, incoming: bytes, chunk: int = 7):
        self.incoming = incoming
        self.chunk = chunk
        self.sent = b""
        self.closed = False
        self.timeout = None

    def recv(self, n):
        take = min(n, self.chunk)
        data, self.incoming = self.incoming[:take], self.incoming[take:]
        return data

    def sendall(self, data):
        self.sent += data

    def settimeout(self, t):
        self.timeout = t

    def close(self):
        self.closed = True


def frame(obj) -> bytes:
    body = json.dumps(obj).encode("utf-8")
    return struct.pack(">Q", len(body)) + body


WELCOME = b"WELCOME UNITY-MCP 1 FRAMING=1\n"


class TestFraming(unittest.TestCase):
    def test_round_trip_through_small_chunks(self):
        msg = {"type": "execute_code", "params": {"code": "return \"h\u00e9\";"}}
        sock = FakeSocket(unity_bridge.encode_frame(msg), chunk=3)
        self.assertEqual(unity_bridge.read_frame(sock), msg)

    def test_header_is_eight_byte_big_endian_length(self):
        data = unity_bridge.encode_frame({"a": 1})
        (n,) = struct.unpack(">Q", data[:8])
        self.assertEqual(n, len(data) - 8)

    def test_truncated_frame_raises(self):
        data = unity_bridge.encode_frame({"a": "long enough"})[:-3]
        with self.assertRaises(unity_bridge.BridgeError):
            unity_bridge.read_frame(FakeSocket(data))

    def test_welcome_required(self):
        self.assertIn("FRAMING=1", unity_bridge.read_welcome(FakeSocket(WELCOME)))
        with self.assertRaises(unity_bridge.BridgeError):
            unity_bridge.read_welcome(FakeSocket(b"HTTP/1.1 400 Bad Request\n"))
        with self.assertRaises(unity_bridge.BridgeError):
            unity_bridge.read_welcome(FakeSocket(b"WELCOME UNITY-MCP 1 FRAMING=2\n"))


class TestCall(unittest.TestCase):
    def _connect(self, reply):
        self.sockets = []

        def connect(addr, timeout):
            self.assertEqual(addr[0], "127.0.0.1")
            sock = FakeSocket(WELCOME + frame(reply))
            self.sockets.append(sock)
            return sock
        return connect

    def _sent(self):
        data = self.sockets[0].sent
        return json.loads(data[8:].decode("utf-8"))

    def test_execute_code_keeps_safety_checks_on_by_default(self):
        reply = {"status": "success", "result": {"success": True, "data": {"result": "STARTED 'MyAvatar'"}}}
        out = unity_bridge.execute_code(6400, "return 1;", connect=self._connect(reply))
        self.assertEqual(out, "STARTED 'MyAvatar'")
        sent = self._sent()
        self.assertEqual(sent["type"], "execute_code")
        self.assertEqual(sent["params"]["action"], "execute")
        self.assertIs(sent["params"]["safety_checks"], True)
        self.assertTrue(self.sockets[0].closed)

    def test_unsafe_only_when_asked(self):
        reply = {"result": {"data": {"result": "ok"}}}
        unity_bridge.execute_code(6400, "return 1;", safety_checks=False, connect=self._connect(reply))
        self.assertIs(self._sent()["params"]["safety_checks"], False)

    def test_error_reply_raises(self):
        reply = {"status": "error", "error": "compile error CS1002"}
        with self.assertRaises(unity_bridge.BridgeError):
            unity_bridge.execute_code(6400, "return", connect=self._connect(reply))

    def test_connection_refused_is_a_bridge_error(self):
        def refuse(addr, timeout):
            raise ConnectionRefusedError("refused")
        with self.assertRaises(unity_bridge.BridgeError):
            unity_bridge.call(6400, {}, connect=refuse)

    def test_console_message_shape(self):
        msg = unity_bridge.read_console_message(20, "[AVATAR_PIPELINE]")
        self.assertEqual(msg["type"], "read_console")
        self.assertEqual(msg["params"]["filter_text"], "[AVATAR_PIPELINE]")
        self.assertEqual(msg["params"]["count"], 20)


class TestPortDiscovery(HermeticTestCase):
    def test_newest_status_file_for_the_project_wins(self):
        status = self.tmp / "status"
        write(status / "unity-mcp-port-aaa.json", json.dumps(
            {"unity_port": 6401, "created_date": "2026-01-01T00:00:00Z", "project_path": "D:/VRChatProjects/MyAvatar/Assets"}))
        write(status / "unity-mcp-port-bbb.json", json.dumps(
            {"unity_port": 6402, "created_date": "2026-02-01T00:00:00Z", "project_path": "d:\\vrchatprojects\\myavatar\\Assets"}))
        write(status / "unity-mcp-port-ccc.json", json.dumps(
            {"unity_port": 6403, "created_date": "2026-03-01T00:00:00Z", "project_path": "D:/VRChatProjects/MyAvatarRed/Assets"}))
        write(status / "unity-mcp-port-bad.json", "not json")
        self.assertEqual(unity_bridge.find_port("D:\\VRChatProjects\\MyAvatar", status), 6402)
        self.assertEqual(unity_bridge.find_port("D:/VRChatProjects/MyAvatarRed/", status), 6403)
        self.assertIsNone(unity_bridge.find_port("D:/VRChatProjects/Other", status))


if __name__ == "__main__":
    unittest.main()
