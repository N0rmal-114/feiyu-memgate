"""The owner sees and undoes a replacement: `superseded_by` in /v1/memories/list and /get, and the route
POST /v1/memories/replaced (a ref marks a memory as replaced by another memory of the same store, null takes the mark
off). Who may ask is the same code as the other management routes (tests/test_gateway_manage.py checks it for all of
them); here: what the new route answers, what it refuses, and that nothing but the one field changes.
"""
import http.client
import json
import threading
import unittest

from feiyu_memgate.backends.inmemory import InMemoryBackend
from feiyu_memgate.client import MemoryClient
from feiyu_memgate.client.local import LocalClient
from feiyu_memgate.gateway import server as gateway_server
from feiyu_memgate.gateway.app import Gateway
from feiyu_memgate.identity import TableIdentity
from feiyu_memgate.model import ClientPolicy
from tests.test_gateway_manage import BOB, OWNER, PEOPLE, STRANGER, Case, owner_policy

MARK = "superseded_by"
TOKEN = "tok-replaced-owner-".ljust(40, "0")
SECRET_TEXT = "SECRET-TEXT the owner lives in the south of town"

RECORDS = {
    "old": (SECRET_TEXT, "2026-01-01", {"kind": "identity"}, ["home", "where I live"]),
    "new": ("NEWER the owner lives in the north of town", "2026-06-01", {"kind": "identity"}, []),
    "other": ("OTHER the owner plays the cello", "2026-03-03", {}, []),
}


class NoSetFields(InMemoryBackend):
    """A store that cannot change a field."""
    set_fields = None


class Plain(InMemoryBackend):
    stores_fields = False


class RCase(Case):
    def store(self, cls=InMemoryBackend, **options):
        return self.memory_store(cls, records=RECORDS, **options)

    def replaced(self, gw, by, ref="old", source="main", speaker=OWNER, client="owner", **body):
        if speaker is not None:
            body["speaker"] = speaker
        body.update({"source": source, "id": ref})
        if by is not ...:
            body["by"] = by
        return gw.set_memory_replaced(client, body)

    def mark(self, store, ref="old"):
        return store.record(ref)["fields"].get(MARK)


class MarkTests(RCase):
    def test_a_ref_marks_the_memory_and_the_answer_says_so(self):
        store = self.store()
        gw = self.gateway({"main": store})
        reply = self.replaced(gw, "new")
        self.assertEqual((reply.status, reply.body), (200, {"status": "ok", "superseded_by": "new"}))
        self.assertEqual(self.mark(store), "new")
        self.assertIsNone(self.mark(store, "new"))
        self.assertIsNone(self.mark(store, "other"))

    def test_nothing_but_the_one_field_changes(self):
        store = self.store()
        gw = self.gateway({"main": store})
        before = store.record("old")
        self.replaced(gw, "new")
        after = store.record("old")
        self.assertEqual({k: v for k, v in after.items() if k != "fields"},
                         {k: v for k, v in before.items() if k != "fields"})
        self.assertEqual(after["fields"], dict(before["fields"], **{MARK: "new"}))

    def test_null_takes_the_mark_off_and_a_memory_without_one_is_fine(self):
        store = self.store()
        gw = self.gateway({"main": store})
        self.replaced(gw, "new")
        reply = self.replaced(gw, None)
        self.assertEqual((reply.status, reply.body), (200, {"status": "ok", "superseded_by": None}))
        self.assertIsNone(self.mark(store))
        self.assertEqual(store.record("old")["fields"], {"kind": "identity", "audience": "owner"})
        self.assertEqual(self.replaced(gw, None).status, 200)  # again: nothing to take off, still ok

    def test_the_mark_can_be_moved_to_another_memory(self):
        store = self.store()
        gw = self.gateway({"main": store})
        self.replaced(gw, "new")
        self.replaced(gw, "other")
        self.assertEqual(self.mark(store), "other")

    def test_a_memory_cannot_be_replaced_by_itself(self):
        store = self.store()
        gw = self.gateway({"main": store})
        self.assertError(self.replaced(gw, "old"), 400, "bad_id")
        self.assertIsNone(self.mark(store))

    def test_by_has_to_be_a_ref_or_null_and_must_be_given(self):
        gw = self.gateway({"main": self.store()})
        for bad in ("", 5, True, ["new"], {"a": 1}, "x" * 513, ...):
            with self.subTest(bad=bad):
                self.assertError(self.replaced(gw, bad), 400, "bad_id")

    def test_the_replacement_has_to_exist_in_the_same_store(self):
        store, other = self.store(), self.store()
        other.put("only in the other store", ref="elsewhere")
        gw = self.gateway({"main": store, "other": other})
        self.assertError(self.replaced(gw, "nothing"), 404, "unknown_memory")
        self.assertError(self.replaced(gw, "elsewhere"), 404, "unknown_memory")
        self.assertIsNone(self.mark(store))

    def test_the_memory_itself_has_to_exist(self):
        gw = self.gateway({"main": self.store()})
        self.assertError(self.replaced(gw, "new", ref="nothing"), 404, "unknown_memory")
        self.assertError(self.replaced(gw, None, ref="nothing"), 404, "unknown_memory")

    def test_a_replacement_the_owner_level_client_cannot_see_does_not_exist_for_it(self):
        # an unreadable record counts as no record
        class Hidden(InMemoryBackend):
            def record(self, ref):
                if ref == "new":
                    return {"ref": ref}
                return super().record(ref)

        store = self.store(Hidden)
        gw = self.gateway({"main": store})
        self.assertError(self.replaced(gw, "new"), 404, "unknown_memory")

    def test_bad_source_and_id_come_first(self):
        gw = self.gateway({"main": self.store()})
        self.assertError(gw.set_memory_replaced("owner", {"speaker": OWNER, "source": 5, "id": "old", "by": None}),
                         400, "bad_source")
        self.assertError(gw.set_memory_replaced("owner", {"speaker": OWNER, "source": "main", "id": "", "by": None}),
                         400, "bad_id")

    def test_a_store_that_is_not_managed_is_forbidden(self):
        store, other = self.store(), self.store()
        gw = self.gateway({"main": store, "other": other})
        self.assertError(self.replaced(gw, "new", source="other"), 403, "forbidden")
        self.assertError(self.replaced(gw, "new", source="nothing"), 403, "forbidden")
        self.assertIsNone(self.mark(other))

    def test_a_store_that_cannot_change_a_field_is_a_409(self):
        read_only = self.store()
        read_only.writable = False
        for store in (self.store(NoSetFields), self.store(Plain), read_only):
            with self.subTest(store=type(store).__name__):
                gw = self.gateway({"main": store})
                self.assertError(self.replaced(gw, "new"), 409, "unsupported")

    def test_a_store_that_fails_is_a_502_and_the_log_has_no_content(self):
        class Boom(InMemoryBackend):
            def set_fields(self, ref, changes, timeout=None, ctl=None):
                raise RuntimeError("boom " + SECRET_TEXT)

        gw = self.gateway({"main": self.store(Boom)})
        reply = self.replaced(gw, "new")
        self.assertError(reply, 502, "backend_unavailable")
        self.assertNotIn("SECRET", "\n".join(self.lines))
        self.assertNotIn("boom", "\n".join(self.lines))

    def test_a_memory_gone_while_it_was_being_marked_is_a_404(self):
        class Gone(InMemoryBackend):
            def set_fields(self, ref, changes, timeout=None, ctl=None):
                return False

        gw = self.gateway({"main": self.store(Gone)})
        self.assertError(self.replaced(gw, "new"), 404, "unknown_memory")

    def test_the_note_is_a_count_and_nothing_else(self):
        gw = self.gateway({"main": self.store()})
        self.assertEqual(self.replaced(gw, "new").note, "replaced=1")
        self.assertEqual(self.replaced(gw, None).note, "replaced=0")
        self.assertNotIn("old", self.replaced(gw, "new").note)


class WhoMayAskTests(RCase):
    def test_the_owner_in_person_is_answered_through_every_account(self):
        gw = self.gateway({"main": self.store()})
        for account in (OWNER, "dsh:local"):
            self.assertEqual(self.replaced(gw, "new", speaker=account).status, 200)

    def test_anyone_else_is_forbidden_and_changes_nothing(self):
        store = self.store()
        gw = self.gateway({"main": store})
        for speaker in (BOB, STRANGER, None):
            with self.subTest(speaker=speaker):
                self.assertError(self.replaced(gw, "new", speaker=speaker), 403, "forbidden")
        self.assertIsNone(self.mark(store))

    def test_a_client_without_manage_is_forbidden(self):
        gw = self.gateway({"main": self.store()}, clients={"owner": owner_policy(manage=False)})
        self.assertError(self.replaced(gw, "new"), 403, "forbidden")
        self.assertEqual(gw.admit("owner", "manage").status, 403)

    def test_a_bad_speaker_or_context_is_refused(self):
        gw = self.gateway({"main": self.store()})
        self.assertError(self.replaced(gw, "new", speaker="not an account"), 400, "bad_speaker")
        self.assertError(self.replaced(gw, "new", context="x"), 400, "bad_context")


class SeenByTheOwnerTests(RCase):
    def test_list_and_get_show_the_mark_in_the_fields(self):
        store = self.store()
        gw = self.gateway({"main": store})
        self.replaced(gw, "new")
        listed = self.listing(gw).body["memories"]
        by_id = {m["id"]: m for m in listed}
        self.assertEqual(by_id["old"]["fields"][MARK], "new")
        self.assertNotIn(MARK, by_id["new"]["fields"])
        got = self.get(gw, ref="old").body["memory"]
        self.assertEqual(got["fields"][MARK], "new")
        self.replaced(gw, None)
        self.assertNotIn(MARK, self.get(gw, ref="old").body["memory"]["fields"])


class RouteTableTests(unittest.TestCase):
    def setUp(self):
        store = InMemoryBackend()
        store.put("a", ref="m1", date="2026-01-01")
        store.put("b", ref="m2", date="2026-01-02")
        clients = {"owner": ClientPolicy("owner", recall=("main",), platforms=("qq",), manage=True),
                   "plain": ClientPolicy("plain", recall=("main",), platforms=("qq",))}
        self.gw = Gateway({"main": store}, clients, {"owner": TOKEN, "plain": "tok-replaced-plain-".ljust(40, "0")},
                          identity=TableIdentity(people=PEOPLE, hash_key="identity-key-for-tests-".ljust(40, "k")),
                          log=lambda line: None)
        self.server = gateway_server.make_server(self.gw, "127.0.0.1", 0)
        thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()

        def stop():
            self.server.shutdown()
            self.server.server_close()
            thread.join(5)

        self.addCleanup(stop)
        self.port = self.server.server_address[1]
        self.store = store

    def send(self, method, path, body=None, token=TOKEN):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            headers = {"Authorization": "Bearer " + token} if token is not None else {}
            conn.request(method, path, body=None if body is None else json.dumps(body).encode(), headers=headers)
            response = conn.getresponse()
            return response.status, json.loads(response.read().decode("utf-8"))
        finally:
            conn.close()

    def test_the_route_is_in_the_table_and_there_are_eleven(self):
        self.assertEqual(gateway_server.ROUTES[("POST", "/v1/memories/replaced")], "manage")
        self.assertIn("/v1/memories/replaced", gateway_server.ROUTE_PATHS)
        self.assertEqual(len(gateway_server.ROUTE_PATHS), 11)

    def test_over_http_the_owner_marks_and_unmarks(self):
        body = {"speaker": OWNER, "source": "main", "id": "m1", "by": "m2"}
        self.assertEqual(self.send("POST", "/v1/memories/replaced", body),
                         (200, {"status": "ok", "superseded_by": "m2"}))
        self.assertEqual(self.store.record("m1")["fields"][MARK], "m2")
        self.assertEqual(self.send("POST", "/v1/memories/replaced", dict(body, by=None)),
                         (200, {"status": "ok", "superseded_by": None}))
        self.assertNotIn(MARK, self.store.record("m1")["fields"])

    def test_a_token_is_needed_and_manage_and_post(self):
        body = {"speaker": OWNER, "source": "main", "id": "m1", "by": "m2"}
        self.assertEqual(self.send("POST", "/v1/memories/replaced", body, token=None)[0], 401)
        self.assertEqual(self.send("POST", "/v1/memories/replaced", body, token="wrong")[0], 401)
        self.assertEqual(self.send("POST", "/v1/memories/replaced", body, token="tok-replaced-plain-".ljust(40, "0")
                                   )[1]["code"], "forbidden")
        for method in ("GET", "PUT", "DELETE"):
            self.assertEqual(self.send(method, "/v1/memories/replaced")[0], 405)
        self.assertEqual(self.send("POST", "/v1/memories/replaced", ["x"])[0], 400)

    def test_the_access_log_note_holds_a_count_only(self):
        lines = []
        self.gw._log = lines.append
        self.send("POST", "/v1/memories/replaced", {"speaker": OWNER, "source": "main", "id": "m1", "by": "m2"})
        log = "\n".join(lines)
        self.assertIn("/v1/memories/replaced 200", log)
        self.assertIn("replaced=1", log)
        for secret in (OWNER, TOKEN, "m1", "m2"):
            self.assertNotIn(secret, log)


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.warnings = []
        self.store = InMemoryBackend()
        self.store.put("first", ref="m1", date="2026-01-01")
        self.store.put("second", ref="m2", date="2026-01-02")
        clients = {"owner": ClientPolicy("owner", recall=("main",), platforms=("qq",), manage=True)}
        self.gw = Gateway({"main": self.store}, clients, {"owner": TOKEN}, log=lambda line: None,
                          identity=TableIdentity(people=PEOPLE, hash_key="identity-key-for-tests-".ljust(40, "k")))
        server = gateway_server.make_server(self.gw, "127.0.0.1", 0)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()

        def stop():
            server.shutdown()
            server.server_close()
            thread.join(5)

        self.addCleanup(stop)

        class Log:
            def warning(inner, fmt, *args):
                self.warnings.append(fmt % args)

        self.clients = {"http": MemoryClient("http://127.0.0.1:%d" % server.server_address[1], TOKEN, logger=Log()),
                        "local": LocalClient(self.gw, "owner", logger=Log(), start=False)}

    def each(self):
        for name, client in self.clients.items():
            with self.subTest(client=name):
                yield client

    def test_set_replaced_gives_the_ref_now_stored_or_an_empty_string_when_cleared(self):
        for client in self.each():
            self.assertEqual(client.set_replaced(OWNER, "main", "m1", "m2"), "m2")
            self.assertEqual(self.store.record("m1")["fields"][MARK], "m2")
            self.assertEqual(client.set_replaced(OWNER, "main", "m1", None), "")
            self.assertNotIn(MARK, self.store.record("m1")["fields"])

    def test_any_failure_is_none_and_never_an_exception(self):
        for client in self.each():
            self.assertIsNone(client.set_replaced(OWNER, "main", "m1", "nope"))
            self.assertIsNone(client.set_replaced(OWNER, "main", "m1", "m1"))
            self.assertIsNone(client.set_replaced(OWNER, "other", "m1", "m2"))
            self.assertIsNone(client.set_replaced(BOB, "main", "m1", "m2"))
            self.assertIsNone(client.set_replaced(OWNER, "main", "nope", None))
            self.assertNotIn(MARK, self.store.record("m1")["fields"])
        self.assertIsNone(MemoryClient("", "").set_replaced(OWNER, "main", "m1", "m2"))
        self.assertIsNone(LocalClient(None).set_replaced(OWNER, "main", "m1", "m2"))

    def test_arguments_the_gateway_would_refuse_are_not_sent(self):
        bad = [(None, "main", "m1", "m2"), ("", "main", "m1", "m2"), (OWNER, "", "m1", "m2"), (OWNER, 5, "m1", "m2"),
               (OWNER, "main", "", "m2"), (OWNER, "main", 5, "m2"), (OWNER, "main", "m1", ""),
               (OWNER, "main", "m1", 5), (OWNER, "main", "m1", "x" * 513), (OWNER, "main", "m1", "m1")]
        for client in self.each():
            sent = []
            original = client._post

            def spy(*args, **kw):
                sent.append(args)
                return original(*args, **kw)

            client._post = spy
            try:
                for args in bad:
                    with self.subTest(args=args):
                        self.assertIsNone(client.set_replaced(*args))
                self.assertIsNone(client.set_replaced(OWNER, "main", "m1", "m2", context="x"))
            finally:
                del client._post
            self.assertEqual(sent, [])

    def test_the_body_that_is_sent(self):
        client = self.clients["http"]
        sent = []
        original = client._post

        def spy(path, payload, deadline, what, tenant_id=None):
            sent.append((path, payload, what, tenant_id))
            return original(path, payload, deadline, what, tenant_id)

        client._post = spy
        try:
            client.set_replaced(OWNER, "main", "m1", "m2", context={"k": 1}, tenant_id=None)
            client.set_replaced(OWNER, "main", "m1", None)
        finally:
            del client._post
        self.assertEqual(sent[0][:3], ("/v1/memories/replaced", {"speaker": OWNER, "context": {"k": 1}, "source": "main",
                                                                "id": "m1", "by": "m2"}, "replaced"))
        self.assertEqual(sent[1][1]["by"], None)
        self.assertIn("by", sent[1][1])


if __name__ == "__main__":
    unittest.main()
