"""The MCP protocol layer on its own: JSON-RPC over two byte streams, with a fake tool set that knows nothing
about memory. Covers framing, both generations of the protocol (chosen per request), every method of the
table in the specification, cancellation, the four-calls limit, the end of input and a broken output."""
import io
import json
import queue
import threading
import time
import unittest

from feiyu_memgate.mcp import protocol
from feiyu_memgate.mcp.protocol import Server

INFO = {"name": "feiyu-memgate", "title": "Feiyu Memgate", "version": "9.9.9"}
VERSION_KEY = "io.modelcontextprotocol/protocolVersion"
CAPS_KEY = "io.modelcontextprotocol/clientCapabilities"
INFO_KEY = "io.modelcontextprotocol/serverInfo"
ALL_VERSIONS = ["2026-07-28", "2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]
TTL = 3600000

DEFINITION = {"name": "echo", "title": "Echo", "description": "d",
              "inputSchema": {"type": "object", "properties": {}},
              "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True,
                              "openWorldHint": False}}


class FakeTools:
    """list() and call(name, arguments) as the server expects them."""

    def __init__(self):
        self.calls = []
        self.handler = lambda name, arguments: ("echo " + json.dumps(arguments, ensure_ascii=False), False)

    def list(self):
        return [dict(DEFINITION)]

    def call(self, name, arguments):
        self.calls.append((name, arguments))
        return self.handler(name, arguments)


def encode(*messages):
    return b"".join(json.dumps(m, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
                    for m in messages)


def modern(params=None, version="2026-07-28", caps=None):
    """params with the two _meta keys of a modern request."""
    params = dict(params or {})
    meta = dict(params.get("_meta") or {})
    meta[VERSION_KEY] = version
    meta[CAPS_KEY] = {} if caps is None else caps
    params["_meta"] = meta
    return params


def request(method, params=None, id=1):
    message = {"jsonrpc": "2.0", "id": id, "method": method}
    if params is not None:
        message["params"] = params
    return message


class Logs:
    def __init__(self):
        self.lines = []

    def __call__(self, line):
        self.lines.append(line)


def make(tools=None, instructions=None, logs=None):
    return Server(tools or FakeTools(), name=INFO["name"], title=INFO["title"], version=INFO["version"],
                  instructions=instructions, log=logs if logs is not None else Logs())


def exchange(server, data):
    """Serve `data` (bytes) to its end; (the parsed output lines, the raw output)."""
    out = io.BytesIO()
    server.serve(io.BytesIO(data), out)
    raw = out.getvalue()
    return [json.loads(line) for line in raw.split(b"\n") if line], raw


def ask(message, server=None):
    """The one answer to one message (a dict or raw bytes)."""
    data = message if isinstance(message, bytes) else encode(message)
    answers, _ = exchange(server or make(), data)
    assert len(answers) == 1, answers
    return answers[0]


def error_of(answer):
    return answer["error"]["code"], answer["error"]["message"]


class Pipe:
    """A reader that blocks like a pipe: feed() lines in, close() ends the input."""

    def __init__(self):
        self.q = queue.Queue()
        self.buf = bytearray()
        self.eof = False

    def feed(self, *messages):
        self.q.put(encode(*messages))

    def close(self):
        self.q.put(None)

    def readline(self, limit=-1):
        while True:
            i = self.buf.find(b"\n")
            if i >= 0 and (limit < 0 or i < limit):
                n = i + 1
                break
            if 0 <= limit <= len(self.buf):
                n = limit
                break
            if self.eof:
                n = len(self.buf)
                break
            item = self.q.get()
            if item is None:
                self.eof = True
            else:
                self.buf += item
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out


class Sink:
    """A writer that keeps the lines and lets a test wait for them."""

    def __init__(self):
        self.lock = threading.Lock()
        self.data = b""
        self.flushes = 0

    def write(self, data):
        with self.lock:
            self.data += data
        return len(data)

    def flush(self):
        self.flushes += 1

    def answers(self):
        with self.lock:
            return [json.loads(line) for line in self.data.split(b"\n") if line]

    def wait_for(self, count, seconds=5.0):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if len(self.answers()) >= count:
                return self.answers()
            time.sleep(0.01)
        raise AssertionError("waited for %d answers, got %r" % (count, self.answers()))


class Running:
    """A server running in a thread over a Pipe and a Sink."""

    def __init__(self, server):
        self.pipe, self.sink = Pipe(), Sink()
        self.server = server
        self.error = None
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        try:
            self.server.serve(self.pipe, self.sink)
        except BaseException as error:  # noqa: BLE001
            self.error = error

    def finish(self, seconds=5.0):
        self.pipe.close()
        self.thread.join(seconds)
        assert not self.thread.is_alive(), "serve() did not return"
        assert self.error is None, self.error


class FramingTests(unittest.TestCase):
    def test_each_message_is_one_utf_8_line_ending_in_a_newline(self):
        tools = FakeTools()
        tools.handler = lambda name, arguments: ("记住了\u2028好", False)
        answers, raw = exchange(make(tools), encode(request("tools/call", {"name": "echo"}), request("ping", id=2)))
        self.assertEqual(len(answers), 2)
        self.assertTrue(raw.endswith(b"\n"))
        self.assertEqual(raw.count(b"\n"), 2)
        self.assertIn("记住了".encode("utf-8"), raw)  # not escaped as \uXXXX
        self.assertNotIn(b"\\u8bb0", raw)
        self.assertTrue(all(a["jsonrpc"] == "2.0" for a in answers))

    def test_the_output_is_flushed_after_every_message(self):
        running = Running(make())
        running.pipe.feed(request("ping"), request("ping", id=2))
        running.sink.wait_for(2)
        self.assertGreaterEqual(running.sink.flushes, 2)
        running.finish()

    def test_crlf_empty_lines_and_a_last_line_without_a_newline(self):
        data = (b'{"jsonrpc":"2.0","id":1,"method":"ping"}\r\n\r\n\n   \n'
                b'{"jsonrpc":"2.0","id":2,"method":"ping"}')
        answers, _ = exchange(make(), data)
        self.assertEqual([a["id"] for a in answers], [1, 2])

    def test_a_line_that_is_not_json_is_a_parse_error_with_a_null_id(self):
        answer = ask(b"this is not json\n")
        self.assertEqual((error_of(answer)[0], answer["id"]), (-32700, None))

    def test_bytes_that_are_not_utf_8_are_a_parse_error(self):
        answer = ask(b'{"jsonrpc":"2.0","id":1,"method":"\xff"}\n')
        self.assertEqual((error_of(answer)[0], answer["id"]), (-32700, None))

    def test_json_that_is_not_an_object_is_an_invalid_request(self):
        for raw in (b"[]\n", b'[{"jsonrpc":"2.0","id":1,"method":"ping"}]\n', b"5\n", b'"x"\n', b"null\n", b"true\n"):
            answer = ask(raw)
            self.assertEqual((error_of(answer)[0], answer["id"]), (-32600, None), raw)

    def test_an_object_without_a_method_is_invalid_unless_it_is_a_response(self):
        answer = ask({"jsonrpc": "2.0", "id": 7})
        self.assertEqual((error_of(answer)[0], answer["id"]), (-32600, 7))
        answer = ask({"jsonrpc": "2.0", "id": 7, "method": 5})
        self.assertEqual((error_of(answer)[0], answer["id"]), (-32600, 7))
        answer = ask({"jsonrpc": "2.0", "id": [7]})
        self.assertEqual((error_of(answer)[0], answer["id"]), (-32600, None))
        answer = ask({"jsonrpc": "2.0"})
        self.assertEqual((error_of(answer)[0], answer["id"]), (-32600, None))
        for response in ({"jsonrpc": "2.0", "id": 1, "result": {}},
                         {"jsonrpc": "2.0", "id": 1, "error": {"code": -1, "message": "x"}}):
            self.assertEqual(exchange(make(), encode(response))[0], [])

    def test_an_id_is_echoed_exactly(self):
        for id_ in (1, 0, -3, "abc", "", "7", 1.5, "记忆"):
            self.assertEqual(ask(request("ping", id=id_))["id"], id_)
        self.assertIsInstance(ask(request("ping", id=1))["id"], int)
        self.assertIsInstance(ask(request("ping", id="1"))["id"], str)

    def test_an_id_that_is_null_a_boolean_or_another_type_is_an_invalid_request(self):
        for id_ in (None, True, False, [1], {"a": 1}):
            answer = ask(request("ping", id=id_))
            self.assertEqual((error_of(answer)[0], answer["id"]), (-32600, None), id_)

    def test_a_lone_surrogate_in_an_id_does_not_break_the_output(self):
        answers, raw = exchange(make(), b'{"jsonrpc":"2.0","id":"\\ud800","method":"ping"}\n')
        self.assertEqual(answers[0]["id"], "\ud800")
        self.assertEqual(raw.count(b"\n"), 1)

    def test_params_absent_is_the_same_as_empty_and_params_that_are_not_an_object_are_refused(self):
        self.assertEqual(ask({"jsonrpc": "2.0", "id": 1, "method": "ping"})["result"], {})
        self.assertEqual(ask(request("ping", {}))["result"], {})
        for params in ([], "x", 5, None, True):
            answer = ask({"jsonrpc": "2.0", "id": 1, "method": "ping", "params": params})
            self.assertEqual(error_of(answer)[0], -32602, params)

    def test_a_line_over_one_mebibyte_is_refused_and_the_next_line_is_served(self):
        big = b'{"jsonrpc":"2.0","id":1,"method":"ping","params":{"pad":"' + b"x" * protocol.MAX_LINE + b'"}}\n'
        answers, _ = exchange(make(), big + encode(request("ping", id=2)))
        self.assertEqual([(a["id"], a.get("error", {}).get("code")) for a in answers], [(None, -32600), (2, None)])

    def test_a_line_just_within_the_limit_is_parsed(self):
        pad = protocol.MAX_LINE - len(b'{"jsonrpc":"2.0","id":1,"method":"ping","params":{"p":""}}')
        line = b'{"jsonrpc":"2.0","id":1,"method":"ping","params":{"p":"' + b"x" * pad + b'"}}'
        self.assertEqual(len(line), protocol.MAX_LINE)
        answers, _ = exchange(make(), line + b"\n")
        self.assertEqual(answers[0]["result"], {})

    def test_an_oversize_last_line_without_a_newline_is_refused_once(self):
        big = b"x" * (protocol.MAX_LINE + 10)
        answers, _ = exchange(make(), big)
        self.assertEqual([error_of(a)[0] for a in answers], [-32600])


class InitializeTests(unittest.TestCase):
    def test_every_legacy_version_is_echoed(self):
        for version in ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"):
            result = ask(request("initialize", {"protocolVersion": version, "capabilities": {},
                                                "clientInfo": {"name": "t", "version": "1"}}))["result"]
            self.assertEqual(result["protocolVersion"], version)

    def test_another_version_gets_the_newest_legacy_one(self):
        for value in ("2026-07-28", "1999-01-01", 5, None, ["2025-06-18"], {}):
            result = ask(request("initialize", {"protocolVersion": value}))["result"]
            self.assertEqual(result["protocolVersion"], "2025-11-25", value)
        self.assertEqual(ask(request("initialize"))["result"]["protocolVersion"], "2025-11-25")

    def test_the_result_has_capabilities_server_info_and_no_instructions_by_default(self):
        result = ask(request("initialize", {"protocolVersion": "2025-06-18"}))["result"]
        self.assertEqual(result, {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": INFO})

    def test_instructions_are_given_only_when_configured(self):
        result = ask(request("initialize", {"protocolVersion": "2025-06-18"}),
                     make(instructions="Use the tools."))["result"]
        self.assertEqual(result["instructions"], "Use the tools.")
        self.assertNotIn("instructions", ask(request("initialize", {}), make())["result"])

    def test_requests_are_served_without_a_handshake(self):
        answers, _ = exchange(make(), encode(request("tools/list"), request("ping", id=2)))
        self.assertEqual(answers[0]["result"], {"tools": [DEFINITION]})
        self.assertEqual(answers[1]["result"], {})


class NotificationTests(unittest.TestCase):
    def test_notifications_are_never_answered(self):
        messages = [{"jsonrpc": "2.0", "method": "notifications/initialized"},
                    {"jsonrpc": "2.0", "method": "notifications/progress", "params": {"x": 1}},
                    {"jsonrpc": "2.0", "method": "no/such/thing"},
                    {"jsonrpc": "2.0", "method": "ping"},
                    {"jsonrpc": "2.0", "method": "tools/call", "params": 5},
                    {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": "bad"},
                    {"jsonrpc": "2.0", "method": "tools/list", "params": modern()}]
        answers, raw = exchange(make(), encode(*messages))
        self.assertEqual((answers, raw), ([], b""))

    def test_a_notification_does_not_run_a_tool(self):
        tools = FakeTools()
        exchange(make(tools), encode({"jsonrpc": "2.0", "method": "tools/call", "params": {"name": "echo"}}))
        self.assertEqual(tools.calls, [])

    def test_ping_answers_an_empty_object(self):
        self.assertEqual(ask(request("ping"))["result"], {})

    def test_an_unknown_method_with_an_id_is_method_not_found(self):
        answer = ask(request("resources/list", id="r"))
        self.assertEqual((error_of(answer), answer["id"]), ((-32601, "Method not found"), "r"))


class VersionTests(unittest.TestCase):
    def test_a_request_without_the_meta_key_is_legacy(self):
        for params in (None, {}, {"_meta": {}}, {"_meta": {"progressToken": 1}}, {"_meta": "x"}, {"_meta": [1]}):
            result = ask(request("tools/list", params))["result"]
            self.assertEqual(result, {"tools": [DEFINITION]}, params)

    def test_a_modern_request_is_served_in_the_modern_shape(self):
        result = ask(request("tools/list", modern()))["result"]
        self.assertEqual(result, {"tools": [DEFINITION], "resultType": "complete", "ttlMs": TTL,
                                  "cacheScope": "public", "_meta": {INFO_KEY: INFO}})

    def test_a_legacy_version_in_the_meta_key_is_served_in_the_legacy_shape(self):
        for version in ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"):
            result = ask(request("tools/list", {"_meta": {VERSION_KEY: version}}))["result"]
            self.assertEqual(result, {"tools": [DEFINITION]}, version)

    def test_any_other_version_is_error_32022_with_the_list_and_what_was_asked(self):
        for value in ("1999-01-01", "", 5, None, True, ["2026-07-28"], {"a": 1}):
            answer = ask(request("tools/list", {"_meta": {VERSION_KEY: value, CAPS_KEY: {}}}))
            self.assertEqual(error_of(answer), (-32022, "Unsupported protocol version"), value)
            self.assertEqual(answer["error"]["data"], {"supported": ALL_VERSIONS, "requested": value})

    def test_the_modern_shape_needs_the_capabilities_object(self):
        for caps in (None, "x", [], 5):
            meta = {VERSION_KEY: "2026-07-28"}
            if caps is not None:
                meta[CAPS_KEY] = caps
            answer = ask(request("tools/list", {"_meta": meta}))
            self.assertEqual(error_of(answer)[0], -32602, caps)

    def test_the_legacy_shape_needs_no_capabilities(self):
        result = ask(request("ping", {"_meta": {VERSION_KEY: "2025-06-18"}}))["result"]
        self.assertEqual(result, {})

    def test_every_modern_result_carries_the_server_info(self):
        result = ask(request("ping", modern()))["result"]
        self.assertEqual(result, {"_meta": {INFO_KEY: INFO}})
        result = ask(request("tools/call", modern({"name": "echo"})))["result"]
        self.assertEqual(result["_meta"], {INFO_KEY: INFO})

    def test_each_request_picks_its_own_shape_on_the_same_connection(self):
        answers, _ = exchange(make(), encode(request("tools/list", modern(), id=1), request("tools/list", id=2),
                                             request("tools/list", modern(), id=3)))
        self.assertEqual(["resultType" in a["result"] for a in answers], [True, False, True])

    def test_an_error_has_no_result_type_or_meta(self):
        answer = ask(request("no/such", modern()))
        self.assertEqual(set(answer), {"jsonrpc", "id", "error"})
        self.assertNotIn("_meta", answer["error"])


class DiscoverTests(unittest.TestCase):
    def test_discover_in_the_modern_shape(self):
        result = ask(request("server/discover", modern()))["result"]
        self.assertEqual(result, {"resultType": "complete", "supportedVersions": ALL_VERSIONS,
                                  "capabilities": {"tools": {}}, "ttlMs": TTL, "cacheScope": "public",
                                  "_meta": {INFO_KEY: INFO}})

    def test_discover_gives_instructions_only_when_configured(self):
        result = ask(request("server/discover", modern()), make(instructions="Use the tools."))["result"]
        self.assertEqual(result["instructions"], "Use the tools.")

    def test_discover_needs_the_modern_shape(self):
        for params in (None, {}, {"_meta": {}}, {"_meta": {VERSION_KEY: "2025-06-18"}}, modern(caps="x")):
            self.assertEqual(error_of(ask(request("server/discover", params)))[0], -32602, params)

    def test_discover_with_an_unknown_version_is_error_32022(self):
        answer = ask(request("server/discover", modern(version="2030-01-01")))
        self.assertEqual(error_of(answer)[0], -32022)


class ToolsListTests(unittest.TestCase):
    def test_a_cursor_is_an_invalid_cursor_because_there_is_one_page(self):
        for cursor in ("abc", "", 5):
            answer = ask(request("tools/list", {"cursor": cursor}))
            self.assertEqual(error_of(answer), (-32602, "Invalid cursor"), cursor)
        answer = ask(request("tools/list", modern({"cursor": "x"})))
        self.assertEqual(error_of(answer), (-32602, "Invalid cursor"))

    def test_a_null_cursor_is_no_cursor(self):
        self.assertEqual(ask(request("tools/list", {"cursor": None}))["result"], {"tools": [DEFINITION]})


class ToolsCallTests(unittest.TestCase):
    def test_a_call_in_the_legacy_shape(self):
        tools = FakeTools()
        result = ask(request("tools/call", {"name": "echo", "arguments": {"q": "茶"}}), make(tools))["result"]
        self.assertEqual(result, {"content": [{"type": "text", "text": 'echo {"q": "茶"}'}], "isError": False})
        self.assertEqual(tools.calls, [("echo", {"q": "茶"})])

    def test_a_call_in_the_modern_shape(self):
        result = ask(request("tools/call", modern({"name": "echo", "arguments": {}})))["result"]
        self.assertEqual(result, {"content": [{"type": "text", "text": "echo {}"}], "isError": False,
                                  "resultType": "complete", "_meta": {INFO_KEY: INFO}})

    def test_is_error_is_passed_on_as_a_result_not_an_error(self):
        tools = FakeTools()
        tools.handler = lambda name, arguments: ("no", True)
        answer = ask(request("tools/call", {"name": "echo"}), make(tools))
        self.assertEqual(answer["result"], {"content": [{"type": "text", "text": "no"}], "isError": True})

    def test_arguments_absent_are_an_empty_object(self):
        tools = FakeTools()
        ask(request("tools/call", {"name": "echo"}), make(tools))
        self.assertEqual(tools.calls, [("echo", {})])

    def test_a_name_that_is_not_a_string_is_invalid_params(self):
        for params in ({}, {"name": 5}, {"name": None}, {"name": ["echo"]}, {"arguments": {}}):
            self.assertEqual(error_of(ask(request("tools/call", params)))[0], -32602, params)

    def test_arguments_that_are_not_an_object_are_invalid_params(self):
        tools = FakeTools()
        for arguments in ([], "x", 5, None, True):
            answer = ask(request("tools/call", {"name": "echo", "arguments": arguments}), make(tools))
            self.assertEqual(error_of(answer)[0], -32602, arguments)
        self.assertEqual(tools.calls, [])

    def test_an_unknown_tool_is_invalid_params_naming_it(self):
        tools = FakeTools()

        def unknown(name, arguments):
            raise KeyError(name)

        tools.handler = unknown
        answer = ask(request("tools/call", {"name": "nope"}), make(tools))
        self.assertEqual(error_of(answer), (-32602, "Unknown tool: nope"))

    def test_a_value_error_from_the_tools_is_invalid_params(self):
        tools = FakeTools()

        def wrong(name, arguments):
            raise ValueError("arguments must be an object")

        tools.handler = wrong
        answer = ask(request("tools/call", {"name": "echo"}), make(tools))
        self.assertEqual(error_of(answer)[0], -32602)

    def test_an_exception_is_an_internal_error_and_only_its_type_is_logged(self):
        tools = FakeTools()
        logs = Logs()

        def boom(name, arguments):
            raise RuntimeError("secret memory text")

        tools.handler = boom
        answer = ask(request("tools/call", {"name": "echo"}), make(tools, logs=logs))
        self.assertEqual(error_of(answer), (-32603, "Internal error"))
        self.assertNotIn("secret", json.dumps(answer))
        self.assertTrue(any("RuntimeError" in line for line in logs.lines))
        self.assertFalse(any("secret" in line for line in logs.lines))

    def test_the_call_does_not_run_on_the_reading_thread(self):
        tools = FakeTools()
        seen = []
        tools.handler = lambda name, arguments: (seen.append(threading.current_thread()) or "x", False)
        ask(request("tools/call", {"name": "echo"}), make(tools))
        self.assertNotEqual(seen[0], threading.current_thread())


class ConcurrencyTests(unittest.TestCase):
    def test_ping_and_tools_list_are_answered_while_a_call_waits(self):
        gate = threading.Event()
        tools = FakeTools()
        tools.handler = lambda name, arguments: (gate.wait(5) and "late", False)
        running = Running(make(tools))
        running.pipe.feed(request("tools/call", {"name": "echo"}, id="slow"), request("ping", id="p"),
                          request("tools/list", id="l"))
        answers = running.sink.wait_for(2)
        self.assertEqual(sorted(a["id"] for a in answers), ["l", "p"])
        gate.set()
        self.assertEqual(sorted(a["id"] for a in running.sink.wait_for(3)), ["l", "p", "slow"])
        running.finish()

    def test_a_cancelled_call_is_never_answered(self):
        gate = threading.Event()
        started = threading.Event()
        tools = FakeTools()

        def handler(name, arguments):
            started.set()
            gate.wait(5)
            return "late", False

        tools.handler = handler
        running = Running(make(tools))
        running.pipe.feed(request("tools/call", {"name": "echo"}, id=7))
        self.assertTrue(started.wait(5))
        running.pipe.feed({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 7}},
                          request("ping", id="after"))
        running.sink.wait_for(1)
        gate.set()
        running.finish()
        self.assertEqual([a["id"] for a in running.sink.answers()], ["after"])

    def test_a_cancel_for_an_unknown_id_is_ignored_and_later_calls_still_answer(self):
        running = Running(make())
        running.pipe.feed({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 99}},
                          {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {}},
                          request("tools/call", {"name": "echo"}, id=99))
        self.assertEqual(running.sink.wait_for(1)[0]["id"], 99)
        running.finish()

    def test_a_string_id_and_a_number_id_are_different_calls(self):
        gate = threading.Event()
        tools = FakeTools()
        tools.handler = lambda name, arguments: (gate.wait(5) and "ok", False)
        running = Running(make(tools))
        running.pipe.feed(request("tools/call", {"name": "echo"}, id=1))
        time.sleep(0.1)
        running.pipe.feed({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": "1"}})
        time.sleep(0.1)
        gate.set()
        self.assertEqual(running.sink.wait_for(1)[0]["id"], 1)
        running.finish()

    def test_at_most_four_calls_run_at_once_and_reading_goes_on(self):
        lock = threading.Lock()
        state = {"now": 0, "peak": 0}
        gate = threading.Event()
        tools = FakeTools()

        def handler(name, arguments):
            with lock:
                state["now"] += 1
                state["peak"] = max(state["peak"], state["now"])
            gate.wait(5)
            with lock:
                state["now"] -= 1
            return "ok", False

        tools.handler = handler
        running = Running(make(tools))
        for i in range(7):
            running.pipe.feed(request("tools/call", {"name": "echo"}, id=i))
        running.pipe.feed(request("ping", id="p"))
        self.assertEqual(running.sink.wait_for(1)[0]["id"], "p")  # not blocked behind the waiting calls
        time.sleep(0.2)
        with lock:
            self.assertEqual(state["now"], 4)
        gate.set()
        self.assertEqual(len(running.sink.wait_for(8)), 8)
        running.finish()
        self.assertEqual(state["peak"], 4)

    def test_at_the_end_of_input_calls_in_flight_finish_and_are_answered(self):
        tools = FakeTools()
        tools.handler = lambda name, arguments: (time.sleep(0.3) or "done", False)
        running = Running(make(tools))
        running.pipe.feed(request("tools/call", {"name": "echo"}, id=1))
        running.finish()
        self.assertEqual([a["id"] for a in running.sink.answers()], [1])

    def test_the_wait_at_the_end_of_input_is_bounded(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        tools = FakeTools()
        tools.handler = lambda name, arguments: (gate.wait(10) and "late", False)
        old = protocol.DRAIN_SECONDS
        protocol.DRAIN_SECONDS = 0.3
        self.addCleanup(setattr, protocol, "DRAIN_SECONDS", old)
        running = Running(make(tools))
        running.pipe.feed(request("tools/call", {"name": "echo"}, id=1))
        time.sleep(0.1)
        started = time.monotonic()
        running.finish(3.0)
        self.assertLess(time.monotonic() - started, 2.0)
        self.assertEqual(running.sink.answers(), [])

    def test_the_drain_bound_is_five_seconds(self):
        self.assertEqual(protocol.DRAIN_SECONDS, 5.0)
        self.assertEqual(protocol.MAX_LINE, 1024 * 1024)
        self.assertEqual(protocol.MAX_CALLS, 4)


class BrokenOutputTests(unittest.TestCase):
    def test_a_broken_output_ends_serving_quietly(self):
        class Broken:
            def write(self, data):
                raise BrokenPipeError()

            def flush(self):
                raise BrokenPipeError()

        logs = Logs()
        server = make(logs=logs)
        self.assertFalse(server.broken)
        server.serve(io.BytesIO(encode(request("ping"), request("ping", id=2))), Broken())
        self.assertEqual(logs.lines, [])
        self.assertTrue(server.broken)

    def test_a_broken_output_found_by_a_worker_ends_serving_too(self):
        class Broken:
            def write(self, data):
                raise OSError("closed")

            def flush(self):
                pass

        pipe = Pipe()
        result = {}
        done = threading.Event()

        def run():
            try:
                make().serve(pipe, Broken())
            except BaseException as error:  # noqa: BLE001
                result["error"] = error
            done.set()

        threading.Thread(target=run, daemon=True).start()
        pipe.feed(request("tools/call", {"name": "echo"}, id=1))
        pipe.feed(request("ping", id=2))
        pipe.close()
        self.assertTrue(done.wait(5))
        self.assertNotIn("error", result)


if __name__ == "__main__":
    unittest.main()
