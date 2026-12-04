"""Core memory in the gateway: POST /v1/standing and POST /v1/standing/core.

This is the part that decides who may see the owner's private memories, so each protection has a test of its
own that fails when only that protection is taken out (the four conditions, the owner-level stores only, the
record's own audience, the redactor, the refs-only state). What each rule must do is written by hand below:
the accounts, the memories, the expected bodies; not computed by the code under test.
"""
import calendar
import http.client
import json
import re
import threading
import unittest
from unittest import mock

from feiyu_memgate.backends.inmemory import InMemoryBackend
from feiyu_memgate.backends.sqlite import SQLiteBackend
from feiyu_memgate.client import MemoryClient
from feiyu_memgate.client.local import LocalClient
from feiyu_memgate.core import redact as redact_module
from feiyu_memgate.errors import ConfigError
from feiyu_memgate.gateway import app as gateway_app
from feiyu_memgate.gateway import server as gateway_server
from feiyu_memgate.gateway.app import Gateway
from feiyu_memgate.identity import TableIdentity
from feiyu_memgate.model import ClientPolicy
from feiyu_memgate.standing import Standing, State
from feiyu_memgate.tenants.base import TenantProvider

from tests.waiting import wait_until

NOW = float(calendar.timegm((2026, 11, 28, 12, 0, 0)))
DAY, NEXT_DAY = "2026-11-28", "2026-11-29"
KEY = "identity-key-for-tests-".ljust(40, "k")
OWNER, OWNER_ALSO = "qq:10001", "dsh:local"
BOB, STRANGER = "qq:10002", "qq:99999"
PEOPLE = {"amy": {"owner": True, "accounts": [OWNER, OWNER_ALSO]}, "bob": {"accounts": [BOB]}}
TOKEN = "tok-standing-owner-".ljust(40, "0")
READER_TOKEN = "tok-standing-reader-".ljust(40, "0")

# ref -> (text, date, fields)
RECORDS = {
    "i1": ("IDENT-OWNER the owner lives in Hangzhou", "2025-05-05", {"kind": "identity"}),
    "i2": ("IDENT-BOB bob is allergic to nuts", "2025-06-06", {"kind": "identity", "speaker": "bob"}),
    "e1": ("EVENT-ONE dinner on Friday", "2026-03-03", {"kind": "event"}),
}
ITEM_I1 = {"id": "i1", "source": "private", "text": RECORDS["i1"][0], "date": "2025-05-05"}
ITEM_E1 = {"id": "e1", "source": "private", "text": RECORDS["e1"][0], "date": "2026-03-03"}


class Wall:
    def __init__(self, now=NOW):
        self.now = now

    def __call__(self):
        return self.now


class Fake:
    """A store that keeps fields and lists its records; `rows` is a list of {"ref", "text", "date", "fields"}."""
    stores_fields = True
    writable = False

    def __init__(self, rows=(), broken=False):
        self.rows = list(rows)
        self.broken = broken
        self.reads = 0

    def records(self):
        self.reads += 1
        if self.broken:
            raise RuntimeError("boom")
        return iter([dict(row) for row in self.rows])

    def record(self, ref):
        for row in self.rows:
            if row["ref"] == ref:
                return dict(row)
        raise KeyError(ref)

    def read(self, ref, timeout=None, ctl=None):
        return self.record(ref)["text"]

    def health(self):
        return True

    def close(self):
        pass


class Flaky(SQLiteBackend):
    """A real sqlite store whose listing can be switched off."""
    broken = False

    def records(self):
        if self.broken:
            raise RuntimeError("boom")
        return super().records()


class WithoutFields(InMemoryBackend):
    stores_fields = False


class FieldlessFake(Fake):
    """Lists records that look like identity facts, but declares that it keeps no record fields."""
    stores_fields = False


class WithoutRecords(SQLiteBackend):
    records = None


class Tenants(TenantProvider):
    def __init__(self, store):
        self.tenant = store
        self.asked = []

    def valid_id(self, tenant_id):
        return isinstance(tenant_id, str) and tenant_id.isalnum()

    def store(self, tenant_id):
        self.asked.append(tenant_id)
        return self.tenant if tenant_id == "g1" else None

    def close(self):
        self.tenant.close()


def rows(records=RECORDS):
    return [{"ref": ref, "text": text, "date": date, "fields": fields} for ref, (text, date, fields) in
            records.items()]


def owner_policy(**kw):
    kw.setdefault("recall", ("private",))
    kw.setdefault("platforms", ("qq", "dsh"))
    kw.setdefault("standing", True)
    kw.setdefault("standing_edit", True)
    return ClientPolicy("owner", **kw)


def table(**options):
    options.setdefault("people", PEOPLE)
    options.setdefault("hash_key", KEY)
    return TableIdentity(**options)


class Case(unittest.TestCase):
    def setUp(self):
        self.wall = Wall()
        self.lines = []

    def sqlite(self, name="private", records=RECORDS, cls=SQLiteBackend):
        import os
        import tempfile
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = cls(os.path.join(folder.name, name + ".db"))
        self.addCleanup(store.close)
        for ref, (text, date, fields) in records.items():
            store.put(text, ref=ref, date=date, fields=fields)
        return store

    def service(self, **kw):
        state = State(":memory:", wall=self.wall)
        kw.setdefault("rule", "identity")  # picking by rule is off unless asked for; most tests here are about it
        service = Standing(state, wall=self.wall, **kw)
        self.addCleanup(service.close)
        return service

    def gateway(self, stores=None, clients=None, standing=True, identity=True, **options):
        if stores is None:
            stores = {"private": self.sqlite()}
        clients = {"owner": owner_policy()} if clients is None else clients
        tokens = {name: ("tok-%s-" % name).ljust(40, "0") for name in clients}
        tokens["owner"] = TOKEN if "owner" in clients else None
        options.setdefault("log", self.lines.append)
        options.setdefault("clock", lambda: 1000.0)
        gw = Gateway(stores, clients, {name: token for name, token in tokens.items() if token},
                     standing=self.service() if standing is True else standing,
                     identity=table() if identity is True else identity, **options)
        self.addCleanup(gw.close)
        return gw

    @staticmethod
    def core(gw, speaker=OWNER, client="owner", **body):
        if speaker is not None:
            body["speaker"] = speaker
        return gw.read_core(client, body)

    @staticmethod
    def mark(gw, entries, speaker=OWNER, client="owner", **body):
        if speaker is not None:
            body["speaker"] = speaker
        return gw.mark_core(client, dict(body, set=entries))

    @staticmethod
    def ids(reply):
        return [item["id"] for item in reply.body["core"]]

    def marks(self, gw):
        return [mark[:3] for mark in gw.standing.marks()]

    def assertNoText(self, *things):
        text = " ".join(str(thing) for thing in things)
        for _, (memory, _, _) in RECORDS.items():
            self.assertNotIn(memory, text)


class Http:
    """Mixin: serve `self.gw` and post to it."""

    def serve(self, gw):
        server = gateway_server.make_server(gw, "127.0.0.1", 0)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()

        def stop():
            server.shutdown()
            server.server_close()
            thread.join(5)

        self.addCleanup(stop)
        self.port = server.server_address[1]
        self.url = "http://127.0.0.1:%d" % self.port
        return server

    def send(self, method, path, body=None, token=TOKEN):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            headers = {"Authorization": "Bearer " + token} if token is not None else {}
            conn.request(method, path, body=None if body is None else json.dumps(body).encode(), headers=headers)
            response = conn.getresponse()
            return response.status, response.read().decode("utf-8")
        finally:
            conn.close()


# ---------------------------------------------------------------- the answer

class AnswerTests(Case):
    def test_the_owner_gets_the_identity_memory_about_them_and_nothing_else(self):
        gw = self.gateway()
        reply = self.core(gw)
        self.assertEqual((reply.status, reply.body), (200, {"day": DAY, "core": [ITEM_I1]}))

    def test_every_account_of_the_owner_is_the_owner(self):
        gw = self.gateway()
        for account in (OWNER, OWNER_ALSO):
            with self.subTest(account=account):
                self.assertEqual(self.core(gw, account).body, {"day": DAY, "core": [ITEM_I1]})

    def test_an_item_without_a_date_has_no_date_key_and_there_are_no_fields(self):
        store = Fake(rows({"i1": ("IDENT no date", None, {"kind": "identity"})}))
        reply = self.core(self.gateway({"private": store}))
        self.assertEqual(reply.body["core"], [{"id": "i1", "source": "private", "text": "IDENT no date"}])

    def test_the_note_has_a_count_and_nothing_else(self):
        gw = self.gateway()
        self.assertEqual(self.core(gw).note, "core=1")
        self.assertEqual(self.core(gw, BOB).note, "core=0")

    def test_the_second_answer_of_the_day_is_the_same(self):
        gw = self.gateway()
        self.assertEqual(self.core(gw).body, self.core(gw).body)

    def test_a_context_is_accepted_and_a_bad_one_is_refused(self):
        gw = self.gateway()
        self.assertEqual(self.core(gw, context={"chat": "c1", "n": 3, "on": True}).status, 200)
        for context in ("x", ["a"], {"a": ["b"]}, {"k" * 65: "v"}, {"a": "v" * 201}):
            with self.subTest(context=context):
                reply = self.core(gw, context=context)
                self.assertEqual((reply.status, reply.body["code"]), (400, "bad_context"))

    def test_a_body_that_is_not_an_object_is_a_bad_request(self):
        gw = self.gateway()
        reply = gw.read_core("owner", ["x"])
        self.assertEqual((reply.status, reply.body["code"]), (400, "bad_request"))

    def test_an_unknown_client_is_401(self):
        self.assertEqual(self.gateway().read_core("nobody", {}).status, 401)
        self.assertEqual(self.gateway().mark_core("nobody", {}).status, 401)

    def test_a_memory_deleted_after_the_selection_was_cached_is_absent_next_time(self):
        store = self.sqlite()
        gw = self.gateway({"private": store})
        self.assertEqual(self.ids(self.core(gw)), ["i1"])
        self.assertTrue(store.delete("i1"))
        reply = self.core(gw)
        self.assertEqual((reply.status, reply.body), (200, {"day": DAY, "core": []}))

    def test_a_memory_that_changed_is_read_again_at_request_time(self):
        store = self.sqlite()
        gw = self.gateway({"private": store})
        self.core(gw)
        store.put("IDENT-OWNER the owner moved to Suzhou", ref="i1", date="2025-05-05", fields={"kind": "identity"})
        self.assertEqual(self.core(gw).body["core"][0]["text"], "IDENT-OWNER the owner moved to Suzhou")

    def test_the_state_file_holds_refs_and_never_memory_text(self):
        gw = self.gateway()
        self.mark(gw, [{"source": "private", "id": "e1", "mark": "add"}])
        self.core(gw)
        dump = " ".join(str(row) for table_name in ("marks", "selection", "info")
                        for row in gw.standing.state._db.execute("SELECT * FROM %s" % table_name))
        self.assertIn("e1", dump)
        self.assertNoText(dump)


# ---------------------------------------------------------------- the four conditions

class ConditionTests(Case):
    def test_1_a_client_without_standing_is_refused_by_the_handler(self):
        gw = self.gateway(clients={"owner": owner_policy(standing=False, standing_edit=False)})
        reply = self.core(gw)
        self.assertEqual((reply.status, reply.body), (403, {"error": "forbidden", "code": "forbidden"}))

    def test_2_standing_needs_an_owner_level_client(self):
        for audience in ("group", "public"):
            with self.subTest(audience=audience):
                with self.assertRaises(ConfigError) as caught:
                    self.gateway(clients={"owner": owner_policy(public=True, audience=audience, recall=())})
                self.assertIn("standing is for owner-level clients", str(caught.exception))

    def test_3_standing_needs_a_section_an_identity_table_and_platforms(self):
        for kw, text in (({"standing": None}, "needs a [standing] section"),
                         ({"identity": None}, "needs an [identity] section"),
                         ({"clients": {"owner": owner_policy(platforms=())}}, "needs platforms")):
            with self.subTest(text=text):
                with self.assertRaises(ConfigError) as caught:
                    self.gateway(**kw)
                self.assertIn(text, str(caught.exception))

    def test_4_another_named_person_gets_an_empty_core(self):
        reply = self.core(self.gateway(), BOB)
        self.assertEqual((reply.status, reply.body), (200, {"day": DAY, "core": []}))

    def test_4_a_stand_in_code_gets_an_empty_core(self):
        # nobody listed this account: with a hash key it is a stand-in code, never the owner
        reply = self.core(self.gateway(), STRANGER)
        self.assertEqual((reply.status, reply.body), (200, {"day": DAY, "core": []}))

    def test_4_a_stand_in_gets_an_empty_core_without_a_hash_key_too(self):
        reply = self.core(self.gateway(identity=table(hash_key=None)), STRANGER)
        self.assertEqual((reply.status, reply.body), (200, {"day": DAY, "core": []}))

    def test_4_no_speaker_gets_an_empty_core(self):
        reply = self.core(self.gateway(), None)
        self.assertEqual((reply.status, reply.body), (200, {"day": DAY, "core": []}))

    def test_4_a_non_owner_answer_does_not_even_read_the_stores(self):
        store = Fake(rows())
        gw = self.gateway({"private": store})
        for speaker in (BOB, STRANGER, None):
            self.core(gw, speaker)
        self.assertEqual(store.reads, 0)

    def test_4_an_owner_check_that_matched_none_with_none_would_still_refuse(self):
        # an identity that cannot name an owner must never turn "no speaker" into the owner
        class NoOwner(TableIdentity):
            @property
            def owner(self):
                return None

        gw = self.gateway(identity=NoOwner(people=PEOPLE, hash_key=KEY))
        self.assertEqual(self.core(gw, None).body["core"], [])
        self.assertEqual(self.mark(gw, [{"source": "private", "id": "e1", "mark": "add"}], None).status, 403)

    def test_a_platform_the_client_does_not_list_is_refused_as_for_a_recall(self):
        gw = self.gateway(clients={"owner": owner_policy(platforms=("qq",))})
        reply = self.core(gw, OWNER_ALSO)
        self.assertEqual((reply.status, reply.body["code"]), (403, "forbidden"))

    def test_a_bad_speaker_is_400(self):
        reply = self.core(self.gateway(), "not an account")
        self.assertEqual((reply.status, reply.body["code"]), (400, "bad_speaker"))

    def test_a_client_with_only_for_keeps_the_existing_refusals(self):
        gw = self.gateway(clients={"owner": owner_policy(only_for=("bob",))})
        self.assertEqual(self.core(gw, OWNER).status, 403)
        self.assertEqual(self.core(gw, None).status, 403)
        self.assertEqual(self.core(gw, STRANGER).status, 403)
        reply = self.core(gw, BOB)
        self.assertEqual((reply.status, reply.body), (200, {"day": DAY, "core": []}))


# ---------------------------------------------------------------- admit, and the two actions on their own

class AdmitTests(Case):
    def clients(self):
        return {"owner": owner_policy(),
                "viewer": ClientPolicy("viewer", recall=("private",), platforms=("qq",), standing=True),
                "reader": ClientPolicy("reader", recall=("private",))}

    def test_a_client_without_standing_is_refused_by_admit_and_by_the_handler(self):
        gw = self.gateway(clients=self.clients())
        for refused in (gw.admit("reader", "standing"), gw.read_core("reader", {"speaker": OWNER})):
            self.assertEqual((refused.status, refused.body), (403, {"error": "forbidden", "code": "forbidden"}))

    def test_a_client_without_standing_edit_is_refused_by_admit_and_by_the_handler(self):
        gw = self.gateway(clients=self.clients())
        entries = [{"source": "private", "id": "e1", "mark": "add"}]
        for name in ("viewer", "reader"):
            for refused in (gw.admit(name, "core"), self.mark(gw, entries, client=name)):
                self.assertEqual((refused.status, refused.body), (403, {"error": "forbidden", "code": "forbidden"}))
        self.assertEqual(self.marks(gw), [])

    def test_the_two_actions_do_not_ride_on_the_right_to_recall(self):
        gw = self.gateway(clients=self.clients())
        self.assertTrue(gw.clients["reader"].can_recall)
        self.assertIsNone(gw.admit("reader", "recall"))
        self.assertIsNotNone(gw.admit("reader", "standing"))
        self.assertIsNotNone(gw.admit("reader", "core"))
        self.assertIsNone(gw.admit("viewer", "standing"))
        self.assertIsNotNone(gw.admit("viewer", "core"))
        self.assertIsNone(gw.admit("owner", "standing"))
        self.assertIsNone(gw.admit("owner", "core"))

    def test_a_client_that_may_not_recall_but_has_standing_is_not_refused_for_recalling(self):
        # the standing check is its own: a client with no recall list at all can still be a standing client
        gw = self.gateway(clients={"owner": owner_policy(recall=())})
        self.assertIsNone(gw.admit("owner", "standing"))

    def test_the_rate_limit_applies_to_both_actions(self):
        gw = self.gateway(clients={"owner": owner_policy(rate_limit=2)})
        self.assertIsNone(gw.admit("owner", "standing"))
        self.assertIsNone(gw.admit("owner", "core"))
        refused = gw.admit("owner", "standing")
        self.assertEqual((refused.status, refused.body["code"]), (429, "rate_limited"))

    def test_an_unknown_client_is_401_from_admit(self):
        self.assertEqual(self.gateway().admit("nobody", "standing").status, 401)

    def test_the_handler_checks_again_without_admit(self):
        # an in-process caller never goes through admit(): the handler alone must refuse
        gw = self.gateway(clients=self.clients())
        self.assertEqual(gw.read_core("viewer", {"speaker": OWNER}).status, 200)
        self.assertEqual(gw.mark_core("viewer", {"speaker": OWNER, "set": [
            {"source": "private", "id": "e1", "mark": "add"}]}).status, 403)

    def test_a_gateway_without_a_standing_service_refuses_in_the_handler(self):
        gw = self.gateway(clients={"owner": owner_policy(standing=False, standing_edit=False, platforms=())}, standing=None,
                          identity=None)
        gw.clients["owner"] = owner_policy()  # a policy changed after the start-up checks
        for reply in (self.core(gw), self.mark(gw, [{"source": "private", "id": "e1", "mark": "add"}])):
            self.assertEqual((reply.status, reply.body["code"]), (403, "forbidden"))


# ---------------------------------------------------------------- which stores take part

class StoreTests(Case):
    def test_a_store_that_is_not_owner_level_never_contributes_even_when_the_client_recalls_from_it(self):
        wide = Fake(rows({"w1": ("IDENT-WIDE a public identity fact", "2024-01-01", {"kind": "identity"})}))
        for level in ("group", "public"):
            with self.subTest(level=level):
                gw = self.gateway({"private": self.sqlite(), "wide": wide},
                                  {"owner": owner_policy(recall=("wide", "private"))}, audiences={"wide": level})
                self.assertEqual(gw.clients["owner"].recall, ("wide", "private"))
                reply = self.core(gw)
                self.assertEqual(reply.body["core"], [ITEM_I1])
                self.assertEqual(wide.reads, 0)

    def test_the_stores_that_take_part_are_the_recall_list_in_its_order(self):
        second = self.sqlite("second", {"s1": ("IDENT-SECOND second store fact", "2025-01-01", {"kind": "identity"})})
        gw = self.gateway({"private": self.sqlite(), "second": second}, {"owner": owner_policy(
            recall=("second", "private"))})
        self.assertEqual([(i["source"], i["id"]) for i in self.core(gw).body["core"]],
                         [("second", "s1"), ("private", "i1")])

    def test_a_store_outside_the_recall_list_does_not_take_part(self):
        hidden = Fake(rows({"h1": ("IDENT-HIDDEN not in the list", "2025-01-01", {"kind": "identity"})}))
        gw = self.gateway({"private": self.sqlite(), "hidden": hidden})
        self.assertEqual(self.core(gw).body["core"], [ITEM_I1])
        self.assertEqual(hidden.reads, 0)

    def test_a_tenant_store_never_contributes(self):
        tenant_store = self.sqlite("tenant", {"t1": ("IDENT-TENANT a tenant identity fact", "2025-01-01",
                                                     {"kind": "identity"})})
        provider = Tenants(tenant_store)
        gw = self.gateway(clients={"owner": owner_policy(recall=("private", "@tenant"), tenants="groups")},
                          tenants={"groups": provider})
        reply = self.core(gw, tenant_id="g1")
        self.assertEqual((reply.status, reply.body), (200, {"day": DAY, "core": [ITEM_I1]}))
        self.assertNotIn("t1", [item["id"] for item in reply.body["core"]])
        for source in ("groups", "@tenant"):
            with self.subTest(source=source):
                marked = self.mark(gw, [{"source": source, "id": "t1", "mark": "add"}], tenant_id="g1")
                self.assertEqual((marked.status, marked.body["code"]), (403, "forbidden"))
        self.assertEqual(self.marks(gw), [])

    def test_the_tenant_id_of_an_owner_client_with_tenants_is_validated_as_for_any_request(self):
        provider = Tenants(self.sqlite("tenant", {}))
        gw = self.gateway(clients={"owner": owner_policy(recall=("private", "@tenant"), tenants="groups")},
                          tenants={"groups": provider})
        for body, status, code in (({}, 400, "bad_tenant"), ({"tenant_id": "bad id!"}, 400, "bad_tenant"),
                                   ({"tenant_id": "nobody"}, 403, "unknown_tenant")):
            with self.subTest(body=body):
                reply = self.core(gw, **body)
                self.assertEqual((reply.status, reply.body["code"]), (status, code))

    def test_a_client_without_tenants_may_not_send_a_tenant_id(self):
        reply = self.core(self.gateway(), tenant_id="g1")
        self.assertEqual((reply.status, reply.body["code"]), (400, "bad_tenant"))

    def test_a_store_without_fields_is_skipped(self):
        plain = FieldlessFake(rows({"p1": ("IDENT-PLAIN a fact in a store without fields", "2024-01-01",
                                           {"kind": "identity"})}))
        gw = self.gateway({"private": self.sqlite(), "plain": plain},
                          {"owner": owner_policy(recall=("plain", "private"))})
        self.assertEqual(self.core(gw).body["core"], [ITEM_I1])
        self.assertEqual(plain.reads, 0)
        marked = self.mark(gw, [{"source": "plain", "id": "p1", "mark": "add"}])
        self.assertEqual((marked.status, marked.body["code"]), (403, "forbidden"))

    def test_a_store_that_cannot_list_its_records_is_skipped(self):
        gw = self.gateway({"private": self.sqlite(), "nolist": self.sqlite("nolist", {}, WithoutRecords)},
                          {"owner": owner_policy(recall=("nolist", "private"))})
        self.assertEqual(self.core(gw).body["core"], [ITEM_I1])

    def test_a_client_that_recalls_only_from_stores_that_cannot_take_part_gets_an_empty_core(self):
        gw = self.gateway({"private": self.sqlite(), "plain": WithoutFields(memories=["x"])},
                          {"owner": owner_policy(recall=("plain",))})
        self.assertEqual(self.core(gw).body, {"day": DAY, "core": []})

    def test_a_mark_left_over_for_a_store_that_no_longer_takes_part_brings_nothing(self):
        # marks live in the state file; a store dropped from the recall list must not leak through them
        gw = self.gateway({"private": self.sqlite(), "other": self.sqlite("other")},
                          {"owner": owner_policy(recall=("private", "other"))})
        self.mark(gw, [{"source": "other", "id": "e1", "mark": "add"}])
        self.assertEqual([(i["source"], i["id"]) for i in self.core(gw).body["core"]],
                         [("other", "e1"), ("other", "i1"), ("private", "i1")])
        gw.clients["owner"] = owner_policy(recall=("private",))
        self.assertEqual([(i["source"], i["id"]) for i in self.core(gw).body["core"]], [("private", "i1")])

    def test_a_selection_naming_a_store_that_does_not_take_part_is_not_read(self):
        # defence in depth: the answer is built only from the stores of this request
        wide = Fake(rows({"w1": ("IDENT-WIDE a public identity fact", "2024-01-01", {"kind": "identity"})}))
        gw = self.gateway({"private": self.sqlite(), "wide": wide}, audiences={"wide": "public"})
        key = "private"
        gw.standing.state.save_selection(key, DAY, [("wide", "w1"), ("private", "i1")], gw.standing.state.marks_gen())
        reply = self.core(gw)
        self.assertEqual(reply.body["core"], [ITEM_I1])


# ---------------------------------------------------------------- records

class RecordTests(Case):
    def test_a_record_whose_stored_audience_is_unknown_counts_as_owner(self):
        store = Fake(rows({"o1": ("IDENT-ODD an odd level", "2025-01-01", {"kind": "identity", "audience": "bogus"}),
                           "o2": ("IDENT-NONE no level", "2025-01-02", {"kind": "identity"}),
                           "o3": ("IDENT-WIDE a wide one", "2025-01-03", {"kind": "identity", "audience": "public"})}))
        gw = self.gateway({"private": store})
        self.assertEqual(self.ids(self.core(gw)), ["o1", "o2", "o3"])

    def test_the_standing_path_calls_the_one_comparison_the_stage_uses(self):
        gw = self.gateway()
        with mock.patch("feiyu_memgate.core.stages.record_visible", return_value=False) as shared:
            reply = self.core(gw)
        self.assertEqual(reply.body, {"day": DAY, "core": []})
        shared.assert_called_once()
        fields, asked = shared.call_args.args
        self.assertEqual((fields.get("kind"), asked), ("identity", "owner"))
        # and when it says yes the record is there
        gw.standing.state.save_selection(gw.standing._key(["private"]), "1999-01-01", [], 0)  # force a new selection next time
        with mock.patch("feiyu_memgate.core.stages.record_visible", return_value=True):
            self.assertEqual(self.ids(self.core(gw)), ["i1"])

    def test_the_comparison_is_asked_with_the_reach_of_the_client(self):
        gw = self.gateway()
        with mock.patch("feiyu_memgate.core.stages.record_visible", return_value=True) as shared:
            self.core(gw)
        self.assertEqual(shared.call_args.args[1], gw.clients["owner"].reach)

    def test_every_returned_item_is_checked_one_by_one(self):
        gw = self.gateway()
        self.mark(gw, [{"source": "private", "id": "e1", "mark": "add"}])
        answers = iter([True, False])
        with mock.patch("feiyu_memgate.core.stages.record_visible", side_effect=lambda f, a: next(answers)):
            reply = self.core(gw)
        self.assertEqual(self.ids(reply), ["e1"])  # e1 came first and was visible, i1 was not


class RedactionTests(Case):
    SECRET = "SYNTHETICSECRET0123456789"
    TEXT = "IDENT-OWNER the wifi password: %s for the flat" % SECRET

    def store(self):
        return self.sqlite(records={"i1": (self.TEXT, "2025-05-05", {"kind": "identity"})})

    def test_a_core_memory_the_private_redactor_masks_comes_back_masked(self):
        masked = redact_module.redact(self.TEXT)
        self.assertNotIn(self.SECRET, masked)  # the premise: this text is one the redactor changes
        reply = self.core(self.gateway({"private": self.store()}))
        self.assertEqual(reply.body["core"][0]["text"], masked)
        self.assertNotIn(self.SECRET, json.dumps(reply.body))

    def test_the_text_goes_through_the_redactor_of_the_client(self):
        seen = []

        def redactor(text):
            seen.append(text)
            return "[" + text.upper() + "]"

        gw = self.gateway({"private": self.store()}, redactors={"private": redactor})
        self.assertEqual(self.core(gw).body["core"][0]["text"], "[" + self.TEXT.upper() + "]")
        self.assertEqual(seen, [self.TEXT])

    def test_an_item_that_is_empty_after_redaction_is_left_out(self):
        gw = self.gateway(redactors={"private": lambda text: "  " if "IDENT-OWNER" in text else text})
        self.assertEqual(self.core(gw).body, {"day": DAY, "core": []})

    def test_a_redactor_that_fails_shows_nothing(self):
        def broken(text):
            raise RuntimeError(text)

        gw = self.gateway(redactors={"private": broken})
        reply = self.core(gw)
        self.assertEqual((reply.status, reply.body), (200, {"day": DAY, "core": []}))
        self.assertNoText(self.lines)


# ---------------------------------------------------------------- scans that fail

class StaleTests(Case):
    def test_a_scan_that_fails_with_nothing_stored_is_an_empty_stale_answer(self):
        gw = self.gateway({"private": Fake(rows(), broken=True)})
        reply = self.core(gw)
        self.assertEqual((reply.status, reply.body), (200, {"day": DAY, "core": [], "stale": True}))
        self.assertEqual(reply.note, "core=0 stale")

    def test_a_scan_that_fails_on_a_new_day_gives_the_old_selection_marked_stale(self):
        store = self.sqlite(cls=Flaky)
        gw = self.gateway({"private": store})
        self.assertEqual(self.core(gw).body, {"day": DAY, "core": [ITEM_I1]})
        store.broken = True
        self.wall.now += 86400
        reply = self.core(gw)
        self.assertEqual((reply.status, reply.body), (200, {"day": DAY, "core": [ITEM_I1], "stale": True}))
        self.assertEqual(reply.note, "core=1 stale")
        # the old selection stays stored: once the store is back, the new day is made
        store.broken = False
        self.assertEqual(self.core(gw).body, {"day": NEXT_DAY, "core": [ITEM_I1]})

    def test_a_scan_that_hangs_runs_out_of_the_deadline_and_is_stale(self):
        release = threading.Event()

        class Hung(Fake):
            def records(self):
                release.wait(5)
                return iter([])

        now = [1000.0]

        def clock():
            now[0] += 10.0  # every look at the clock costs ten seconds: the 5 s deadline has passed at once
            return now[0]

        gw = self.gateway({"private": Hung(rows())}, clock=clock)
        self.addCleanup(release.set)
        reply = self.core(gw)
        self.assertEqual((reply.status, reply.body), (200, {"day": DAY, "core": [], "stale": True}))

    def test_a_record_that_cannot_be_read_is_skipped(self):
        store = Fake(rows({"i1": ("IDENT-ONE first", "2025-01-01", {"kind": "identity"}),
                           "i2": ("IDENT-TWO second", "2025-01-02", {"kind": "identity"})}))
        real = store.record

        def record(ref):
            if ref == "i1":
                raise RuntimeError("boom")
            return real(ref)

        store.record = record
        self.assertEqual(self.ids(self.core(self.gateway({"private": store}))), ["i2"])

    def test_a_record_call_that_returns_none_is_skipped(self):
        store = Fake(rows())
        store.record = lambda ref: None
        self.assertEqual(self.core(self.gateway({"private": store})).body, {"day": DAY, "core": []})

    def test_a_failure_logs_no_memory_text(self):
        gw = self.gateway({"private": Fake(rows(), broken=True)})
        self.core(gw)
        self.assertNoText(self.lines)


# ---------------------------------------------------------------- marks

class MarkTests(Case):
    ADD_E1 = {"source": "private", "id": "e1", "mark": "add"}

    def test_add_brings_a_memory_that_is_not_an_identity_one_in_first(self):
        gw = self.gateway()
        reply = self.mark(gw, [self.ADD_E1])
        self.assertEqual((reply.status, reply.body, reply.note), (200, {"status": "ok", "changed": 1}, "changed=1"))
        self.assertEqual(self.core(gw).body, {"day": DAY, "core": [ITEM_E1, ITEM_I1]})

    def test_remove_takes_an_identity_memory_out(self):
        gw = self.gateway()
        self.mark(gw, [{"source": "private", "id": "i1", "mark": "remove"}])
        self.assertEqual(self.core(gw).body, {"day": DAY, "core": []})

    def test_none_restores(self):
        gw = self.gateway()
        self.mark(gw, [{"source": "private", "id": "i1", "mark": "remove"}])
        reply = self.mark(gw, [{"source": "private", "id": "i1", "mark": "none"}])
        self.assertEqual(reply.body, {"status": "ok", "changed": 1})
        self.assertEqual(self.core(gw).body, {"day": DAY, "core": [ITEM_I1]})
        self.assertEqual(self.marks(gw), [])

    def test_the_same_mark_again_changes_nothing(self):
        gw = self.gateway()
        self.mark(gw, [self.ADD_E1])
        self.assertEqual(self.mark(gw, [self.ADD_E1]).body, {"status": "ok", "changed": 0})

    def test_several_entries_at_once(self):
        gw = self.gateway()
        reply = self.mark(gw, [self.ADD_E1, {"source": "private", "id": "i1", "mark": "remove"}])
        self.assertEqual(reply.body, {"status": "ok", "changed": 2})
        self.assertEqual(self.marks(gw), [("private", "e1", "add"), ("private", "i1", "remove")])

    def test_an_unknown_id_is_404_and_nothing_is_written(self):
        gw = self.gateway()
        reply = self.mark(gw, [self.ADD_E1, {"source": "private", "id": "nope", "mark": "add"}])
        self.assertEqual((reply.status, reply.body["code"]), (404, "unknown_memory"))
        self.assertEqual(self.marks(gw), [])
        self.assertEqual(gw.standing.state.marks_gen(), 0)

    def test_an_id_that_exists_only_in_another_store_is_unknown_here(self):
        other = self.sqlite("other", {"z1": ("EVENT-Z elsewhere", "2026-01-01", {"kind": "event"})})
        gw = self.gateway({"private": self.sqlite(), "other": other},
                          {"owner": owner_policy(recall=("private", "other"))})
        reply = self.mark(gw, [{"source": "private", "id": "z1", "mark": "add"}])
        self.assertEqual((reply.status, reply.body["code"]), (404, "unknown_memory"))

    def test_a_source_outside_the_stores_that_take_part_is_403_and_nothing_is_written(self):
        wide = Fake(rows({"w1": ("EVENT-W a public one", "2024-01-01", {"kind": "event"})}))
        gw = self.gateway({"private": self.sqlite(), "wide": wide, "hidden": Fake(rows())},
                          {"owner": owner_policy(recall=("private", "wide"))}, audiences={"wide": "public"})
        for source in ("wide", "hidden", "nowhere", "@tenant"):
            with self.subTest(source=source):
                reply = self.mark(gw, [self.ADD_E1, {"source": source, "id": "w1", "mark": "add"}])
                self.assertEqual((reply.status, reply.body), (403, {"error": "forbidden", "code": "forbidden"}))
        self.assertEqual(self.marks(gw), [])

    def test_a_non_owner_speaker_is_403_and_changes_nothing(self):
        gw = self.gateway()
        for speaker in (BOB, STRANGER, None):
            with self.subTest(speaker=speaker):
                reply = self.mark(gw, [self.ADD_E1], speaker)
                self.assertEqual((reply.status, reply.body), (403, {"error": "forbidden", "code": "forbidden"}))
        self.assertEqual(self.marks(gw), [])
        self.assertEqual(gw.standing.state.marks_gen(), 0)

    def test_the_owners_other_account_may_mark(self):
        gw = self.gateway()
        self.assertEqual(self.mark(gw, [self.ADD_E1], OWNER_ALSO).status, 200)

    def test_a_bad_speaker_is_400_and_a_platform_that_is_not_listed_403(self):
        gw = self.gateway(clients={"owner": owner_policy(platforms=("qq",))})
        self.assertEqual(self.mark(gw, [self.ADD_E1], "not an account").body["code"], "bad_speaker")
        self.assertEqual(self.mark(gw, [self.ADD_E1], OWNER_ALSO).status, 403)

    def test_an_entry_that_breaks_the_rules_is_400(self):
        gw = self.gateway()
        good = self.ADD_E1
        bad_lists = [None, "x", {}, [], [good] * 21, ["x"], [{"source": "private"}], [{"id": "e1", "mark": "add"}],
                     [{"source": "private", "id": "e1"}], [dict(good, mark="bogus")], [dict(good, mark=None)],
                     [dict(good, mark=1)], [dict(good, id="")], [dict(good, id=5)], [dict(good, source="")],
                     [dict(good, source="s" * 129)], [dict(good, id="i" * 513)]]
        for entries in bad_lists:
            with self.subTest(entries=str(entries)[:60]):
                reply = self.mark(gw, entries)
                self.assertEqual((reply.status, reply.body["code"]), (400, "bad_set"))
        self.assertEqual(self.marks(gw), [])

    def test_twenty_entries_are_allowed_and_the_limits_are_those_of_used(self):
        gw = self.gateway()
        entries = [dict(self.ADD_E1)] * 20
        self.assertEqual(self.mark(gw, entries).status, 200)
        self.assertEqual(gateway_app.MAX_USED, 20)
        self.assertEqual((gateway_app.MAX_USED_SOURCE_CHARS, gateway_app.MAX_USED_ID_CHARS), (128, 512))

    def test_extra_keys_of_an_entry_are_ignored(self):
        gw = self.gateway()
        self.assertEqual(self.mark(gw, [dict(self.ADD_E1, text="x", score=1.0)]).status, 200)

    def test_a_mark_whose_memory_is_gone_can_still_be_cleared(self):
        store = self.sqlite()
        gw = self.gateway({"private": store})
        self.mark(gw, [self.ADD_E1])
        store.delete("e1")
        reply = self.mark(gw, [{"source": "private", "id": "e1", "mark": "none"}])
        self.assertEqual((reply.status, reply.body), (200, {"status": "ok", "changed": 1}))
        # but a made-up id with no mark is still unknown
        reply = self.mark(gw, [{"source": "private", "id": "ghost", "mark": "none"}])
        self.assertEqual((reply.status, reply.body["code"]), (404, "unknown_memory"))

    def test_a_marks_log_note_has_a_count_and_no_id_or_text(self):
        gw = self.gateway()
        reply = self.mark(gw, [self.ADD_E1])
        self.assertNotIn("e1", reply.note)
        self.assertNoText(reply.note, self.lines)

    def test_the_marks_are_the_one_state_the_command_line_writes_too(self):
        gw = self.gateway()
        gw.standing.mark([("private", "e1", "add")])  # what `feiyu-memgate core add` does
        self.assertEqual(self.ids(self.core(gw)), ["e1", "i1"])

    def test_a_scan_that_fails_still_lets_marks_be_set(self):
        gw = self.gateway({"private": Fake(rows(), broken=True)})
        self.assertEqual(self.mark(gw, [self.ADD_E1]).status, 200)


# ---------------------------------------------------------------- the management view (`detail`)

# ref -> (text, date, fields); a and b are 30 characters each, i1 is 39
DETAIL_RECORDS = {
    "a": ("ALPHA".ljust(30, "."), "2026-01-01", {"kind": "event"}),
    "b": ("BRAVO".ljust(30, "."), "2026-01-02", {"kind": "event"}),
    "i1": RECORDS["i1"],
}
ITEM_A = {"id": "a", "source": "private", "text": DETAIL_RECORDS["a"][0], "date": "2026-01-01"}
ITEM_B = {"id": "b", "source": "private", "text": DETAIL_RECORDS["b"][0], "date": "2026-01-02"}


class DetailTests(Case):
    ADD = [{"source": "private", "id": "a", "mark": "add"}, {"source": "private", "id": "b", "mark": "add"}]

    def detail(self, gw, speaker=OWNER, **body):
        return self.core(gw, speaker, detail=True, **body)

    def small(self, records=DETAIL_RECORDS, budget=40, **options):
        """A gateway whose budget takes `a` but not `a` and `b`."""
        store = options.pop("store", None) or self.sqlite(records=records)
        gw = self.gateway({"private": store}, standing=self.service(budget=budget), **options)
        return gw, store

    def test_absent_and_false_give_the_same_body_as_before(self):
        gw = self.gateway()
        plain = self.core(gw)
        self.assertEqual((plain.status, plain.body, plain.note), (200, {"day": DAY, "core": [ITEM_I1]}, "core=1"))
        for body in ({"detail": False}, {"detail": False, "context": {"chat": "c1"}}):
            with self.subTest(body=body):
                reply = self.core(gw, **body)
                self.assertEqual((reply.status, reply.body, reply.note), (plain.status, plain.body, plain.note))
                self.assertEqual(list(reply.body), ["day", "core"])

    def test_anything_but_a_boolean_is_400_bad_detail(self):
        gw = self.gateway()
        for value in (1, 0, "true", "", None, [], {}, 1.0, ["x"]):
            with self.subTest(value=value):
                reply = self.core(gw, detail=value)
                self.assertEqual((reply.status, reply.body), (400, {"error": "bad detail", "code": "bad_detail"}))

    def test_the_answer_lists_core_left_out_and_removed(self):
        gw, _ = self.small()
        self.mark(gw, self.ADD + [{"source": "private", "id": "i1", "mark": "remove"}])
        reply = self.detail(gw)
        self.assertEqual((reply.status, reply.body), (200, {
            "day": DAY,
            "core": [dict(ITEM_A, how="added")],
            "left_out": [ITEM_B],
            "removed": [{"id": "i1", "source": "private", "text": RECORDS["i1"][0], "date": "2025-05-05"}],
            "characters": 30, "budget": 40, "rule": "identity"}))

    def test_the_answer_names_the_rule_that_is_set(self):
        for rule in ("identity", "none"):
            with self.subTest(rule=rule):
                gw = self.gateway(standing=self.service(rule=rule))
                self.assertEqual(self.detail(gw).body["rule"], rule)

    def test_with_the_rule_off_an_identity_memory_is_not_in_the_core_but_an_added_one_is(self):
        gw = self.gateway(standing=self.service(rule="none"))
        self.assertEqual(self.ids(self.core(gw)), [])
        self.assertEqual(self.detail(gw).body["core"], [])
        self.mark(gw, [{"source": "private", "id": "e1", "mark": "add"}])
        self.assertEqual(self.ids(self.core(gw)), ["e1"])
        self.assertEqual(self.detail(gw).body["core"], [dict(ITEM_E1, how="added")])

    def test_a_memory_the_rule_picked_is_how_rule_and_an_added_one_how_added(self):
        gw = self.gateway()
        self.mark(gw, [{"source": "private", "id": "e1", "mark": "add"}])
        core = self.detail(gw).body["core"]
        self.assertEqual(core, [dict(ITEM_E1, how="added"), dict(ITEM_I1, how="rule")])

    def test_characters_is_the_length_of_the_stored_texts_of_core(self):
        gw = self.gateway()
        self.mark(gw, [{"source": "private", "id": "e1", "mark": "add"}])
        self.assertEqual(self.detail(gw).body["characters"], len(RECORDS["e1"][0]) + len(RECORDS["i1"][0]))
        masked = self.gateway(redactors={"private": lambda text: "x"})  # the redacted text is shorter
        self.assertEqual(self.detail(masked).body["characters"], len(RECORDS["i1"][0]))

    def test_budget_is_the_budget_of_the_service(self):
        gw = self.gateway(standing=self.service(budget=123))
        self.assertEqual(self.detail(gw).body["budget"], 123)

    def test_nothing_marked_gives_empty_lists(self):
        gw = self.gateway({"private": self.sqlite(records={"e1": RECORDS["e1"]})})
        self.assertEqual(self.detail(gw).body, {"day": DAY, "core": [], "left_out": [], "removed": [],
                                                "characters": 0, "budget": 800, "rule": "identity"})

    def test_an_item_without_a_date_has_no_date_key(self):
        store = Fake(rows({"i1": ("IDENT no date", None, {"kind": "identity"})}))
        body = self.detail(self.gateway({"private": store})).body
        self.assertEqual(body["core"], [{"id": "i1", "source": "private", "text": "IDENT no date", "how": "rule"}])

    def test_a_removed_memory_that_is_gone_has_no_text_and_no_date(self):
        store = self.sqlite()
        gw = self.gateway({"private": store})
        self.mark(gw, [{"source": "private", "id": "e1", "mark": "remove"}])
        self.assertTrue(store.delete("e1"))
        reply = self.detail(gw)
        self.assertEqual(reply.status, 200)
        self.assertEqual(reply.body["removed"], [{"id": "e1", "source": "private"}])
        self.assertEqual(self.ids(reply), ["i1"])

    def test_a_mark_on_a_store_that_no_longer_takes_part_is_not_listed(self):
        gw = self.gateway()
        gw.standing.mark([("elsewhere", "x", "remove")])
        self.assertEqual(self.detail(gw).body["removed"], [])

    def test_the_selection_saved_by_detail_is_what_the_next_plain_call_returns(self):
        store = Fake(rows())
        gw = self.gateway({"private": store})
        self.mark(gw, [{"source": "private", "id": "e1", "mark": "add"}])
        shown = self.detail(gw)
        self.assertEqual(store.reads, 1)
        plain = self.core(gw)
        self.assertEqual(store.reads, 1)  # no new listing: the saved selection was used
        self.assertEqual(plain.body["core"], [{k: v for k, v in item.items() if k != "how"}
                                              for item in shown.body["core"]])
        self.assertEqual(plain.body["day"], shown.body["day"])

    def test_detail_chooses_again_even_when_a_selection_of_the_day_is_cached(self):
        store = self.sqlite()
        gw = self.gateway({"private": store})
        self.assertEqual(self.ids(self.core(gw)), ["i1"])
        store.put("IDENT-NEW the owner has a cat", ref="i3", date="2025-07-07", fields={"kind": "identity"})
        self.assertEqual(self.ids(self.detail(gw)), ["i1", "i3"])
        self.assertEqual(self.ids(self.core(gw)), ["i1", "i3"])

    def test_an_unreadable_store_is_503_and_there_is_no_stale_answer(self):
        store = self.sqlite(cls=Flaky)
        gw = self.gateway({"private": store})
        self.assertEqual(self.ids(self.core(gw)), ["i1"])
        store.broken = True
        self.wall.now += 86400
        self.assertEqual(self.core(gw).body.get("stale"), True)  # the plain answer would be the old one
        reply = self.detail(gw)
        self.assertEqual((reply.status, reply.body), (503, {"error": "unavailable", "code": "unavailable"}))

    def test_a_store_that_never_listed_is_503_too(self):
        reply = self.detail(self.gateway({"private": Fake(rows(), broken=True)}))
        self.assertEqual((reply.status, reply.body["code"]), (503, "unavailable"))

    def test_detail_without_standing_edit_is_403_in_the_handler_and_admit_still_passes(self):
        clients = {"owner": owner_policy(standing_edit=False)}
        gw = self.gateway(clients=clients)
        self.assertIsNone(gw.admit("owner", "standing"))
        for speaker in (OWNER, BOB):
            reply = self.detail(gw, speaker)
            self.assertEqual((reply.status, reply.body), (403, {"error": "forbidden", "code": "forbidden"}))
        self.assertEqual(self.core(gw).status, 200)  # the plain answer still works for this client

    def test_detail_without_standing_edit_does_not_touch_the_stores_or_the_selection(self):
        store = Fake(rows())
        gw = self.gateway({"private": store}, clients={"owner": owner_policy(standing_edit=False)})
        self.detail(gw)
        self.assertEqual(store.reads, 0)
        self.assertIsNone(gw.standing.state.selection(gw.standing._key(["private"])))

    def test_a_speaker_who_is_not_the_owner_is_403_not_an_empty_answer(self):
        store = Fake(rows())
        gw = self.gateway({"private": store})
        for speaker in (BOB, STRANGER, None):
            with self.subTest(speaker=speaker):
                reply = self.detail(gw, speaker)
                self.assertEqual((reply.status, reply.body), (403, {"error": "forbidden", "code": "forbidden"}))
        self.assertEqual(store.reads, 0)
        self.assertIsNone(gw.standing.state.selection(gw.standing._key(["private"])))

    def test_the_owners_other_account_may_ask(self):
        gw = self.gateway()
        self.assertEqual(self.detail(gw, OWNER_ALSO).status, 200)

    def test_a_bad_speaker_and_a_bad_context_are_refused_as_before(self):
        gw = self.gateway()
        self.assertEqual(self.detail(gw, "x" * 65).status, 400)
        self.assertEqual(self.detail(gw, context="x").body["code"], "bad_context")

    def test_a_gateway_without_a_standing_service_is_403(self):
        gw = self.gateway(standing=None, identity=None, clients={"owner": ClientPolicy("owner", recall=("private",))})
        self.assertEqual(self.detail(gw).status, 403)

    def test_every_text_is_redacted_in_all_three_lists(self):
        gw, _ = self.small(redactors={"private": lambda text: "[" + text[:5] + "]"})
        self.mark(gw, self.ADD + [{"source": "private", "id": "i1", "mark": "remove"}])
        body = self.detail(gw).body
        self.assertEqual([item["text"] for item in body["core"]], ["[ALPHA]"])
        self.assertEqual([item["text"] for item in body["left_out"]], ["[BRAVO]"])
        self.assertEqual([item["text"] for item in body["removed"]], ["[IDENT]"])
        self.assertNotIn("Hangzhou", json.dumps(body))

    def test_an_item_the_redactor_fails_on_or_empties_is_left_out_of_core_and_left_out(self):
        def redactor(text):
            if text.startswith("ALPHA"):
                raise RuntimeError(text)
            return "  " if text.startswith("BRAVO") else text

        gw, _ = self.small(redactors={"private": redactor})
        self.mark(gw, self.ADD)
        body = self.detail(gw).body
        self.assertEqual((body["core"], body["left_out"]), ([], []))

    def test_an_item_the_record_audience_hides_is_left_out_of_core_and_left_out(self):
        gw, _ = self.small()
        self.mark(gw, self.ADD)
        with mock.patch("feiyu_memgate.core.stages.record_visible", return_value=False) as shared:
            body = self.detail(gw).body
        self.assertEqual((body["core"], body["left_out"]), ([], []))
        self.assertEqual(shared.call_args.args[1], gw.clients["owner"].reach)

    def test_an_item_that_cannot_be_read_is_left_out(self):
        store = self.sqlite(records=DETAIL_RECORDS)
        gw, _ = self.small(store=store)
        self.mark(gw, self.ADD)
        real = store.record

        def record(ref):
            if ref in ("a", "b"):
                raise RuntimeError("boom")
            return real(ref)

        with mock.patch.object(store, "record", side_effect=record):
            body = self.detail(gw).body
        self.assertEqual((body["core"], body["left_out"]), ([], []))

    def test_the_log_note_has_counts_only(self):
        gw, _ = self.small()
        self.mark(gw, self.ADD)
        reply = self.detail(gw)
        self.assertEqual(reply.note, "core=1 left_out=1 removed=0")
        self.assertNoText(reply.note)

    def test_the_state_file_still_holds_refs_and_never_memory_text(self):
        gw, _ = self.small()
        self.mark(gw, self.ADD)
        self.detail(gw)
        dump = " ".join(str(row) for table_name in ("marks", "selection", "info")
                        for row in gw.standing.state._db.execute("SELECT * FROM %s" % table_name))
        self.assertNotIn(DETAIL_RECORDS["a"][0], dump)
        self.assertNotIn("Hangzhou", dump)

    def test_a_tenant_bound_request_follows_the_same_rules(self):
        gw = self.gateway(clients={"owner": owner_policy(recall=("private", "@tenant"), tenants="groups")},
                          tenants={"groups": Tenants(self.sqlite("tenant", {}))})
        self.assertEqual(self.detail(gw, tenant_id="g1").status, 200)
        self.assertEqual(self.detail(gw).status, 400)  # a tenant client needs its tenant id, as for the plain call


# ---------------------------------------------------------------- over HTTP

class HttpTests(Case, Http):
    def setUp(self):
        super().setUp()
        self.gw = self.gateway(clients={"owner": owner_policy(),
                                        "reader": ClientPolicy("reader", recall=("private",), platforms=("qq",))})
        self.serve(self.gw)
        self.reader = ("tok-reader-").ljust(40, "0")

    def post(self, path, body, token=TOKEN):
        status, text = self.send("POST", path, body, token)
        return status, json.loads(text)

    def logged(self, pattern):
        """True once an access line matches `pattern`. The server writes the line after the answer has gone
        out, so the line of the call that just returned may not be there yet."""
        return wait_until(lambda: any(re.search(pattern, line) for line in list(self.lines)))

    def test_the_owner_gets_the_core(self):
        status, body = self.post("/v1/standing", {"speaker": OWNER})
        self.assertEqual((status, body), (200, {"day": DAY, "core": [ITEM_I1]}))

    def test_the_text_is_sent_as_it_is_not_as_escapes(self):
        gw = self.gateway({"private": Fake(rows({"i1": ("IDENT 住在杭州", "2025-01-01", {"kind": "identity"})}))})
        self.serve(gw)
        status, text = self.send("POST", "/v1/standing", {"speaker": OWNER})
        self.assertIn("住在杭州", text)

    def test_the_plain_answer_is_the_same_bytes_with_detail_absent_or_false(self):
        expected = json.dumps({"day": DAY, "core": [ITEM_I1]}, ensure_ascii=False)
        self.assertEqual(self.send("POST", "/v1/standing", {"speaker": OWNER})[1], expected)
        self.assertEqual(self.send("POST", "/v1/standing", {"speaker": OWNER, "detail": False})[1], expected)

    def test_detail_over_http(self):
        status, body = self.post("/v1/standing", {"speaker": OWNER, "detail": True})
        self.assertEqual((status, body), (200, {"day": DAY, "core": [dict(ITEM_I1, how="rule")], "left_out": [],
                                                "removed": [], "characters": len(RECORDS["i1"][0]),
                                                "budget": 800, "rule": "identity"}))
        self.assertEqual(self.post("/v1/standing", {"speaker": OWNER, "detail": "yes"})[1]["code"], "bad_detail")
        self.assertEqual(self.post("/v1/standing", {"speaker": BOB, "detail": True})[0], 403)
        self.assertEqual(self.post("/v1/standing", {"detail": True})[0], 403)
        self.assertEqual(self.post("/v1/standing", {"speaker": OWNER, "detail": True}, self.reader)[0], 403)

    def test_detail_needs_standing_edit_over_http(self):
        gw = self.gateway(clients={"viewer": ClientPolicy("viewer", recall=("private",), platforms=("qq",),
                                                          standing=True)})
        self.serve(gw)
        token = "tok-viewer-".ljust(40, "0")
        self.assertEqual(self.post("/v1/standing", {"speaker": OWNER}, token)[0], 200)
        self.assertEqual(self.post("/v1/standing", {"speaker": OWNER, "detail": True}, token),
                         (403, {"error": "forbidden", "code": "forbidden"}))

    def test_detail_over_http_is_503_when_a_store_cannot_be_listed(self):
        gw = self.gateway({"private": Fake(rows(), broken=True)})
        self.serve(gw)
        self.assertEqual(self.post("/v1/standing", {"speaker": OWNER, "detail": True}),
                         (503, {"error": "unavailable", "code": "unavailable"}))

    def test_the_access_log_of_detail_has_counts_and_no_memory_text(self):
        self.post("/v1/standing", {"speaker": OWNER, "detail": True})
        self.assertTrue(self.logged(r"POST /v1/standing 200 client=owner \d+ms core=1 left_out=0 removed=0$"),
                        self.lines)
        self.assertNoText(self.lines)

    def test_a_non_owner_gets_an_empty_core(self):
        for speaker in (BOB, STRANGER):
            self.assertEqual(self.post("/v1/standing", {"speaker": speaker}), (200, {"day": DAY, "core": []}))
        self.assertEqual(self.post("/v1/standing", {}), (200, {"day": DAY, "core": []}))

    def test_a_client_that_can_only_recall_cannot_reach_either_route(self):
        for path, body in (("/v1/standing", {"speaker": OWNER}),
                           ("/v1/standing/core", {"speaker": OWNER, "set": [
                               {"source": "private", "id": "e1", "mark": "add"}]})):
            with self.subTest(path=path):
                self.assertEqual(self.post(path, body, self.reader), (403, {"error": "forbidden", "code": "forbidden"}))
        self.assertEqual(self.marks(self.gw), [])
        self.assertEqual(self.post("/v1/recall", {"query": "dinner", "speaker": OWNER}, self.reader)[0], 200)

    def test_a_client_with_standing_but_not_standing_edit_cannot_mark(self):
        gw = self.gateway(clients={"viewer": ClientPolicy("viewer", recall=("private",), platforms=("qq",),
                                                          standing=True)})
        self.serve(gw)
        token = "tok-viewer-".ljust(40, "0")
        self.assertEqual(self.post("/v1/standing", {"speaker": OWNER}, token)[0], 200)
        self.assertEqual(self.post("/v1/standing/core", {"speaker": OWNER, "set": [
            {"source": "private", "id": "e1", "mark": "add"}]}, token)[0], 403)
        self.assertEqual(self.marks(gw), [])

    def test_marks_over_http(self):
        status, body = self.post("/v1/standing/core", {"speaker": OWNER, "set": [
            {"source": "private", "id": "e1", "mark": "add"}]})
        self.assertEqual((status, body), (200, {"status": "ok", "changed": 1}))
        self.assertEqual(self.post("/v1/standing", {"speaker": OWNER})[1]["core"], [ITEM_E1, ITEM_I1])
        status, body = self.post("/v1/standing/core", {"speaker": OWNER, "set": [
            {"source": "private", "id": "nope", "mark": "add"}]})
        self.assertEqual((status, body["code"]), (404, "unknown_memory"))
        status, body = self.post("/v1/standing/core", {"speaker": BOB, "set": [
            {"source": "private", "id": "e1", "mark": "remove"}]})
        self.assertEqual((status, body["code"]), (403, "forbidden"))

    def test_the_routes_take_post_only_and_need_a_token(self):
        for path in ("/v1/standing", "/v1/standing/core"):
            with self.subTest(path=path):
                self.assertEqual(self.send("GET", path)[0], 405)
                self.assertEqual(self.send("POST", path, {"speaker": OWNER}, None)[0], 401)
                self.assertEqual(self.send("POST", path, {"speaker": OWNER}, "wrong")[0], 401)
        self.assertEqual(self.send("POST", "/v1/standing/other", {})[0], 404)

    def test_a_body_that_is_not_json_is_a_bad_request(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("POST", "/v1/standing", body=b"[1]", headers={"Authorization": "Bearer " + TOKEN})
            self.assertEqual(conn.getresponse().status, 400)
        finally:
            conn.close()

    def test_the_access_log_holds_counts_and_no_memory_text(self):
        self.post("/v1/standing", {"speaker": OWNER})
        self.post("/v1/standing/core", {"speaker": OWNER, "set": [{"source": "private", "id": "e1", "mark": "add"}]})
        self.assertTrue(self.logged(r"POST /v1/standing 200 client=owner \d+ms core=1$"), self.lines)
        self.assertTrue(self.logged(r"POST /v1/standing/core 200 client=owner \d+ms changed=1$"), self.lines)
        self.assertNoText(self.lines)
        for line in self.lines:
            self.assertNotIn(OWNER, line)

    def test_the_deep_health_answer_is_unchanged(self):
        status, text = self.send("GET", "/healthz?deep=1", None, None)
        self.assertEqual(status, 200)
        self.assertEqual(sorted(json.loads(text)), ["recall_busy_1h", "recall_failed_1h", "status", "stores",
                                                    "writes_24h"])


# ---------------------------------------------------------------- without a [standing] section

GOLDEN = [
    ("/v1/recall", {"query": "oolong tea"},
     '{"results": [{"id": "m1", "source": "s", "text": "the user likes oolong tea", "score": 1.0, '
     '"date": "2026-01-01"}], "more": 0, "failed": 0, "busy": 0}'),
    ("/v1/used", {"used": [{"source": "s", "id": "m1"}]}, '{"status": "ok", "recorded": 0}'),
    ("/v1/explain", {"query": "oolong tea"},
     '{"results": [{"id": "m1", "source": "s", "text": "the user likes oolong tea", "score": 1.0, '
     '"date": "2026-01-01"}], "more": 0, "failed": 0, "busy": 0, "stages": ["min_score", '
     '"relative_score", "newer_first", "linked", "superseded", "record_audience", "fill_text", "drop_oversize", "redact", "dedupe", '
     '"budget"], "candidates": [{"source": "s", "id": "m1", "found": 1.0, "score": 1.0, "outcome": "delivered", '
     '"stage": null, "added_by": null, "text": "the user likes oolong tea", "date": "2026-01-01", '
     '"fields": {"audience": "owner", "kind": "preference"}}]}'),
    ("/v1/recall", {"query": ""}, '{"error": "bad query", "code": "bad_query"}'),
    ("/v1/used", {"used": "x"}, '{"error": "bad used", "code": "bad_used"}'),
]


class WithoutStandingTests(Case, Http):
    """No [standing] section and no client with `standing`: the gateway answers as it did before core memory.
    GOLDEN holds the bodies the gateway of the commit before core memory gave for this exact exchange (the explained
    recall's list of stages has since gained the first default stage, `superseded`: nothing else differs)."""

    def setUp(self):
        super().setUp()
        store = self.sqlite("s", {"m1": ("the user likes oolong tea", "2026-01-01", {"kind": "preference"}),
                                  "m2": ("the user lives in a small town", "2025-05-05", {"kind": "identity"})})
        clients = {"owner": ClientPolicy("owner", recall=("s",), write="s", explain=True, daily_writes=50),
                   "other": ClientPolicy("other", recall=("s",))}
        self.gw = Gateway({"s": store}, clients, {"owner": TOKEN, "other": READER_TOKEN}, log=self.lines.append)
        self.addCleanup(self.gw.close)
        self.serve(self.gw)

    def test_the_exchange_gives_the_same_bytes_as_before(self):
        for path, body, expected in GOLDEN:
            with self.subTest(path=path, body=body):
                self.assertEqual(self.send("POST", path, body)[1], expected)
        status, text = self.send("POST", "/v1/remember", {"messages": [{"role": "user", "content": "likes jasmine"}]})
        self.assertEqual(status, 200)
        self.assertRegex(text, r'^\{"status": "ok", "receipt": "w-[0-9a-f]{32}"\}$')

    def test_both_routes_answer_403_for_every_client(self):
        self.assertIsNone(self.gw.standing)
        for token in (TOKEN, READER_TOKEN):
            for path in ("/v1/standing", "/v1/standing/core"):
                with self.subTest(path=path, token=token[:10]):
                    self.assertEqual(self.send("POST", path, {"speaker": OWNER, "set": []}, token),
                                     (403, '{"error": "forbidden", "code": "forbidden"}'))

    def test_the_handlers_refuse_too_without_admit(self):
        self.assertEqual(self.gw.read_core("owner", {"speaker": OWNER}).status, 403)
        self.assertEqual(self.gw.mark_core("owner", {"speaker": OWNER, "set": []}).status, 403)

    def test_the_routes_still_need_a_token(self):
        self.assertEqual(self.send("POST", "/v1/standing", {}, None)[0], 401)


# ---------------------------------------------------------------- the clients

class ClientTests(Case, Http):
    def setUp(self):
        super().setUp()
        self.gw = self.gateway(clients={"owner": owner_policy(),
                                        "reader": ClientPolicy("reader", recall=("private",), platforms=("qq",))})
        self.serve(self.gw)
        self.warnings = []

        class Log:
            def warning(inner, fmt, *args):
                self.warnings.append(fmt % args)

        self.http = MemoryClient(self.url, TOKEN, logger=Log())
        self.local = LocalClient(self.gw, "owner", logger=Log(), start=False)
        self.clients = {"http": self.http, "local": self.local}

    def each(self):
        for name, client in self.clients.items():
            with self.subTest(client=name):
                yield client

    def test_standing_returns_the_answer_as_a_dict(self):
        for client in self.each():
            self.assertEqual(client.standing(OWNER), {"day": DAY, "core": [ITEM_I1]})
            self.assertEqual(client.standing(BOB), {"day": DAY, "core": []})

    def test_standing_detail_returns_the_management_view(self):
        for client in self.each():
            answer = client.standing(OWNER, detail=True)
            self.assertEqual(answer, {"day": DAY, "core": [dict(ITEM_I1, how="rule")], "left_out": [], "removed": [],
                                      "characters": len(RECORDS["i1"][0]), "budget": 800,
                                      "rule": "identity"})
            self.assertEqual(client.standing(OWNER, detail=False), {"day": DAY, "core": [ITEM_I1]})
            self.assertEqual(client.standing(BOB, detail=True), {})  # 403 for anyone but the owner

    def test_standing_sends_detail_only_when_true_and_a_bad_one_is_not_sent(self):
        with mock.patch.object(self.http, "_post", return_value=({"day": DAY, "core": []}, "ok")) as post:
            self.http.standing(OWNER)
            self.http.standing(OWNER, detail=False)
            self.http.standing(OWNER, detail=True)
        self.assertEqual([call.args[1] for call in post.call_args_list],
                         [{"speaker": OWNER}, {"speaker": OWNER}, {"speaker": OWNER, "detail": True}])
        for client in self.each():
            with mock.patch.object(client, "_post") as post:
                self.assertEqual(client.standing(OWNER, detail="yes"), {})
            post.assert_not_called()

    def test_detail_keys_of_the_answer_are_kept_only_when_asked_and_well_formed(self):
        answer = {"day": DAY, "core": [ITEM_I1], "left_out": [ITEM_E1, "x"], "removed": [{"id": "i2"}, 5],
                  "characters": 5, "budget": 800}
        with mock.patch.object(self.http, "_post", return_value=(answer, "ok")):
            self.assertEqual(self.http.standing(OWNER), {"day": DAY, "core": [ITEM_I1]})
            self.assertEqual(self.http.standing(OWNER, detail=True),
                             {"day": DAY, "core": [ITEM_I1], "left_out": [ITEM_E1], "removed": [{"id": "i2"}],
                              "characters": 5, "budget": 800})
            self.assertEqual(self.http.standing(OWNER, detail=True)["day"], DAY)
        for rule in ("none", "identity"):
            with mock.patch.object(self.http, "_post", return_value=(dict(answer, rule=rule), "ok")):
                self.assertEqual(self.http.standing(OWNER, detail=True)["rule"], rule)
                self.assertNotIn("rule", self.http.standing(OWNER))
        for rule in ("all", None, 1, True):
            with mock.patch.object(self.http, "_post", return_value=(dict(answer, rule=rule), "ok")):
                self.assertNotIn("rule", self.http.standing(OWNER, detail=True))
        for bad in ({"characters": "5", "budget": True, "left_out": "x", "removed": None},):
            with mock.patch.object(self.http, "_post", return_value=(dict(answer, **bad), "ok")):
                self.assertEqual(self.http.standing(OWNER, detail=True), {"day": DAY, "core": [ITEM_I1]})

    def test_standing_sends_the_context_only_when_given(self):
        with mock.patch.object(self.http, "_post", return_value=({"day": DAY, "core": []}, "ok")) as post:
            self.http.standing(OWNER)
            self.http.standing(OWNER, {"chat": "c1"}, tenant_id="g1", timeout=2.0)
        first, second = post.call_args_list
        self.assertEqual((first.args[0], first.args[1], first.args[3], first.args[4]),
                         ("/v1/standing", {"speaker": OWNER}, "standing", None))
        self.assertEqual((second.args[0], second.args[1], second.args[3], second.args[4]),
                         ("/v1/standing", {"speaker": OWNER, "context": {"chat": "c1"}}, "standing", "g1"))

    def test_standing_gives_an_empty_dict_on_any_failure_and_never_raises(self):
        reader = MemoryClient(self.url, "tok-reader-".ljust(40, "0"))
        self.assertEqual(reader.standing(OWNER), {})  # 403
        self.assertEqual(MemoryClient("", "").standing(OWNER), {})
        self.assertEqual(MemoryClient("http://127.0.0.1:1", TOKEN).standing(OWNER), {})
        self.assertEqual(MemoryClient(self.url, "wrong-token").standing(OWNER), {})
        self.assertEqual(LocalClient(self.gw, "reader", start=False).standing(OWNER), {})
        self.assertEqual(LocalClient(None).standing(OWNER), {})

    def test_standing_does_not_send_what_the_gateway_would_refuse(self):
        for client in self.each():
            with mock.patch.object(client, "_post") as post:
                for speaker in (None, "", 5, "x" * 65):
                    self.assertEqual(client.standing(speaker), {})
                self.assertEqual(client.standing(OWNER, context="x"), {})
            post.assert_not_called()

    def test_a_malformed_answer_is_an_empty_dict(self):
        for answer in ({"day": DAY}, {"day": 5, "core": []}, {"day": DAY, "core": "x"}, {"core": []}):
            with self.subTest(answer=answer):
                with mock.patch.object(self.http, "_post", return_value=(answer, "ok")):
                    self.assertEqual(self.http.standing(OWNER), {})

    def test_the_items_of_the_answer_are_kept_as_dicts_only(self):
        answer = {"day": DAY, "core": [ITEM_I1, "x", 5, None], "stale": True}
        with mock.patch.object(self.http, "_post", return_value=(answer, "ok")):
            self.assertEqual(self.http.standing(OWNER), {"day": DAY, "core": [ITEM_I1], "stale": True})

    def test_mark_core_returns_how_many_changed(self):
        entries = [{"source": "private", "id": "e1", "mark": "add"}]
        for client in self.each():
            self.assertEqual(client.mark_core(OWNER, entries), 1)
            self.assertEqual(client.mark_core(OWNER, entries), 0)
            self.assertEqual(client.mark_core(OWNER, [{"source": "private", "id": "e1", "mark": "none"}]), 1)
        self.assertEqual(self.marks(self.gw), [])

    def test_mark_core_gives_none_on_any_failure_and_never_raises(self):
        entries = [{"source": "private", "id": "e1", "mark": "add"}]
        reader = MemoryClient(self.url, "tok-reader-".ljust(40, "0"))
        self.assertIsNone(reader.mark_core(OWNER, entries))
        self.assertIsNone(self.http.mark_core(BOB, entries))  # not the owner: 403
        self.assertIsNone(self.http.mark_core(OWNER, [{"source": "private", "id": "nope", "mark": "add"}]))
        self.assertIsNone(MemoryClient("", "").mark_core(OWNER, entries))
        self.assertIsNone(MemoryClient("http://127.0.0.1:1", TOKEN).mark_core(OWNER, entries))
        self.assertIsNone(self.local.mark_core(BOB, entries))
        self.assertIsNone(LocalClient(None).mark_core(OWNER, entries))
        self.assertEqual(self.marks(self.gw), [])

    def test_mark_core_does_not_send_a_list_the_gateway_would_refuse(self):
        good = {"source": "private", "id": "e1", "mark": "add"}
        bad = [None, "x", [], [good] * 21, ["x"], [{"source": "private", "id": "e1"}], [dict(good, mark="bogus")],
               [dict(good, id="")], [dict(good, source=5)], [{"id": "e1", "mark": "add"}]]
        for client in self.each():
            with mock.patch.object(client, "_post") as post:
                for entries in bad:
                    self.assertIsNone(client.mark_core(OWNER, entries), entries)
                for speaker in (None, "", 5, "x" * 65):
                    self.assertIsNone(client.mark_core(speaker, [good]))
            post.assert_not_called()
        self.assertTrue(self.warnings)

    def test_mark_core_sends_only_source_id_and_mark(self):
        with mock.patch.object(self.http, "_post", return_value=({"status": "ok", "changed": 2}, "ok")) as post:
            self.assertEqual(self.http.mark_core(OWNER, [{"source": "private", "id": "e1", "mark": "add", "text": "x"},
                                                         ({"source": "private", "id": "i1", "mark": "none"})]), 2)
        self.assertEqual(post.call_args.args[0], "/v1/standing/core")
        self.assertEqual(post.call_args.args[1], {"speaker": OWNER, "set": [
            {"source": "private", "id": "e1", "mark": "add"}, {"source": "private", "id": "i1", "mark": "none"}]})

    def test_a_malformed_mark_answer_is_none(self):
        entries = [{"source": "private", "id": "e1", "mark": "add"}]
        for answer in ({"status": "ok"}, {"status": "ok", "changed": "1"}, {"status": "ok", "changed": True},
                       {"status": "ok", "changed": -1}, {"status": "no", "changed": 1}):
            with self.subTest(answer=answer):
                with mock.patch.object(self.http, "_post", return_value=(answer, "ok")):
                    self.assertIsNone(self.http.mark_core(OWNER, entries))

    def test_no_warning_holds_a_memory_text_or_an_id(self):
        self.http.standing(BOB)
        MemoryClient(self.url, "wrong").standing(OWNER)
        self.http.mark_core(BOB, [{"source": "private", "id": "secret-id", "mark": "add"}])
        for line in self.warnings:
            self.assertNotIn("secret-id", line)
            self.assertNoText(line)


if __name__ == "__main__":
    unittest.main()
