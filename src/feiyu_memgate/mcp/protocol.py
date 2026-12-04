"""JSON-RPC 2.0 and the Model Context Protocol over two byte streams. Standard library only.

This module knows nothing about memory: it is given a tool set (an object with `list()` and `call(name,
arguments)`) and serves it. One message per line, UTF-8, `\\n` terminated. Two generations of the protocol are
spoken by the same process, chosen per request: the older revisions with an `initialize` handshake, and the
stateless 2026-07-28 revision whose requests carry the protocol version in `params._meta`.

Nothing but protocol messages is written to the output stream. What the server has to say for itself goes to the
`log` function (default: standard error) and never holds a tool's arguments or results.
"""
import json
import queue
import sys
import threading
import time
from typing import Any

LEGACY_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
MODERN_VERSIONS = ("2026-07-28",)
SUPPORTED_VERSIONS = list(MODERN_VERSIONS + LEGACY_VERSIONS)  # newest first
DEFAULT_LEGACY_VERSION = "2025-11-25"

META_VERSION = "io.modelcontextprotocol/protocolVersion"
META_CAPABILITIES = "io.modelcontextprotocol/clientCapabilities"
META_SERVER_INFO = "io.modelcontextprotocol/serverInfo"

MAX_LINE = 1024 * 1024  # bytes of one input line
MAX_CALLS = 4           # tool calls that run at once
DRAIN_SECONDS = 5.0     # how long calls in flight may take once the input has ended
TTL_MS = 3600000

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
UNSUPPORTED_VERSION = -32022


def _stderr(line):
    try:
        sys.stderr.write(line + "\n")
        sys.stderr.flush()
    except (OSError, ValueError):
        pass


def _is_id(value):
    return isinstance(value, (str, int, float)) and not isinstance(value, bool)


def _key(request_id):
    """A request id as a dictionary key: 1, 1.0 and "1" are three different ids."""
    return type(request_id).__name__, request_id


class _Error(Exception):
    """An answer that is a JSON-RPC error."""

    def __init__(self, code, message, data=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


class Server:
    """Serve `tools` over a reader and a writer.

    tools          an object with list() -> list of tool definitions and call(name, arguments) -> (text, is_error);
                   call() raises KeyError for an unknown tool and ValueError for arguments of the wrong shape
    name, title, version   what serverInfo says
    instructions   a text for the host, or None: then no `instructions` key is sent at all
    log            a function taking one line, for the server's own notes (default: standard error)
    """

    def __init__(self, tools, *, name, title, version, instructions=None, log=None):
        self.tools = tools
        self.info = {"name": name, "title": title, "version": version}
        self.instructions = instructions
        self.log = log if log is not None else _stderr
        self._write_lock = threading.Lock()
        self._state = threading.Condition()
        self._broken = False
        self._pending = 0               # calls queued or running
        self._inflight = {}             # id key -> {"cancelled": bool}
        self._jobs: queue.Queue[tuple[Any, ...]] = queue.Queue()
        self._workers = 0
        self._writer: Any = None

    @property
    def broken(self):
        """True once a write to the output failed: nobody is reading it any more."""
        return self._broken

    # ------------------------------------------------------------------ output

    def _send(self, message):
        try:
            try:
                data = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            except UnicodeEncodeError:  # a lone surrogate that came in as an escape: send it as an escape
                data = json.dumps(message, ensure_ascii=True, separators=(",", ":")).encode("ascii")
            with self._write_lock:
                self._writer.write(data + b"\n")
                self._writer.flush()
        except (OSError, ValueError):
            self._broken = True

    def _answer(self, request_id, result):
        self._send({"jsonrpc": "2.0", "id": request_id, "result": result})

    def _fail(self, request_id, code, message, data=None):
        error = {"code": code, "message": message}
        if data is not None:
            error["data"] = data
        self._send({"jsonrpc": "2.0", "id": request_id, "error": error})

    # ------------------------------------------------------------------ input

    def serve(self, reader, writer):
        """Read lines from `reader` until it ends, answer them on `writer`, let calls in flight finish (at most
        DRAIN_SECONDS), then return. A broken `writer` ends it quietly."""
        self._writer = writer
        try:
            while not self._broken:
                line, oversize = self._read_line(reader)
                if line is None:
                    break
                if oversize:
                    self._fail(None, INVALID_REQUEST, "Request too large")
                    continue
                self._handle_line(line)
        finally:
            self._drain()

    @staticmethod
    def _read_line(reader):
        """(the next line without its terminator, whether it was over MAX_LINE bytes); (None, False) at the end.
        An oversize line is read to its end and thrown away, so that the next line starts clean. Empty lines are
        skipped."""
        while True:
            chunk = reader.readline(MAX_LINE + 1)
            if not chunk:
                return None, False
            if chunk.endswith(b"\n"):
                chunk = chunk[:-1]
                if chunk.endswith(b"\r"):
                    chunk = chunk[:-1]
                if not chunk.strip():
                    continue
                return chunk, False
            if len(chunk) <= MAX_LINE:  # the last line, without a terminator
                return (chunk, False) if chunk.strip() else (None, False)
            while True:  # the line is too long: skip the rest of it
                rest = reader.readline(MAX_LINE + 1)
                if not rest or rest.endswith(b"\n"):
                    return b"", True

    def _handle_line(self, line):
        try:
            message = json.loads(line.decode("utf-8"))
        except (ValueError, RecursionError):  # UnicodeDecodeError and JSONDecodeError are ValueErrors
            self._fail(None, PARSE_ERROR, "Parse error")
            return
        if not isinstance(message, dict):
            self._fail(None, INVALID_REQUEST, "Invalid Request")
            return
        method = message.get("method")
        request_id = message.get("id")
        if not isinstance(method, str):
            if "result" in message or "error" in message:
                return  # an answer from the host: this server never asks anything
            self._fail(request_id if _is_id(request_id) else None, INVALID_REQUEST, "Invalid Request")
            return
        if "id" not in message:
            if method == "notifications/cancelled":
                self._cancel(message.get("params"))
            return  # a notification is never answered
        if not _is_id(request_id):
            self._fail(None, INVALID_REQUEST, "Invalid Request")
            return
        try:
            self._dispatch(request_id, method, message["params"] if "params" in message else {})
        except _Error as error:
            self._fail(request_id, error.code, error.message, error.data)

    # ------------------------------------------------------------------ methods

    def _dispatch(self, request_id, method, params):
        if not isinstance(params, dict):
            raise _Error(INVALID_PARAMS, "Invalid params")
        modern = self._shape(params)
        if method == "initialize":
            self._answer(request_id, self._with_meta(self._initialize(params), modern))
        elif method == "ping":
            self._answer(request_id, self._with_meta({}, modern))
        elif method == "server/discover":
            if not modern:
                raise _Error(INVALID_PARAMS, "server/discover needs the protocol version and the client capabilities")
            self._answer(request_id, self._with_meta(self._discover(), True))
        elif method == "tools/list":
            if params.get("cursor") is not None:
                raise _Error(INVALID_PARAMS, "Invalid cursor")
            result = {"tools": self.tools.list()}
            if modern:
                result.update({"resultType": "complete", "ttlMs": TTL_MS, "cacheScope": "public"})
            self._answer(request_id, self._with_meta(result, modern))
        elif method == "tools/call":
            self._start_call(request_id, params, modern)
        else:
            raise _Error(METHOD_NOT_FOUND, "Method not found")

    @staticmethod
    def _shape(params):
        """True for the modern shape, False for the legacy one; raises the error of a request that asks for
        something this server does not speak or leaves out what the modern shape needs."""
        meta = params.get("_meta")
        if not isinstance(meta, dict) or META_VERSION not in meta:
            return False
        version = meta[META_VERSION]
        if isinstance(version, str) and version in LEGACY_VERSIONS:
            return False
        if not isinstance(version, str) or version not in MODERN_VERSIONS:
            raise _Error(UNSUPPORTED_VERSION, "Unsupported protocol version",
                         {"supported": list(SUPPORTED_VERSIONS), "requested": version})
        if not isinstance(meta.get(META_CAPABILITIES), dict):
            raise _Error(INVALID_PARAMS, "Missing client capabilities")
        return True

    def _with_meta(self, result, modern):
        if modern:
            result["_meta"] = {META_SERVER_INFO: dict(self.info)}
        return result

    def _initialize(self, params):
        version = params.get("protocolVersion")
        result = {"protocolVersion": version if isinstance(version, str) and version in LEGACY_VERSIONS
                  else DEFAULT_LEGACY_VERSION,
                  "capabilities": {"tools": {}}, "serverInfo": dict(self.info)}
        if self.instructions is not None:
            result["instructions"] = self.instructions
        return result

    def _discover(self):
        result = {"resultType": "complete", "supportedVersions": list(SUPPORTED_VERSIONS),
                  "capabilities": {"tools": {}}, "ttlMs": TTL_MS, "cacheScope": "public"}
        if self.instructions is not None:
            result["instructions"] = self.instructions
        return result

    # ------------------------------------------------------------------ tool calls

    def _start_call(self, request_id, params, modern):
        name = params.get("name")
        if not isinstance(name, str):
            raise _Error(INVALID_PARAMS, "Invalid params: name must be a string")
        arguments = params["arguments"] if "arguments" in params else {}
        if not isinstance(arguments, dict):
            raise _Error(INVALID_PARAMS, "Invalid params: arguments must be an object")
        flag = {"cancelled": False}
        with self._state:
            self._inflight[_key(request_id)] = flag
            self._pending += 1
            start = self._workers < MAX_CALLS
            if start:
                self._workers += 1
        if start:
            threading.Thread(target=self._work, name="mcp-call", daemon=True).start()
        self._jobs.put((request_id, name, arguments, modern, flag))

    def _work(self):
        while True:
            job = self._jobs.get()
            try:
                self._run_call(*job)
            finally:
                with self._state:
                    self._pending -= 1
                    self._state.notify_all()

    def _run_call(self, request_id, name, arguments, modern, flag):
        try:
            if flag["cancelled"]:
                return
            try:
                text, is_error = self.tools.call(name, arguments)
                result = {"content": [{"type": "text", "text": text}], "isError": bool(is_error)}
                if modern:
                    result["resultType"] = "complete"
                outcome = (True, self._with_meta(result, modern))
            except KeyError:
                outcome = (False, (INVALID_PARAMS, "Unknown tool: " + name))
            except ValueError:
                outcome = (False, (INVALID_PARAMS, "Invalid params: bad arguments"))
            except Exception as error:  # noqa: BLE001 - only the type is logged, never the message
                self.log("mcp: tool call failed: %s" % type(error).__name__)
                outcome = (False, (INTERNAL_ERROR, "Internal error"))
            with self._state:
                cancelled = flag["cancelled"]
            if cancelled or self._broken:
                return
            if outcome[0]:
                self._answer(request_id, outcome[1])
            else:
                self._fail(request_id, *outcome[1])
        finally:
            with self._state:
                if self._inflight.get(_key(request_id)) is flag:
                    del self._inflight[_key(request_id)]

    def _cancel(self, params):
        request_id = params.get("requestId") if isinstance(params, dict) else None
        if not _is_id(request_id):
            return
        with self._state:
            flag = self._inflight.get(_key(request_id))
            if flag is not None:
                flag["cancelled"] = True

    def _drain(self):
        """Wait for calls in flight, at most DRAIN_SECONDS. The worker threads are daemons, so one that is still
        stuck afterwards does not hold the process."""
        end = time.monotonic() + DRAIN_SECONDS
        with self._state:
            while self._pending > 0:
                left = end - time.monotonic()
                if left <= 0:
                    break
                self._state.wait(left)
