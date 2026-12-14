#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""stdio MCP bridge for Blender's OFFICIAL MCP add-on (Blender Lab, extension id
"lab_blender_org.mcp", Blender >= 5.1).

Why this exists
---------------
The official add-on runs a plain TCP server inside Blender (default
localhost:9876) speaking NUL-terminated JSON, not MCP. MCP clients speak
JSON-RPC over stdio. This process is the missing half: MCP on stdin/stdout,
NUL-framed JSON on the socket.

Wire protocol of the add-on (read from its source, verified live with add-on 1.0.0):

    request   {"type": "execute", "code": <str>, "strict_json": <bool>} + "\\0"
    response  {"status": "ok"|"error", "result": ..., "stdout": ..., "stderr": ...,
               "message": ...} + "\\0"

"strict_json" is REQUIRED - omitting it returns "Internal error: a blender_mcp
tool sent a request without the required 'strict_json' boolean key". With
strict_json false the add-on coerces non-serialisable results via repr()
instead of failing.

Inside the executed code, assign a dict to a variable named "result" to return
data (result = {"names": names}); print() output comes back as stdout.

This is NOT the protocol of the third-party "blender-mcp" add-on, which also
defaults to port 9876 but frames bare JSON with no terminator. Running both
add-ons at once is what produces "Incomplete JSON response received" in that
add-on's client, while this bridge waits for a reply that never comes. Only one
of them may own the port.

Usage
-----
    python blender_lab_bridge.py            serve MCP over stdio (what Claude Code runs)
    python blender_lab_bridge.py --check    make one test call to Blender, print the result, exit
    python blender_lab_bridge.py --version  print the bridge version
    python blender_lab_bridge.py --help     print this text (never connects)
    --allow-remote                          opt in to a non-loopback BLENDER_MCP_HOST (plaintext, unauthenticated)

Environment
-----------
    BLENDER_MCP_HOST             default localhost (non-loopback needs --allow-remote)
    BLENDER_MCP_PORT             default 9876 (must match the add-on's Port preference)
    BLENDER_MCP_CONNECT_TIMEOUT  seconds to wait for the TCP connection, default 10
    BLENDER_MCP_TIMEOUT          seconds to wait for one call's reply, default 300
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
import socket
import sys

HOST = os.environ.get("BLENDER_MCP_HOST", "localhost")
PORT = int(os.environ.get("BLENDER_MCP_PORT", "9876"))
CONNECT_TIMEOUT = float(os.environ.get("BLENDER_MCP_CONNECT_TIMEOUT", "10"))
CALL_TIMEOUT = float(os.environ.get("BLENDER_MCP_TIMEOUT", "300"))

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "tailorrush-blender", "version": "1.1.0"}

TOOLS = [
    {
        "name": "execute_blender_code",
        "description": (
            "Run Python inside the running Blender instance via Blender's official MCP "
            "add-on. Assign a dict to a variable named `result` to return data "
            "(result = {\"names\": names}); print() output is returned as stdout. `bpy` is "
            "available. Prefer small, incremental steps -- state persists between calls "
            "because it runs in the live session."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "code": {"type": "string", "description": "Python source to execute in Blender."},
                "strict_json": {
                    "type": "boolean",
                    "description": (
                        "If true, fail when `result` is not JSON-serialisable. If false "
                        "(default) non-serialisable values are coerced with repr()."
                    ),
                    "default": False,
                },
            },
            "required": ["code"],
        },
    }
]


def connection_host(host: str, *, allow_remote: bool = False) -> str:
    if host.rstrip(".").casefold() == "localhost":
        return "127.0.0.1"
    try:
        loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = False
    if not loopback and not allow_remote:
        raise ValueError("BLENDER_MCP_HOST must be a loopback address unless --allow-remote is set.")
    return host


def blender_execute(code: str, strict_json: bool = False, timeout: float | None = None,
                    *, allow_remote: bool = False) -> dict:
    """Send one NUL-framed request to the add-on and read one NUL-framed reply."""
    host = connection_host(HOST, allow_remote=allow_remote)
    call_timeout = CALL_TIMEOUT if timeout is None else timeout
    try:
        sock = socket.create_connection((host, PORT), timeout=CONNECT_TIMEOUT)
    except OSError as ex:
        raise RuntimeError(
            "Cannot reach Blender's MCP add-on at {}:{} ({}). Is Blender running with the "
            "official MCP extension enabled and its server started (Preferences > Add-ons > MCP: "
            "Auto Start or 'Start MCP Bridge Server'; Preferences > System > Network: Allow Online Access)?"
            .format(HOST, PORT, ex)
        ) from ex
    buf = bytearray()
    try:
        sock.settimeout(call_timeout)
        payload = json.dumps({"type": "execute", "code": code, "strict_json": bool(strict_json)})
        sock.sendall(payload.encode("utf-8") + b"\0")
        while b"\0" not in buf:
            chunk = sock.recv(65536)
            if not chunk:
                raise RuntimeError("Blender closed the connection before completing a response.")
            buf.extend(chunk)
    except socket.timeout as ex:
        got = "{} bytes without the NUL terminator".format(len(buf)) if buf else "no reply"
        raise RuntimeError(
            "Timed out after {:.0f}s waiting for Blender at {}:{} ({}). If the code is simply slow, "
            "raise BLENDER_MCP_TIMEOUT. If even a trivial call times out, something else owns the "
            "port - usually the third-party blender-mcp add-on, which never answers this protocol. "
            "Enable only one of the two add-ons.".format(call_timeout, HOST, PORT, got)
        ) from ex
    finally:
        sock.close()
    raw = bytes(buf[: buf.index(b"\0")]).decode("utf-8", "replace")
    return json.loads(raw)


def render_result(resp: dict) -> tuple[str, bool]:
    """Flatten the add-on's response into MCP text content + an isError flag."""
    parts: list[str] = []
    is_error = resp.get("status") != "ok"
    if resp.get("message"):
        parts.append(str(resp["message"]))
    for key in ("stdout", "stderr"):
        val = resp.get(key)
        if val:
            parts.append("[{}]\n{}".format(key, val).rstrip())
    if "result" in resp and resp["result"] is not None:
        try:
            parts.append("[result]\n" + json.dumps(resp["result"], indent=1, default=repr))
        except (TypeError, ValueError):
            parts.append("[result]\n" + repr(resp["result"]))
    if not parts:
        parts.append("(ok, no output)")
    return "\n".join(parts), is_error


def send(msg: dict) -> None:
    # json.dumps escapes non-ASCII, so stdout stays ASCII whatever the console code page is.
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


def reply(msg_id, result: dict) -> None:
    send({"jsonrpc": "2.0", "id": msg_id, "result": result})


def reply_error(msg_id, code: int, message: str) -> None:
    send({"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}})


def serve(*, allow_remote: bool = False) -> int:
    # MCP messages are UTF-8. On Windows, Python reads a pipe with the ANSI code page unless told
    # otherwise, which garbles every non-ASCII character in submitted code (object names, comments).
    try:
        sys.stdin.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue

        method = msg.get("method")
        msg_id = msg.get("id")

        # Notifications carry no id and must never be answered.
        if msg_id is None:
            continue

        if method == "initialize":
            reply(msg_id, {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
            })
        elif method == "ping":
            reply(msg_id, {})
        elif method == "tools/list":
            reply(msg_id, {"tools": TOOLS})
        elif method == "tools/call":
            params = msg.get("params") or {}
            name = params.get("name")
            args = params.get("arguments") or {}
            if name != "execute_blender_code":
                reply_error(msg_id, -32602, "Unknown tool: {!r}".format(name))
                continue
            code = args.get("code")
            if not isinstance(code, str) or not code:
                reply_error(msg_id, -32602, "'code' must be a non-empty string")
                continue
            try:
                resp = blender_execute(code, bool(args.get("strict_json", False)), allow_remote=allow_remote)
                text, is_error = render_result(resp)
            except Exception as ex:  # surface as a tool error, not a transport error
                text, is_error = "{}: {}".format(type(ex).__name__, ex), True
            reply(msg_id, {"content": [{"type": "text", "text": text}], "isError": is_error})
        else:
            reply_error(msg_id, -32601, "Method not found: {!r}".format(method))
    return 0


def self_check(*, allow_remote: bool = False) -> int:
    """One trivial call with a short timeout, for diagnosing setup problems by hand."""
    print("Calling Blender's MCP add-on at {}:{} ...".format(HOST, PORT))
    code = "import bpy\nresult = {'blender': bpy.app.version_string, 'file': bpy.data.filepath}"
    try:
        resp = blender_execute(code, strict_json=True, timeout=min(CALL_TIMEOUT, 15.0),
                               allow_remote=allow_remote)
    except Exception as ex:
        print("FAILED: {}".format(ex))
        return 1
    text, is_error = render_result(resp)
    print(("FAILED:\n" if is_error else "OK:\n") + text)
    return 1 if is_error else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(add_help=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("-h", "--help", action="store_true")
    mode.add_argument("--version", action="store_true")
    mode.add_argument("--check", action="store_true")
    parser.add_argument("--allow-remote", action="store_true",
                        help="allow plaintext, unauthenticated TCP to a trusted LAN Blender host")
    args = parser.parse_args(argv)
    if args.help:
        print(__doc__.strip())
        return 0
    if args.version:
        print("{} {}".format(SERVER_INFO["name"], SERVER_INFO["version"]))
        return 0
    try:
        connection_host(HOST, allow_remote=args.allow_remote)
    except ValueError as exc:
        parser.error(str(exc))
    if args.check:
        return self_check(allow_remote=args.allow_remote)
    return serve(allow_remote=args.allow_remote)


if __name__ == "__main__":
    sys.exit(main())
