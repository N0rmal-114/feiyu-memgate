"""The owner's management of memories in the gateway: POST /v1/memories/list, /get and /cues.

Who may see what is decided by the same code as core memory (_core_owner, the client's level, the redactor), so
the tests here check the same protections one by one: each fails when only that protection is taken out. What each
route must answer is written by hand below, not computed by the code under test.
"""
import os
import tempfile
import threading
import unittest
from unittest import mock

from feiyu_memgate.backends.inmemory import InMemoryBackend
from feiyu_memgate.backends.sqlite import SQLiteBackend
from feiyu_memgate.errors import BackendError
from feiyu_memgate.gateway.app import Gateway
from feiyu_memgate.identity import TableIdentity
from feiyu_memgate.model import ClientPolicy
from feiyu_memgate.tenants.base import TenantProvider

KEY = "identity-key-for-tests-".ljust(40, "k")
OWNER, BOB, STRANGER = "qq:10001", "qq:10002", "qq:99999"
PEOPLE = {"amy": {"owner": True, "accounts": [OWNER, "dsh:local"]}, "bob": {"accounts": [BOB]}}
TOKEN = "tok-manage-owner-".ljust(40, "0")
LONG = ("LONG-memory " + "lorem ipsum dolor " * 30)[:400]  # 400 characters, nothing a redactor would take

# ref -> (text, date, fields, cues)
RECORDS = {
    "a": ("ALPHA the owner lives in Hangzhou", "2025-05-05", {"kind": "identity"}, ["home city", "where I live"]),
    "b": ("BETA dinner on Friday", "2026-03-03", {"kind": "event"}, []),
    "c": ("GAMMA a memory with no date", None, {}, []),
    "d": (LONG, "2026-03-03", {"kind": "event", "audience": "owner"}, ["a long one"]),
    "e": ("EPSILON newest memory", "2026-04-04", {}, []),
}


def item(ref, text=None, **extra):
    stored = RECORDS[ref]
    out = {"id": ref, "source": "main", "text": stored[0] if text is None else text, "length": len(stored[0])}
    if stored[1]:
        out["date"] = stored[1]
    out["fields"] = dict(stored[2], audience="owner")  # the gateway stamps a store with its level when it starts
    if stored[3]:
        out["cues"] = list(stored[3])
    out.update(extra)
    return out


def table(**options):
    options.setdefault("people", PEOPLE)
    options.setdefault("hash_key", KEY)
    return TableIdentity(**options)


def owner_policy(**kw):
    kw.setdefault("recall", ("main",))
    kw.setdefault("platforms", ("qq", "dsh"))
    kw.setdefault("manage", True)
    return ClientPolicy("owner", **kw)


class Plain(InMemoryBackend):
    """A store that keeps no cues (and so has no set_cues)."""
    stores_cues = False


class Unstamped(InMemoryBackend):
    """A store the gateway cannot stamp with an audience: its records keep exactly the fields they were put with."""
    stamp_audience = None


class NoRecords(InMemoryBackend):
    """A store that cannot list its records."""
    records = None


class Broken(InMemoryBackend):
    """A store whose listing and reading can be switched off."""
    broken = False

    def records(self):
        if self.broken:
            raise RuntimeError("boom")
        return super().records()

    def record(self, ref):
        if self.broken:
            raise RuntimeError("boom")
        return super().record(ref)


class Case(unittest.TestCase):
    def setUp(self):
        self.lines = []

    def memory_store(self, cls=InMemoryBackend, records=RECORDS, **options):
        store = cls(**options)
        self.addCleanup(store.close)
        for ref, (text, date, fields, cues) in records.items():
            store.put(text, ref=ref, date=date, fields=fields, cues=cues)
        return store

    def sqlite(self, records=RECORDS, **options):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = SQLiteBackend(os.path.join(folder.name, "main.db"), **options)
        self.addCleanup(store.close)
        for ref, (text, date, fields, cues) in records.items():
            store.put(text, ref=ref, date=date, fields=fields, cues=cues)
        return store

    def gateway(self, stores=None, clients=None, identity=True, **options):
        if stores is None:
            stores = {"main": self.memory_store()}
        clients = {"owner": owner_policy()} if clients is None else clients
        tokens = {name: ("tok-%s-" % name).ljust(40, "0") for name in clients}
        options.setdefault("log", self.lines.append)
        options.setdefault("clock", lambda: 1000.0)
        gw = Gateway(stores, clients, tokens, identity=table() if identity is True else identity, **options)
        self.addCleanup(gw.close)
        return gw

    @staticmethod
    def listing(gw, speaker=OWNER, client="owner", **body):
        if speaker is not None:
            body["speaker"] = speaker
        return gw.list_memories(client, body)

    @staticmethod
    def get(gw, source="main", ref="a", speaker=OWNER, client="owner", **body):
        if speaker is not None:
            body["speaker"] = speaker
        body.update({"source": source, "id": ref})
        return gw.get_memory(client, body)

    @staticmethod
    def cues(gw, cues, source="main", ref="a", speaker=OWNER, client="owner", **body):
        if speaker is not None:
            body["speaker"] = speaker
        body.update({"source": source, "id": ref, "cues": cues})
        return gw.set_memory_cues(client, body)

    def assertError(self, reply, status, code):
        self.assertEqual((reply.status, reply.body.get("code")), (status, code), reply.body)
        self.assertEqual(set(reply.body), {"error", "code"})

    def assertNoText(self, *things):
        text = " ".join(str(thing) for thing in things)
        for memory, _, _, cues in RECORDS.values():
            self.assertNotIn(memory, text)
            for cue in cues:
                self.assertNotIn(cue, text)


# ---------------------------------------------------------------- who may ask (all three routes)

class WhoMayAskTests(Case):
    def calls(self, gw, **kw):
        """The three routes with the same arguments: name -> reply."""
        return {"list": self.listing(gw, **kw), "get": self.get(gw, **kw), "cues": self.cues(gw, ["x"], **kw)}

    def test_the_owner_in_person_is_answered_through_every_account(self):
        gw = self.gateway()
        for account in (OWNER, "dsh:local"):
            with self.subTest(account=account):
                replies = self.calls(gw, speaker=account)
                self.assertEqual([r.status for r in replies.values()], [200, 200, 200])

    def test_anyone_else_is_forbidden_and_gets_no_hint(self):
        gw = self.gateway()
        for speaker in (BOB, STRANGER, None):
            with self.subTest(speaker=speaker):
                for name, reply in self.calls(gw, speaker=speaker).items():
                    self.assertError(reply, 403, "forbidden")
                    self.assertEqual(reply.body["error"], "forbidden")

    def test_a_forbidden_asker_changes_nothing(self):
        store = self.memory_store()
        gw = self.gateway({"main": store})
        self.cues(gw, ["x"], speaker=BOB)
        self.assertEqual(store.record("a")["cues"], ["home city", "where I live"])

    def test_a_speaker_that_is_not_an_account_is_a_bad_speaker(self):
        gw = self.gateway()
        for name, reply in self.calls(gw, speaker="not an account").items():
            self.assertError(reply, 400, "bad_speaker")

    def test_a_platform_the_client_does_not_list_is_forbidden(self):
        gw = self.gateway(clients={"owner": owner_policy(platforms=("dsh",))})
        for name, reply in self.calls(gw, speaker=OWNER).items():
            self.assertError(reply, 403, "forbidden")

    def test_a_client_that_is_only_for_someone_else_is_forbidden(self):
        gw = self.gateway(clients={"owner": owner_policy(only_for=("bob",))})
        for name, reply in self.calls(gw, speaker=OWNER).items():
            self.assertError(reply, 403, "forbidden")

    def test_a_client_without_manage_is_refused_by_the_handlers_too(self):
        gw = self.gateway(clients={"owner": owner_policy(manage=False)})
        for name, reply in self.calls(gw).items():
            self.assertError(reply, 403, "forbidden")

    def test_an_unknown_client_is_401_and_a_body_that_is_no_object_is_a_bad_request(self):
        gw = self.gateway()
        for call in (gw.list_memories, gw.get_memory, gw.set_memory_cues):
            self.assertEqual(call("nobody", {}).status, 401)
            self.assertError(call("owner", ["x"]), 400, "bad_request")

    def test_a_context_is_accepted_and_a_bad_one_is_refused(self):
        gw = self.gateway()
        self.assertEqual(self.calls(gw, context={"chat": "c1", "n": 3, "on": True})["list"].status, 200)
        for context in ("x", ["a"], {"a": ["b"]}, {"k" * 65: "v"}, {"a": "v" * 201}):
            with self.subTest(context=context):
                for name, reply in self.calls(gw, context=context).items():
                    self.assertError(reply, 400, "bad_context")

    def test_the_asker_is_judged_before_the_other_fields(self):
        gw = self.gateway()
        for body in ({"source": 5}, {"query": ""}, {"limit": 0}):
            reply = gw.list_memories("owner", dict(body, speaker=BOB))
            self.assertError(reply, 403, "forbidden")


# ---------------------------------------------------------------- list

class ListTests(Case):
    def test_the_answer_has_the_documented_shape(self):
        gw = self.gateway()
        reply = self.listing(gw)
        self.assertEqual(reply.status, 200)
        self.assertEqual(reply.body, {
            "memories": [item("e"), item("b"), dict(item("d"), text=LONG[:300], cut=True), item("a"), item("c")],
            "total": 5, "offset": 0,
            "stores": [{"source": "main", "count": 5, "listable": True, "cues": True}]})

    def test_the_order_is_date_descending_then_undated_last_then_store_then_id(self):
        gw = self.gateway({"one": self.memory_store(records={"y": ("Y", "2026-01-01", {}, []),
                                                            "x": ("X", "2026-01-01", {}, []),
                                                            "n": ("N", None, {}, [])}),
                           "two": self.memory_store(records={"b": ("B", "2026-01-01", {}, []),
                                                            "z": ("Z", "2026-02-02", {}, []),
                                                            "m": ("M", None, {}, [])})},
                          clients={"owner": owner_policy(recall=("one", "two"))})
        reply = self.listing(gw)
        self.assertEqual([(m["source"], m["id"]) for m in reply.body["memories"]],
                         [("two", "z"), ("one", "x"), ("one", "y"), ("two", "b"), ("one", "n"), ("two", "m")])

    def test_the_stores_are_the_shared_ones_the_client_recalls_from_or_writes_to_without_repeats(self):
        stores = {name: self.memory_store(records={}) for name in ("w", "r1", "r2", "other")}
        gw = self.gateway(stores, clients={"owner": owner_policy(recall=("r2", "r1", "w"), write="w")})
        self.assertEqual([s["source"] for s in self.listing(gw).body["stores"]], ["r2", "r1", "w"])
        gw = self.gateway(stores, clients={"owner": owner_policy(recall=("r1",), write="w")})
        self.assertEqual([s["source"] for s in self.listing(gw).body["stores"]], ["r1", "w"])

    def test_the_text_is_cut_at_300_characters_and_the_length_is_the_stored_one(self):
        reply = self.listing(self.gateway(), query="LONG-")
        (memory,) = reply.body["memories"]
        self.assertEqual((memory["text"], memory["length"], memory["cut"]), (LONG[:300], 400, True))
        short = self.listing(self.gateway(), query="BETA").body["memories"][0]
        self.assertNotIn("cut", short)
        exact = self.gateway({"main": self.memory_store(records={"q": ("lorem ipsum " * 25, "2026-01-01", {}, [])})})
        self.assertNotIn("cut", self.listing(exact).body["memories"][0])

    def test_date_fields_and_cues_are_there_only_when_the_memory_has_them(self):
        gw = self.gateway({"main": self.memory_store(Unstamped)})
        by_id = {m["id"]: m for m in self.listing(gw).body["memories"]}
        self.assertEqual(set(by_id["c"]), {"id", "source", "text", "length"})
        self.assertEqual(by_id["b"]["fields"], {"kind": "event"})
        self.assertNotIn("cues", by_id["b"])
        self.assertEqual(by_id["a"]["cues"], ["home city", "where I live"])
        self.assertEqual(set(by_id["b"]), {"id", "source", "text", "length", "date", "fields"})

    def test_paging(self):
        gw = self.gateway()
        everything = [m["id"] for m in self.listing(gw).body["memories"]]
        self.assertEqual(everything, ["e", "b", "d", "a", "c"])
        reply = self.listing(gw, offset=1, limit=2)
        self.assertEqual([m["id"] for m in reply.body["memories"]], ["b", "d"])
        self.assertEqual((reply.body["total"], reply.body["offset"]), (5, 1))
        reply = self.listing(gw, offset=4, limit=50)
        self.assertEqual([m["id"] for m in reply.body["memories"]], ["c"])
        reply = self.listing(gw, offset=1000000)
        self.assertEqual((reply.body["memories"], reply.body["total"]), ([], 5))

    def test_the_default_limit_is_20_and_the_most_is_50(self):
        records = {"r%03d" % i: ("memory %d" % i, "2026-01-01", {}, []) for i in range(60)}
        gw = self.gateway({"main": self.memory_store(records=records)})
        self.assertEqual(len(self.listing(gw).body["memories"]), 20)
        self.assertEqual(len(self.listing(gw, limit=50).body["memories"]), 50)
        self.assertEqual(self.listing(gw).body["total"], 60)

    def test_bad_paging_is_refused_with_its_own_code(self):
        gw = self.gateway()
        for body, code in (({"offset": -1}, "bad_offset"), ({"offset": 1000001}, "bad_offset"),
                           ({"offset": True}, "bad_offset"), ({"offset": 1.5}, "bad_offset"),
                           ({"offset": "0"}, "bad_offset"), ({"limit": 0}, "bad_limit"),
                           ({"limit": 51}, "bad_limit"), ({"limit": True}, "bad_limit"),
                           ({"limit": 2.0}, "bad_limit"), ({"limit": "5"}, "bad_limit")):
            with self.subTest(body=body):
                self.assertError(self.listing(gw, **body), 400, code)

    def test_query_is_a_casefolded_substring_of_the_text_or_a_cue(self):
        gw = self.gateway()

        def ids(**body):
            return [m["id"] for m in self.listing(gw, **body).body["memories"]]
        self.assertEqual(ids(query="dinner"), ["b"])
        self.assertEqual(ids(query="  DINNER on  "), ["b"])  # trimmed, then compared as it stands
        self.assertEqual(ids(query="HOME CITY"), ["a"])  # a cue
        self.assertEqual(ids(query="long one"), ["d"])
        self.assertEqual(ids(query="no such thing"), [])
        self.assertEqual(self.listing(gw, query="the owner").body["total"], 1)  # ALPHA only: EPSILON says "newest"
        self.assertEqual(ids(query="STRASSE"), [])
        folded = self.gateway({"main": self.memory_store(records={"s": ("Die Straße", "2026-01-01", {}, [])})})
        self.assertEqual([m["id"] for m in self.listing(folded, query="STRASSE").body["memories"]], ["s"])

    def test_total_counts_the_matches_over_all_stores_while_the_store_counts_stay_whole(self):
        gw = self.gateway({"one": self.memory_store(records={"a": ("tea one", None, {}, []),
                                                            "b": ("coffee", None, {}, [])}),
                           "two": self.memory_store(records={"c": ("tea two", None, {}, [])})},
                          clients={"owner": owner_policy(recall=("one", "two"))})
        reply = self.listing(gw, query="tea")
        self.assertEqual(reply.body["total"], 2)
        self.assertEqual([(s["source"], s["count"]) for s in reply.body["stores"]], [("one", 2), ("two", 1)])

    def test_a_bad_query_is_refused(self):
        gw = self.gateway()
        for query in ("", "   ", "x" * 201, 5, ["a"], True):
            with self.subTest(query=query):
                self.assertError(self.listing(gw, query=query), 400, "bad_query")
        self.assertEqual(self.listing(gw, query="x" * 200).status, 200)
        self.assertEqual(self.listing(gw, query=None).status, 200)

    def test_source_picks_one_store_and_an_unknown_one_is_a_bad_source(self):
        gw = self.gateway({"one": self.memory_store(records={"a": ("one a", None, {}, [])}),
                           "two": self.memory_store(records={"b": ("two b", None, {}, [])}),
                           "hidden": self.memory_store(records={"h": ("hidden h", None, {}, [])})},
                          clients={"owner": owner_policy(recall=("one", "two"))})
        reply = self.listing(gw, source="two")
        self.assertEqual([m["id"] for m in reply.body["memories"]], ["b"])
        self.assertEqual(reply.body["total"], 1)
        self.assertEqual([s["source"] for s in reply.body["stores"]], ["one", "two"])  # both stay in the summary
        for source in ("hidden", "nothing", "", 5, ["one"]):
            with self.subTest(source=source):
                self.assertError(self.listing(gw, source=source), 400, "bad_source")

    def test_a_store_that_cannot_list_is_reported_as_such(self):
        gw = self.gateway({"main": self.memory_store(), "blind": self.memory_store(NoRecords)},
                          clients={"owner": owner_policy(recall=("main", "blind"))})
        reply = self.listing(gw)
        self.assertEqual(reply.status, 200)
        self.assertEqual(reply.body["stores"], [{"source": "main", "count": 5, "listable": True, "cues": True},
                                                {"source": "blind", "count": None, "listable": False,
                                                 "cues": True}])
        self.assertEqual(reply.body["total"], 5)
        reply = self.listing(gw, source="blind")
        self.assertEqual((reply.status, reply.body["memories"], reply.body["total"]), (200, [], 0))

    def test_a_read_only_store_that_keeps_cues_still_says_cues_true(self):
        store = self.memory_store()
        store.writable = False
        reply = self.listing(self.gateway({"main": store}))
        self.assertEqual(reply.body["stores"][0]["cues"], True)

    def test_a_store_without_cues_says_so(self):
        gw = self.gateway({"main": self.memory_store(Plain, records={"p": ("plain", None, {}, [])})})
        self.assertEqual(self.listing(gw).body["stores"], [{"source": "main", "count": 1, "listable": True,
                                                            "cues": False}])

    def test_a_store_that_cannot_be_read_has_no_count_and_the_others_are_still_listed(self):
        broken = self.memory_store(Broken)
        broken.broken = True
        gw = self.gateway({"main": self.memory_store(), "bad": broken},
                          clients={"owner": owner_policy(recall=("main", "bad"))})
        reply = self.listing(gw)
        self.assertEqual(reply.status, 200)
        self.assertEqual([(s["source"], s["count"], s["listable"]) for s in reply.body["stores"]],
                         [("main", 5, True), ("bad", None, True)])
        self.assertEqual(reply.body["total"], 5)

    def test_when_nothing_can_be_read_it_is_a_503_unavailable(self):
        broken = self.memory_store(Broken)
        broken.broken = True
        gw = self.gateway({"main": broken})
        self.assertError(self.listing(gw), 503, "unavailable")
        self.assertNoText(self.lines)

    def test_a_listing_that_runs_out_of_time_is_a_503(self):
        class Slow(InMemoryBackend):
            def records(self):
                threading.Event().wait(0.4)
                return super().records()

        clock = [1000.0]

        def ticking():
            clock[0] += 3.0  # every look at the clock costs three seconds: the five-second deadline passes
            return clock[0]
        store = Slow()
        store.put("x", ref="q")
        gw = self.gateway({"main": store}, clock=ticking)
        self.assertError(self.listing(gw), 503, "unavailable")

    def test_a_memory_of_a_narrower_audience_than_the_client_is_never_shown(self):
        def hide_events(fields, asked="owner"):
            return fields.get("kind") != "event"
        gw = self.gateway()
        with mock.patch("feiyu_memgate.gateway.app.stages_module.record_visible", hide_events):
            reply = self.listing(gw)
        self.assertEqual([m["id"] for m in reply.body["memories"]], ["e", "a", "c"])
        self.assertEqual((reply.body["total"], reply.body["stores"][0]["count"]), (3, 3))

    def test_the_client_redactor_cleans_texts_and_cues(self):
        def redact(text):
            return text.replace("Hangzhou", "[CITY]").replace("home", "[H]")
        gw = self.gateway(redactors={"private": redact})
        by_id = {m["id"]: m for m in self.listing(gw).body["memories"]}
        self.assertEqual(by_id["a"]["text"], "ALPHA the owner lives in [CITY]")
        self.assertEqual(by_id["a"]["cues"], ["[H] city", "where I live"])
        self.assertEqual(by_id["a"]["length"], len(RECORDS["a"][0]))  # the stored length

    def test_the_public_redactor_is_used_for_a_public_client(self):
        seen = []

        def private(text):
            seen.append("private")
            return text

        def public(text):
            seen.append("public")
            return text
        # manage is for owner-level clients only, so the private one is the one that is used
        gw = self.gateway(redactors={"private": private, "public": public})
        self.listing(gw)
        self.assertEqual(set(seen), {"private"})

    def test_the_search_looks_at_what_the_owner_is_shown_not_at_what_was_cleaned_away(self):
        def redact(text):
            return text.replace("Hangzhou", "[CITY]")
        gw = self.gateway(redactors={"private": redact})
        self.assertEqual(self.listing(gw, query="Hangzhou").body["memories"], [])
        self.assertEqual(self.listing(gw, query="[city]").body["total"], 1)

    def test_an_item_the_redactor_fails_on_or_empties_is_left_out_and_so_is_a_cue(self):
        def redact(text):
            if text.startswith("BETA"):
                raise RuntimeError("boom")
            if text.startswith("GAMMA"):
                return "   "
            if text == "home city":
                raise RuntimeError("boom")
            if text == "where I live":
                return ""
            return text
        gw = self.gateway(redactors={"private": redact})
        by_id = {m["id"]: m for m in self.listing(gw).body["memories"]}
        self.assertEqual(set(by_id), {"a", "d", "e"})
        self.assertNotIn("cues", by_id["a"])  # both cues came out empty or failed
        self.assertEqual(by_id["d"]["cues"], ["a long one"])

    def test_the_note_has_counts_only_and_nothing_is_logged_with_text(self):
        gw = self.gateway()
        reply = self.listing(gw, query="BETA")
        self.assertEqual(reply.note, "memories=1 total=1")
        self.assertEqual(self.listing(gw, limit=2).note, "memories=2 total=5")
        self.assertNoText(self.lines, reply.note)

    def test_nothing_changes_in_the_store(self):
        store = self.memory_store()
        gw = self.gateway({"main": store})
        before = list(store.records())
        self.listing(gw, query="a")
        self.assertEqual(list(store.records()), before)

    def test_a_real_sqlite_store_lists_the_same_way(self):
        reply = self.listing(self.gateway({"main": self.sqlite()}))
        self.assertEqual([m["id"] for m in reply.body["memories"]], ["e", "b", "d", "a", "c"])
        self.assertEqual(reply.body["memories"][3]["cues"], ["home city", "where I live"])


class GetTests(Case):
    def test_one_memory_whole(self):
        reply = self.get(self.gateway(), ref="d")
        self.assertEqual((reply.status, reply.body), (200, {"memory": dict(item("d"), text=LONG)}))
        self.assertNotIn("cut", reply.body["memory"])

    def test_the_item_has_what_the_memory_has(self):
        gw = self.gateway({"main": self.memory_store(Unstamped)})
        self.assertEqual(self.get(gw, ref="c").body, {"memory": {"id": "c", "source": "main", "text": RECORDS["c"][0],
                                                                  "length": len(RECORDS["c"][0])}})
        full = self.get(gw, ref="a").body["memory"]
        self.assertEqual(full, {"id": "a", "source": "main", "text": RECORDS["a"][0], "length": len(RECORDS["a"][0]),
                                "date": "2025-05-05", "fields": {"kind": "identity"},
                                "cues": ["home city", "where I live"]})

    def test_no_such_memory_is_a_404_and_so_is_one_that_is_not_visible(self):
        gw = self.gateway()
        self.assertError(self.get(gw, ref="nope"), 404, "unknown_memory")
        with mock.patch("feiyu_memgate.gateway.app.stages_module.record_visible", lambda fields, asked="owner": False):
            self.assertError(self.get(gw, ref="a"), 404, "unknown_memory")

    def test_a_store_that_is_not_managed_is_forbidden_whether_or_not_it_exists(self):
        gw = self.gateway({"main": self.memory_store(), "other": self.memory_store()})
        self.assertError(self.get(gw, source="other"), 403, "forbidden")
        self.assertError(self.get(gw, source="nothing"), 403, "forbidden")

    def test_bad_source_and_id(self):
        gw = self.gateway()
        for source in ("", 5, None, "s" * 129, ["main"]):
            with self.subTest(source=source):
                body = {"speaker": OWNER, "source": source, "id": "a"}
                self.assertError(gw.get_memory("owner", body), 400, "bad_source")
        for ref in ("", 5, None, "i" * 513, ["a"]):
            with self.subTest(ref=ref):
                body = {"speaker": OWNER, "source": "main", "id": ref}
                self.assertError(gw.get_memory("owner", body), 400, "bad_id")
        self.assertEqual(self.get(gw, ref="a").status, 200)

    def test_the_redactor_cleans_the_text_and_a_failing_one_hides_the_memory(self):
        def redact(text):
            if text.startswith("BETA"):
                raise RuntimeError("boom")
            return text.replace("Hangzhou", "[CITY]")
        gw = self.gateway(redactors={"private": redact})
        self.assertEqual(self.get(gw, ref="a").body["memory"]["text"], "ALPHA the owner lives in [CITY]")
        self.assertError(self.get(gw, ref="b"), 404, "unknown_memory")

    def test_a_store_that_cannot_be_read_is_a_503(self):
        broken = self.memory_store(Broken)
        gw = self.gateway({"main": broken})
        broken.broken = True
        self.assertError(self.get(gw, ref="a"), 503, "unavailable")
        self.assertNoText(self.lines)

    def test_a_store_without_record_has_no_memory_to_show(self):
        class NoRecord(InMemoryBackend):
            record = None
        gw = self.gateway({"main": self.memory_store(NoRecord)})
        self.assertError(self.get(gw, ref="a"), 404, "unknown_memory")

    def test_the_note_is_a_count_and_the_log_has_no_text(self):
        gw = self.gateway()
        reply = self.get(gw, ref="a")
        self.assertEqual(reply.note, "memory=1")
        self.assertNoText(self.lines, reply.note)


class SetCuesTests(Case):
    def test_the_cues_are_replaced_and_the_answer_says_which_are_stored(self):
        store = self.memory_store()
        gw = self.gateway({"main": store})
        reply = self.cues(gw, ["winter holiday", "cold snow"])
        self.assertEqual((reply.status, reply.body), (200, {"status": "ok", "cues": ["winter holiday", "cold snow"]}))
        self.assertEqual(store.record("a")["cues"], ["winter holiday", "cold snow"])
        self.assertEqual(store.record("a")["text"], RECORDS["a"][0])
        self.assertEqual(store.record("b").get("cues"), None)

    def test_an_empty_list_removes_the_cues(self):
        store = self.memory_store()
        gw = self.gateway({"main": store})
        self.assertEqual(self.cues(gw, []).body, {"status": "ok", "cues": []})
        self.assertNotIn("cues", store.record("a"))

    def test_cues_are_cleaned_by_the_one_rule_and_a_bad_list_is_refused(self):
        store = self.memory_store()
        gw = self.gateway({"main": store})
        self.assertEqual(self.cues(gw, [" one ", "two", "one"]).body["cues"], ["one", "two"])
        for bad in ("hot", None, ["a"] * 7 + ["b"], [5], [""], ["x" * 61], ["two\nlines"], {"a": 1}):
            with self.subTest(bad=bad):
                self.assertError(self.cues(gw, bad), 400, "bad_cues")
        self.assertEqual(store.record("a")["cues"], ["one", "two"])  # nothing was changed by the bad ones

    def test_bad_source_and_id_come_first(self):
        gw = self.gateway()
        self.assertError(gw.set_memory_cues("owner", {"speaker": OWNER, "source": 5, "id": "a", "cues": []}),
                         400, "bad_source")
        self.assertError(gw.set_memory_cues("owner", {"speaker": OWNER, "source": "main", "id": "", "cues": []}),
                         400, "bad_id")

    def test_a_store_that_is_not_managed_is_forbidden(self):
        other = self.memory_store()
        gw = self.gateway({"main": self.memory_store(), "other": other})
        self.assertError(self.cues(gw, ["x"], source="other"), 403, "forbidden")
        self.assertError(self.cues(gw, ["x"], source="nothing"), 403, "forbidden")
        self.assertEqual(other.record("a")["cues"], ["home city", "where I live"])

    def test_a_store_that_cannot_take_cues_is_a_409(self):
        class ReadOnly(InMemoryBackend):
            pass
        read_only = self.memory_store(ReadOnly)
        read_only.writable = False
        for store in (self.memory_store(Plain, records={"a": ("plain", None, {}, [])}), read_only):
            with self.subTest(store=type(store).__name__):
                gw = self.gateway({"main": store})
                self.assertError(self.cues(gw, ["x"]), 409, "unsupported")

    def test_a_store_that_has_no_set_cues_is_a_409(self):
        class NoSetCues(InMemoryBackend):
            set_cues = None
        gw = self.gateway({"main": self.memory_store(NoSetCues)})
        self.assertError(self.cues(gw, ["x"]), 409, "unsupported")

    def test_no_such_memory_and_one_that_is_not_visible_are_404(self):
        store = self.memory_store()
        gw = self.gateway({"main": store})
        self.assertError(self.cues(gw, ["x"], ref="nope"), 404, "unknown_memory")
        with mock.patch("feiyu_memgate.gateway.app.stages_module.record_visible", lambda fields, asked="owner": False):
            self.assertError(self.cues(gw, ["x"], ref="a"), 404, "unknown_memory")
        self.assertEqual(store.record("a")["cues"], ["home city", "where I live"])

    def test_the_cues_pass_the_redactor_like_the_write_guard_does_it(self):
        def redact(text):
            if text == "secret":
                return "  "
            if text == "broken":
                return ""
            return text.replace("home", "[H]")
        store = self.memory_store()
        gw = self.gateway({"main": store}, redactors={"private": redact})
        reply = self.cues(gw, ["home town", "secret", "broken", "kept"])
        self.assertEqual(reply.body["cues"], ["[H] town", "kept"])
        self.assertEqual(store.record("a")["cues"], ["[H] town", "kept"])

    def test_cues_that_are_all_empty_after_the_redactor_leave_the_memory_without_cues(self):
        store = self.memory_store()
        gw = self.gateway({"main": store}, redactors={"private": lambda text: ""})
        self.assertEqual(self.cues(gw, ["one", "two"]).body, {"status": "ok", "cues": []})
        self.assertNotIn("cues", store.record("a"))

    def test_a_redactor_that_makes_a_cue_too_long_is_a_bad_cues_and_changes_nothing(self):
        store = self.memory_store()
        gw = self.gateway({"main": store}, redactors={"private": lambda text: text * 40})
        self.assertError(self.cues(gw, ["one"]), 400, "bad_cues")
        self.assertEqual(store.record("a")["cues"], ["home city", "where I live"])

    def test_a_redactor_that_fails_changes_nothing_and_the_log_has_no_text(self):
        def redact(text):
            raise RuntimeError("boom " + text)
        store = self.memory_store()
        gw = self.gateway({"main": store}, redactors={"private": redact})
        self.assertError(self.cues(gw, ["one"]), 500, "internal")
        self.assertEqual(store.record("a")["cues"], ["home city", "where I live"])
        self.assertNoText(self.lines)
        self.assertNotIn("one", " ".join(self.lines))

    def test_a_store_that_fails_is_a_backend_unavailable_and_nothing_leaks(self):
        class Failing(InMemoryBackend):
            def set_cues(self, ref, cues):
                raise BackendError("embeddings failed for " + cues[0])
        store = self.memory_store(Failing)
        gw = self.gateway({"main": store})
        reply = self.cues(gw, ["private cue text"])
        self.assertError(reply, 502, "backend_unavailable")
        self.assertEqual(store.record("a")["cues"], ["home city", "where I live"])
        self.assertNotIn("private cue text", " ".join(self.lines) + str(reply))
        self.assertTrue(any("BackendError" in line for line in self.lines))
        self.assertNoText(self.lines)

    def test_a_store_that_refuses_with_permission_error_is_a_409(self):
        class Refusing(InMemoryBackend):
            def set_cues(self, ref, cues):
                raise PermissionError("read-only")
        gw = self.gateway({"main": self.memory_store(Refusing)})
        self.assertError(self.cues(gw, ["x"]), 409, "unsupported")

    def test_a_memory_that_vanished_meanwhile_is_a_404(self):
        class Vanishing(InMemoryBackend):
            def set_cues(self, ref, cues):
                return False
        gw = self.gateway({"main": self.memory_store(Vanishing)})
        self.assertError(self.cues(gw, ["x"]), 404, "unknown_memory")

    def test_the_store_gets_the_time_left_and_the_control_object_when_it_takes_them(self):
        seen = {}

        class Timed(InMemoryBackend):
            def set_cues(self, ref, cues, timeout=None, ctl=None):
                seen.update(timeout=timeout, ctl=ctl)
                return super().set_cues(ref, cues)
        gw = self.gateway({"main": self.memory_store(Timed)}, clock=lambda: 1000.0)
        self.assertEqual(self.cues(gw, ["x"]).status, 200)
        self.assertEqual(seen["timeout"], 10.0)
        self.assertIsNotNone(seen["ctl"])

    def test_it_does_not_count_as_a_write_and_the_forgetting_ledger_is_not_touched(self):
        policy = owner_policy(write="main", daily_writes=1)
        store = self.memory_store()
        gw = self.gateway({"main": store}, {"owner": policy})
        for _ in range(3):
            self.assertEqual(self.cues(gw, ["x"]).status, 200)
        self.assertEqual(gw.remember("owner", {"messages": [{"role": "user", "content": "one write is allowed"}]}
                                     ).status, 200)

    def test_a_sqlite_store_searches_by_the_new_cue_straight_away(self):
        store = self.sqlite()
        gw = self.gateway({"main": store})
        self.assertEqual([h.ref for h in store.find("snowfall", 5)], [])
        self.cues(gw, ["snowfall in winter"], ref="b")
        self.assertEqual([h.ref for h in store.find("snowfall", 5)], ["b"])
        self.cues(gw, [], ref="b")
        self.assertEqual([h.ref for h in store.find("snowfall", 5)], [])

    def test_the_note_is_a_count_and_nothing_else(self):
        gw = self.gateway()
        reply = self.cues(gw, ["one", "two"])
        self.assertEqual(reply.note, "cues=2")
        self.assertNoText(self.lines, reply.note)


class TenantTests(Case):
    class Tenants(TenantProvider):
        def __init__(self, store):
            self.mine = store
            self.asked = []

        def valid_id(self, tenant_id):
            return isinstance(tenant_id, str) and tenant_id.isalnum()

        def store(self, tenant_id):
            self.asked.append(tenant_id)
            return self.mine if tenant_id == "g1" else None

        def close(self):
            self.mine.close()

    def build(self, **kw):
        tenant_store = InMemoryBackend(memories=["TENANT-ONLY secret of the group"])
        provider = self.Tenants(tenant_store)
        policy = owner_policy(recall=("main", "@tenant"), write="@tenant", tenants="group", **kw)
        return self.gateway({"main": self.memory_store()}, {"owner": policy}, tenants={"group": provider})

    def test_the_tenant_must_be_named_and_known_like_everywhere_else(self):
        gw = self.build()
        self.assertError(self.listing(gw), 400, "bad_tenant")
        self.assertError(self.listing(gw, tenant_id="nobody"), 403, "unknown_tenant")

    def test_the_tenants_own_store_never_takes_part(self):
        gw = self.build()
        reply = self.listing(gw, tenant_id="g1")
        self.assertEqual(reply.status, 200)
        self.assertEqual([s["source"] for s in reply.body["stores"]], ["main"])
        self.assertNotIn("TENANT-ONLY", str(reply.body))
        self.assertError(self.get(gw, source="group", ref="x", tenant_id="g1"), 403, "forbidden")

    def test_a_client_without_tenants_may_not_send_a_tenant_id(self):
        self.assertError(self.listing(self.gateway(), tenant_id="g1"), 400, "bad_tenant")


if __name__ == "__main__":
    unittest.main()
