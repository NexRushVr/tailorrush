# SPDX-License-Identifier: GPL-3.0-or-later
"""The Blender MCP bridge requires explicit opt-in before a remote connection."""
from __future__ import annotations

import unittest
from unittest.mock import patch

from helpers import REPO_ROOT, load_module_from_path

bridge = load_module_from_path(
    REPO_ROOT / "tools" / "mcp" / "blender_lab_bridge.py", "tailorrush_blender_bridge"
)


class TestBlenderBridge(unittest.TestCase):
    def test_loopback_hosts_are_accepted(self):
        for host, expected in (("LocalHost.", "127.0.0.1"), ("127.0.0.2", "127.0.0.2"),
                               ("::1", "::1")):
            with self.subTest(host=host):
                self.assertEqual(bridge.connection_host(host), expected)

    def test_remote_host_is_rejected_before_opening_a_socket(self):
        with patch.object(bridge, "HOST", "remote.example"), patch.object(bridge.socket, "create_connection") as connect:
            with self.assertRaisesRegex(ValueError, "--allow-remote"):
                bridge.blender_execute("pass")
        connect.assert_not_called()

    def test_remote_host_can_be_explicitly_enabled(self):
        self.assertEqual(bridge.connection_host("remote.example", allow_remote=True), "remote.example")
