#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Talk to the MCP for Unity editor bridge directly over TCP (Python standard library only).

Why this exists
---------------
Claude Code reaches Unity through the MCP for Unity server. Two situations need a way around it:

- the server timed out at session start, so its tools never appear in that session even after
  the editor reconnects;
- work that outlives the bridge's own 30 s command limit ("Command processing timed out after
  30000 ms"): the C# keeps running in the editor, so start it with a short call and poll.

Wire protocol of the editor-side bridge (observed with MCP for Unity 10.2.0)
--------------------------------------------------------------------------
Connect to 127.0.0.1:<port> and read one line, ``WELCOME UNITY-MCP 1 FRAMING=1``. From then on
every message, in both directions, is an 8-byte big-endian length followed by UTF-8 JSON::

    {"type": "execute_code", "params": {"action": "execute", "code": "<C# method body>",
                                        "safety_checks": true}}
    {"type": "read_console", "params": {"action": "get", "types": ["log", "error"],
                                        "count": 50, "filter_text": "[AVATAR_PIPELINE]"}}

The code is a method body: ``return`` a string to get text back. Some bridge builds compile it as
C# 6 (no string interpolation); fully qualify types and write ``UnityEngine.Object``.

Safety checks stay ON unless you pass --unsafe. With them on, the bridge refuses calls such as
AssetDatabase.DeleteAsset; put deletions in reviewed editor scripts instead of turning them off.

Each editor writes its port to ``~/.unity-mcp/unity-mcp-port-<hash>.json``
(``{"unity_port": N, "project_path": ".../Assets"}``). ``--project`` picks the newest file for a
project; the files are never cleaned up, so a stale one can name a port nobody listens on.

Usage
-----
    python unity_bridge.py port    --project <project dir>
    python unity_bridge.py exec    (--port N | --project DIR) [--timeout S] [--unsafe] "<code>"
    python unity_bridge.py exec    (--port N | --project DIR) @snippet.cs
    python unity_bridge.py console (--port N | --project DIR) [--filter TEXT] [--count N]
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import socket
import struct
import sys
from pathlib import Path

HOST = "127.0.0.1"
WELCOME_PREFIX = b"WELCOME UNITY-MCP"
MAX_WELCOME = 1024
MAX_FRAME = 256 * 1024 * 1024


class BridgeError(RuntimeError):
    """The bridge could not be reached or answered something unexpected."""


# ---------------------------------------------------------------------------
# Framing
# ---------------------------------------------------------------------------

def encode_frame(message: dict) -> bytes:
    body = json.dumps(message).encode("utf-8")
    return struct.pack(">Q", len(body)) + body


def read_exact(sock, n: int) -> bytes:
    data = b""
    while len(data) < n:
        chunk = sock.recv(min(65536, n - len(data)))
        if not chunk:
            raise BridgeError(f"connection closed after {len(data)} of {n} bytes")
        data += chunk
    return data


def read_frame(sock) -> dict:
    (n,) = struct.unpack(">Q", read_exact(sock, 8))
    if n > MAX_FRAME:
        raise BridgeError(f"frame of {n} bytes is larger than {MAX_FRAME}; not a bridge reply")
    return json.loads(read_exact(sock, n).decode("utf-8"))


def read_welcome(sock) -> str:
    line = b""
    while not line.endswith(b"\n"):
        chunk = sock.recv(1)
        if not chunk:
            raise BridgeError("connection closed before the bridge's WELCOME line")
        line += chunk
        if len(line) > MAX_WELCOME:
            raise BridgeError("no WELCOME line from the bridge; is this the MCP for Unity port?")
    text = line.decode("utf-8", "replace").strip()
    if not line.startswith(WELCOME_PREFIX):
        raise BridgeError(f"unexpected greeting {text!r}; is this the MCP for Unity port?")
    if "FRAMING=1" not in text:
        raise BridgeError(f"unsupported bridge framing in {text!r}")
    return text


def call(port: int, message: dict, timeout: float = 60.0, connect=socket.create_connection) -> dict:
    """Send one message and return the parsed reply."""
    try:
        sock = connect((HOST, port), timeout)
    except OSError as e:
        raise BridgeError(f"nothing listening on {HOST}:{port} ({e}); is the editor open with MCP for Unity?") from e
    try:
        sock.settimeout(timeout)
        read_welcome(sock)
        sock.sendall(encode_frame(message))
        return read_frame(sock)
    except socket.timeout as e:
        raise BridgeError(f"no reply within {timeout:g} s (the bridge cuts commands at 30 s; start long work and poll)") from e
    finally:
        try:
            sock.close()
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Messages
# ---------------------------------------------------------------------------

def execute_code_message(code: str, safety_checks: bool = True) -> dict:
    return {"type": "execute_code",
            "params": {"action": "execute", "code": code, "safety_checks": bool(safety_checks)}}


def read_console_message(count: int = 50, filter_text: str = "", types=("log", "warning", "error")) -> dict:
    params = {"action": "get", "types": list(types), "count": int(count)}
    if filter_text:
        params["filter_text"] = filter_text
    return {"type": "read_console", "params": params}


def extract_result(reply: dict):
    """The value an execute_code call returned, or None when the reply carries none."""
    res = reply.get("result", reply) if isinstance(reply, dict) else None
    data = res.get("data") if isinstance(res, dict) else None
    return data.get("result") if isinstance(data, dict) else None


def reply_error(reply: dict) -> str | None:
    """An error message from the reply, if the bridge reported one."""
    if not isinstance(reply, dict):
        return "reply is not a JSON object"
    res = reply.get("result", reply)
    if isinstance(res, dict):
        if res.get("success") is False or res.get("status") == "error":
            return str(res.get("error") or res.get("message") or res)
    if reply.get("status") == "error":
        return str(reply.get("error") or reply.get("message") or reply)
    return None


def execute_code(port: int, code: str, timeout: float = 60.0, safety_checks: bool = True, connect=socket.create_connection):
    """Run a C# method body in the editor and return what it returned (a string, usually)."""
    reply = call(port, execute_code_message(code, safety_checks), timeout, connect)
    err = reply_error(reply)
    if err:
        raise BridgeError(err)
    return extract_result(reply)


def default_status_dir() -> Path:
    return Path(os.path.expanduser("~")) / ".unity-mcp"


def _norm_project(path: str) -> str:
    p = str(path).replace("\\", "/").rstrip("/")
    if p.lower().endswith("/assets"):
        p = p[:-len("/assets")]
    return os.path.normcase(p).replace("\\", "/").lower()


def find_port(project, status_dir: Path | None = None) -> int | None:
    """Port of the newest status file that names this project, or None."""
    status_dir = Path(status_dir) if status_dir else default_status_dir()
    want = _norm_project(project)
    best = None
    for f in glob.glob(str(status_dir / "unity-mcp-port-*.json")):
        try:
            data = json.loads(Path(f).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or _norm_project(data.get("project_path", "")) != want:
            continue
        port = data.get("unity_port")
        if not isinstance(port, int):
            continue
        key = (str(data.get("created_date", "")), os.path.getmtime(f))
        if best is None or key > best[0]:
            best = (key, port)
    return best[1] if best else None


def resolve_port(port: int | None, project: str | None) -> int:
    if port:
        return port
    if project:
        found = find_port(project)
        if found:
            return found
        raise BridgeError(f"no MCP for Unity status file names {project}; open the project in Unity with the "
                          "MCP for Unity package, or pass --port")
    raise BridgeError("pass --port N or --project <dir>")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _add_target(p):
    p.add_argument("--port", type=int, help="bridge port (see ~/.unity-mcp/unity-mcp-port-*.json)")
    p.add_argument("--project", help="Unity project folder; finds the port from the status files")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Direct client for the MCP for Unity editor bridge.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_port = sub.add_parser("port", help="print the bridge port recorded for a project")
    p_port.add_argument("--project", required=True)
    p_exec = sub.add_parser("exec", help="run a C# method body in the editor")
    _add_target(p_exec)
    p_exec.add_argument("--timeout", type=float, default=60.0)
    p_exec.add_argument("--unsafe", action="store_true", help="turn the bridge's safety checks off for this call")
    p_exec.add_argument("code", help="C# method body, or @file to read it from a file")
    p_con = sub.add_parser("console", help="read recent console entries")
    _add_target(p_con)
    p_con.add_argument("--filter", default="")
    p_con.add_argument("--count", type=int, default=50)
    p_con.add_argument("--timeout", type=float, default=30.0)
    args = ap.parse_args(argv)

    try:
        if args.cmd == "port":
            port = find_port(args.project)
            if port is None:
                print(f"no MCP for Unity status file names {args.project}", file=sys.stderr)
                return 1
            print(port)
            return 0
        port = resolve_port(args.port, args.project)
        if args.cmd == "exec":
            code = args.code
            if code.startswith("@"):
                code = Path(code[1:]).read_text(encoding="utf-8")
            out = execute_code(port, code, args.timeout, safety_checks=not args.unsafe)
            print(out if out is not None else "(no return value)")
            return 0
        reply = call(port, read_console_message(args.count, args.filter), args.timeout)
        print(json.dumps(reply, indent=2, ensure_ascii=True)[:20000])
        return 0
    except BridgeError as e:
        print(f"unity_bridge: {e}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
