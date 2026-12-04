"""The three management calls on the clients (MemoryClient over HTTP, LocalClient in process): they never raise,
send nothing the gateway would refuse, and give the answer back as plain data or an empty value."""
import threading
import unittest
from unittest import mock

from feiyu_memgate.backends.inmemory import InMemoryBackend
from feiyu_memgate.client import MemoryClient
from feiyu_memgate.client.local import LocalClient
from feiyu_memgate.gateway import server as gateway_server
from feiyu_memgate.gateway.app import Gateway
from feiyu_memgate.identity import TableIdentity
from feiyu_memgate.model import ClientPolicy

KEY = "identity-key-for-tests-".ljust(40, "k")
OWNER, BOB = "qq:10001", "qq:10002"
PEOPLE = {"amy": {"owner": True, "accounts": [OWNER]}, "bob": {"accounts": [BOB]}}
TOKEN = "tok-manage-client-owner-".ljust(40, "0")
READER = "tok-manage-client-reader-".ljust(40, "0")


class ClientCase(unittest.TestCase):
    def setUp(self):
        self.warnings = []
        store = InMemoryBackend()
        store.put("first memory about tea", ref="m1", date="2026-01-02", fields={"kind": "event"}, cues=["tea time"])
        store.put("second memory about coffee", ref="m2", date="2026-01-01")
        clients = {"owner": ClientPolicy("owner", recall=("main",), platforms=("qq",), manage=True),
                   "reader": ClientPolicy("reader", recall=("main",), platforms=("qq",))}
        self.gw = Gateway({"main": store}, clients, {"owner": TOKEN, "reader": READER}, log=lambda line: None,
                          identity=TableIdentity(people=PEOPLE, hash_key=KEY))
        server = gateway_server.make_server(self.gw, "127.0.0.1", 0)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()

        def stop():
            server.shutdown()
            server.server_close()
            thread.join(5)

        self.addCleanup(stop)
        url = "http://127.0.0.1:%d" % server.server_address[1]

        class Log:
            def warning(inner, fmt, *args):
                self.warnings.append(fmt % args)

        self.url = url
        self.http = MemoryClient(url, TOKEN, logger=Log())
        self.local = LocalClient(self.gw, "owner", logger=Log(), start=False)
        self.clients = {"http": self.http, "local": self.local}

    def each(self):
        for name, client in self.clients.items():
            with self.subTest(client=name):
                yield client


class ListTests(ClientCase):
    def test_the_answer_comes_back_as_a_dict(self):
        for client in self.each():
            answer = client.list_memories(OWNER)
            self.assertEqual([m["id"] for m in answer["memories"]], ["m1", "m2"])
            self.assertEqual((answer["total"], answer["offset"]), (2, 0))
            self.assertEqual(answer["stores"], [{"source": "main", "count": 2, "listable": True, "cues": True}])
            self.assertEqual(answer["memories"][0]["cues"], ["tea time"])

    def test_the_arguments_are_sent(self):
        for client in self.each():
            answer = client.list_memories(OWNER, source="main", query="  COFFEE ", offset=0, limit=5,
                                          context={"chat": "c1"})
            self.assertEqual([m["id"] for m in answer["memories"]], ["m2"])
            self.assertEqual(client.list_memories(OWNER, offset=1, limit=1)["memories"][0]["id"], "m2")

    def test_what_is_sent_is_the_cleaned_form(self):
        with mock.patch.object(self.http, "_post", return_value=({"memories": [], "total": 0, "offset": 3,
                                                                  "stores": []}, "ok")) as post:
            self.http.list_memories(OWNER, source="main", query="  tea  ", offset=3, limit=7, context={"a": 1},
                                    tenant_id="g1", timeout=2.0)
            self.http.list_memories(OWNER)
        first, second = post.call_args_list
        self.assertEqual(first.args[0], "/v1/memories/list")
        self.assertEqual(first.args[1], {"speaker": OWNER, "source": "main", "query": "tea", "offset": 3, "limit": 7,
                                         "context": {"a": 1}})
        self.assertEqual((first.args[3], first.args[4]), ("list", "g1"))
        self.assertEqual(second.args[1], {"speaker": OWNER, "offset": 0, "limit": 20})

    def test_arguments_the_gateway_would_refuse_are_not_sent(self):
        bad = [{"speaker": None}, {"speaker": ""}, {"speaker": 5}, {"speaker": "x" * 65},
               {"source": ""}, {"source": 5}, {"source": "s" * 129}, {"query": ""}, {"query": "  "},
               {"query": "q" * 201}, {"query": 5}, {"offset": -1}, {"offset": 1000001}, {"offset": True},
               {"offset": 1.5}, {"limit": 0}, {"limit": 51}, {"limit": True}, {"limit": "5"},
               {"context": "x"}]
        for client in self.each():
            with mock.patch.object(client, "_post") as post:
                for kw in bad:
                    with self.subTest(kw=kw):
                        args = dict({"speaker": OWNER}, **kw)
                        self.assertEqual(client.list_memories(args.pop("speaker"), **args), {})
            post.assert_not_called()

    def test_any_failure_is_an_empty_dict(self):
        reader = MemoryClient(self.url, READER)
        self.assertEqual(reader.list_memories(OWNER), {})  # 403
        self.assertEqual(self.http.list_memories(BOB), {})  # not the owner
        self.assertEqual(MemoryClient("", "").list_memories(OWNER), {})
        self.assertEqual(MemoryClient("http://127.0.0.1:1", TOKEN).list_memories(OWNER), {})
        self.assertEqual(MemoryClient(self.url, "wrong-token").list_memories(OWNER), {})
        self.assertEqual(LocalClient(self.gw, "reader", start=False).list_memories(OWNER), {})
        self.assertEqual(LocalClient(None).list_memories(OWNER), {})

    def test_a_malformed_answer_is_an_empty_dict(self):
        good = {"memories": [], "total": 0, "offset": 0, "stores": []}
        for answer in ({"memories": "x", "total": 0, "offset": 0, "stores": []}, dict(good, total="0"),
                       dict(good, total=True), dict(good, offset=None), dict(good, stores=None), {}):
            with self.subTest(answer=answer):
                with mock.patch.object(self.http, "_post", return_value=(answer, "ok")):
                    self.assertEqual(self.http.list_memories(OWNER), {})
        with mock.patch.object(self.http, "_post", return_value=(dict(good, memories=[{"id": "a"}, "x", 5]), "ok")):
            self.assertEqual(self.http.list_memories(OWNER)["memories"], [{"id": "a"}])

    def test_no_text_is_logged(self):
        self.http.list_memories(BOB)
        self.local.list_memories(BOB)
        self.assertNotIn("tea", " ".join(self.warnings))
        self.assertTrue(self.warnings)


class GetTests(ClientCase):
    def test_the_memory_comes_back(self):
        for client in self.each():
            memory = client.get_memory(OWNER, "main", "m1")
            self.assertEqual((memory["id"], memory["text"], memory["cues"]),
                             ("m1", "first memory about tea", ["tea time"]))

    def test_every_failure_is_an_empty_dict(self):
        for client in self.each():
            self.assertEqual(client.get_memory(OWNER, "main", "nope"), {})
            self.assertEqual(client.get_memory(OWNER, "other", "m1"), {})
            self.assertEqual(client.get_memory(BOB, "main", "m1"), {})

    def test_arguments_the_gateway_would_refuse_are_not_sent(self):
        for client in self.each():
            with mock.patch.object(client, "_post") as post:
                for args in ((None, "main", "m1"), ("", "main", "m1"), (OWNER, "", "m1"), (OWNER, 5, "m1"),
                             (OWNER, "s" * 129, "m1"), (OWNER, "main", ""), (OWNER, "main", 5),
                             (OWNER, "main", "i" * 513), ("x" * 65, "main", "m1")):
                    with self.subTest(args=args):
                        self.assertEqual(client.get_memory(*args), {})
                self.assertEqual(client.get_memory(OWNER, "main", "m1", context="x"), {})
            post.assert_not_called()

    def test_what_is_sent_and_a_malformed_answer(self):
        with mock.patch.object(self.http, "_post", return_value=({"memory": {"id": "m1", "text": "t"}}, "ok")) as post:
            self.assertEqual(self.http.get_memory(OWNER, "main", "m1", context={"a": "b"}, tenant_id="g1",
                                                  timeout=3.0), {"id": "m1", "text": "t"})
        self.assertEqual(post.call_args.args[:2], ("/v1/memories/get", {"speaker": OWNER, "source": "main",
                                                                          "id": "m1", "context": {"a": "b"}}))
        for answer in ({}, {"memory": "x"}, {"memory": ["a"]}, {"memory": None}):
            with mock.patch.object(self.http, "_post", return_value=(answer, "ok")):
                self.assertEqual(self.http.get_memory(OWNER, "main", "m1"), {})


class SetCuesTests(ClientCase):
    def test_the_cues_are_replaced_and_the_stored_ones_come_back(self):
        for client in self.each():
            self.assertEqual(client.set_cues(OWNER, "main", "m2", [" one ", "two", "one"]), ["one", "two"])
            self.assertEqual(client.get_memory(OWNER, "main", "m2")["cues"], ["one", "two"])
            self.assertEqual(client.set_cues(OWNER, "main", "m2", []), [])
            self.assertNotIn("cues", client.get_memory(OWNER, "main", "m2"))

    def test_every_failure_is_none(self):
        for client in self.each():
            self.assertIsNone(client.set_cues(OWNER, "main", "nope", ["x"]))
            self.assertIsNone(client.set_cues(OWNER, "other", "m1", ["x"]))
            self.assertIsNone(client.set_cues(BOB, "main", "m1", ["x"]))
        self.assertIsNone(MemoryClient("", "").set_cues(OWNER, "main", "m1", ["x"]))
        self.assertIsNone(LocalClient(None).set_cues(OWNER, "main", "m1", ["x"]))
        self.assertEqual(self.http.get_memory(OWNER, "main", "m1")["cues"], ["tea time"])

    def test_arguments_the_gateway_would_refuse_are_not_sent(self):
        for client in self.each():
            with mock.patch.object(client, "_post") as post:
                for args in ((None, "main", "m1", ["x"]), (OWNER, "", "m1", ["x"]), (OWNER, "main", "", ["x"]),
                             (OWNER, "main", "m1", "x"), (OWNER, "main", "m1", None), (OWNER, "main", "m1", [5]),
                             (OWNER, "main", "m1", [""]), (OWNER, "main", "m1", ["x" * 61]),
                             (OWNER, "main", "m1", ["a"] * 7 + ["b"]), (OWNER, "main", "m1", ["two\nlines"]),
                             (OWNER, "main", "m1", ("x",))):
                    with self.subTest(args=args):
                        self.assertIsNone(client.set_cues(*args))
                self.assertIsNone(client.set_cues(OWNER, "main", "m1", ["x"], context="x"))
            post.assert_not_called()

    def test_what_is_sent_is_the_cleaned_list_and_a_malformed_answer_is_none(self):
        with mock.patch.object(self.http, "_post", return_value=({"status": "ok", "cues": ["a"]}, "ok")) as post:
            self.assertEqual(self.http.set_cues(OWNER, "main", "m1", [" a ", "a"], context={"k": 1},
                                                tenant_id="g1", timeout=3.0), ["a"])
            self.http.set_cues(OWNER, "main", "m1", [])
        first, second = post.call_args_list
        self.assertEqual(first.args[:2], ("/v1/memories/cues", {"speaker": OWNER, "source": "main", "id": "m1",
                                                                  "cues": ["a"], "context": {"k": 1}}))
        self.assertEqual((first.args[3], first.args[4]), ("cues", "g1"))
        self.assertEqual(second.args[1]["cues"], [])
        for answer in ({}, {"status": "ok"}, {"status": "ok", "cues": "x"}, {"status": "no", "cues": []},
                       {"cues": []}):
            with mock.patch.object(self.http, "_post", return_value=(answer, "ok")):
                self.assertIsNone(self.http.set_cues(OWNER, "main", "m1", ["a"]))
        with mock.patch.object(self.http, "_post", return_value=({"status": "ok", "cues": ["a", 5, "b"]}, "ok")):
            self.assertEqual(self.http.set_cues(OWNER, "main", "m1", ["a"]), ["a", "b"])

    def test_the_default_timeouts(self):
        import inspect
        self.assertEqual(inspect.signature(MemoryClient.list_memories).parameters["timeout"].default, 7.0)
        self.assertEqual(inspect.signature(MemoryClient.get_memory).parameters["timeout"].default, 7.0)
        self.assertEqual(inspect.signature(MemoryClient.set_cues).parameters["timeout"].default, 12.0)


if __name__ == "__main__":
    unittest.main()
