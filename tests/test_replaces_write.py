"""The message key `replaces` of POST /v1/remember: "this memory makes these stored memories out of date; here is each
of them, quoted". The gateway finds each quote in the write store and marks the best match `superseded_by` the new
memory. Without the client setting `replace` the key is dropped and the write goes on exactly as before.

The rules are written by hand below (counts, lengths, the 0.8 overlap), not computed by the code under test.
"""
import time
import unittest
from unittest import mock

from feiyu_memgate import config
from feiyu_memgate.backends.base import receipt_ref
from feiyu_memgate.backends.hybrid import HybridBackend
from feiyu_memgate.backends.inmemory import InMemoryBackend
from feiyu_memgate.backends.sqlite import SQLiteBackend
from feiyu_memgate.core import write as write_module
from feiyu_memgate.core.tidy import bigram_overlap
from feiyu_memgate.errors import WriteRejected
from feiyu_memgate.gateway import app as gateway_app
from feiyu_memgate.gateway.app import Gateway
from feiyu_memgate.gateway.validate import BadReplaces, _valid_messages
from feiyu_memgate.model import (MAX_REPLACE_CHARS, MAX_REPLACES, ClientPolicy, clean_replaces)

MARK = "superseded_by"
OLD = "the owner lives in the south of town near the old market"
NEW = "since June the owner lives in the north of town"


def one(text="x", **extra):
    return [dict({"role": "user", "content": text}, **extra)]


class CleanReplacesTests(unittest.TestCase):
    def test_the_limits_are_the_documented_ones(self):
        self.assertEqual((MAX_REPLACES, MAX_REPLACE_CHARS), (3, 500))

    def test_good_values_come_back_as_stripped_lists(self):
        self.assertEqual(clean_replaces("a quote"), ["a quote"])  # one string is a list of one
        self.assertEqual(clean_replaces(["a"]), ["a"])
        self.assertEqual(clean_replaces(["  a  ", "\tb\n", "c"]), ["a", "b", "c"])
        self.assertEqual(clean_replaces(["x" * 500]), ["x" * 500])
        self.assertEqual(clean_replaces(["  " + "x" * 500 + "  "]), ["x" * 500])  # counted after stripping
        self.assertEqual(clean_replaces(["主人住在城南"]), ["主人住在城南"])
        self.assertEqual(clean_replaces(["line one\nline two"]), ["line one\nline two"])  # a quote may span lines

    def test_exact_repeats_are_dropped_the_first_stays(self):
        self.assertEqual(clean_replaces(["a", " a ", "b"]), ["a", "b"])
        self.assertEqual(clean_replaces(["a", "A"]), ["a", "A"])

    def test_the_count_limit_counts_the_list_as_given(self):
        self.assertIsNone(clean_replaces(["a", "a", "a", "a"]))
        self.assertEqual(clean_replaces(["a", "a", "a"]), ["a"])

    def test_everything_else_is_refused(self):
        for value in (5, True, None, {"a": "b"}, ("a",), [], ["a", "b", "c", "d"], [5], [None], [["a"]], ["a", 5],
                      [""], ["   "], ["\n"], ["x" * 501], ["  " + "x" * 501], "", "   ", "x" * 501, b"a", [b"a"]):
            with self.subTest(value=value):
                self.assertIsNone(clean_replaces(value))

    def test_the_input_is_not_changed(self):
        given = [" a ", "b"]
        clean_replaces(given)
        self.assertEqual(given, [" a ", "b"])


class OverlapTests(unittest.TestCase):
    def test_identical_texts_overlap_fully_and_the_case_and_spaces_do_not_matter(self):
        self.assertEqual(bigram_overlap("The Owner  lives here", "the owner lives here"), 1.0)

    def test_the_overlap_is_the_jaccard_of_the_character_pairs(self):
        # "abcd" -> ab bc cd ; "abce" -> ab bc ce : 2 shared out of 4 in all
        self.assertEqual(bigram_overlap("abcd", "abce"), 0.5)
        self.assertEqual(bigram_overlap("abcd", "wxyz"), 0.0)

    def test_containment_alone_is_not_enough(self):
        self.assertLess(bigram_overlap("the owner lives in the south", "the owner lives in the south of town near "
                                       "the old market and the river"), 0.8)

    def test_texts_shorter_than_two_characters_must_be_equal(self):
        self.assertEqual(bigram_overlap("a", "a"), 1.0)
        self.assertEqual(bigram_overlap("a", "b"), 0.0)
        self.assertEqual(bigram_overlap("a", "ab"), 0.0)
        self.assertEqual(bigram_overlap("", ""), 1.0)


class ValidationTests(unittest.TestCase):
    def test_a_good_message_keeps_its_replaces_cleaned(self):
        out = _valid_messages(one(replaces=[" old ", "older", "old"]))
        self.assertEqual(out, [{"role": "user", "content": "x", "replaces": ["old", "older"]}])
        self.assertEqual(_valid_messages(one(replaces="old"))[0]["replaces"], ["old"])

    def test_null_is_no_replaces_and_a_message_without_them_is_as_before(self):
        self.assertEqual(_valid_messages(one(replaces=None)), [{"role": "user", "content": "x"}])
        self.assertEqual(_valid_messages(one()), [{"role": "user", "content": "x"}])

    def test_a_bad_value_refuses_the_whole_request_with_bad_replaces(self):
        for value in (5, [], list("abcd"), [5], [""], ["   "], ["x" * 501], [None], {"a": 1}, "", True):
            with self.subTest(value=value):
                with self.assertRaises(BadReplaces):
                    _valid_messages([{"role": "user", "content": "fine"}, dict(one()[0], replaces=value)])

    def test_replaces_do_not_count_toward_the_length_limits(self):
        quotes = ["y" * 500] * 3
        four = [{"role": "user", "content": "x" * 4000, "replaces": quotes} for _ in range(4)]
        self.assertIsNotNone(_valid_messages(four))
        self.assertIsNone(_valid_messages(four + [{"role": "user", "content": "x"}]))


class SpyStore(InMemoryBackend):
    """An in-memory store that records the message dicts remember() receives and can fail find or set_fields."""

    def __init__(self, **options):
        super().__init__(**options)
        self.received = []
        self.find_calls = []
        self.fail_find = self.fail_set = False
        self.find_delay = 0.0

    def remember(self, messages, timeout=None, ctl=None):
        self.received.append([dict(m) for m in messages])
        return super().remember(messages, timeout, ctl)

    def find(self, query, limit, timeout=None, ctl=None):
        self.find_calls.append((query, limit))
        if self.find_delay:
            time.sleep(self.find_delay)
        if self.fail_find:
            raise RuntimeError("boom")
        return super().find(query, limit, timeout, ctl)

    def set_fields(self, ref, changes, timeout=None, ctl=None):
        if self.fail_set:
            raise RuntimeError("boom")
        return super().set_fields(ref, changes, timeout, ctl)


class NoSetFields(SpyStore):
    """A store without the capability."""

    def __getattribute__(self, name):
        if name == "set_fields":
            raise AttributeError(name)
        return super().__getattribute__(name)


class NoFields(SpyStore):
    stores_fields = False


class NoReceiptRefs(SpyStore):
    def receipt_refs(self, receipt):
        return None


class Case(unittest.TestCase):
    def gateway(self, stores, clients, **options):
        tokens = {name: ("tok-rep-%s-" % name).ljust(40, "0") for name in clients}
        self.lines = []
        gw = Gateway(stores, clients, tokens, log=self.lines.append, **options)
        self.addCleanup(gw.close)
        return gw

    def setup(self, store=None, replace=True, **options):
        self.store = store if store is not None else SpyStore()
        self.gw = self.gateway({"s": self.store}, {"o": ClientPolicy("o", write="s", recall=("s",), replace=replace)},
                               **options)
        self.store.put(OLD, ref="old", date="2026-01-01", fields={"audience": "owner"})
        self.store.put("the owner plays the cello on weekends", ref="cello", fields={"audience": "owner"})
        self.store.put("the owner walks the dog every morning", ref="dog", fields={"audience": "owner"})
        return self.gw

    def say(self, *messages, **extra):
        """One message of NEW with `extra` keys (replaces=...), or the given message dicts, each over the default."""
        given = messages or ({},)
        return self.gw.remember("o", {"messages": [dict({"role": "user", "content": NEW}, **dict(m, **extra))
                                                   for m in given]})

    def new_ref(self, reply, index=0):
        return receipt_ref(reply.body["receipt"], index)

    def mark_of(self, ref):
        return self.store.record(ref)["fields"].get(MARK)


class ClientSettingTests(unittest.TestCase):
    def test_replace_is_a_boolean_setting_off_by_default(self):
        self.assertFalse(ClientPolicy("c").replace)
        self.assertTrue(config.client_policy("c", {"replace": True}).replace)
        self.assertFalse(config.client_policy("c", {}).replace)
        for bad in ("yes", 1, "true", []):
            with self.assertRaises(config.ConfigError, msg=bad):
                config.client_policy("c", {"replace": bad})


class WithoutTheSettingTests(Case):
    def test_the_key_is_dropped_and_the_answer_is_what_it_was(self):
        self.setup(replace=False)
        reply = self.say(replaces=[OLD])
        self.assertEqual(reply.status, 200)
        self.assertEqual(set(reply.body), {"status", "receipt"})
        self.assertEqual(reply.note, "")
        self.assertIsNone(self.mark_of("old"))
        self.assertNotIn("replaces", self.store.received[0][0])
        self.assertEqual(self.store.find_calls, [])

    def test_a_bad_value_is_still_refused(self):
        self.setup(replace=False)
        reply = self.say(replaces=[""])
        self.assertEqual((reply.status, reply.body["code"]), (400, "bad_replaces"))
        self.assertEqual(self.store.received, [])

    def test_a_message_without_the_key_is_untouched_with_the_setting_on_too(self):
        self.setup()
        reply = self.say()
        self.assertEqual(set(reply.body), {"status", "receipt"})
        self.assertEqual(reply.note, "")
        self.assertEqual(self.store.find_calls, [])


class MarkingTests(Case):
    def test_the_best_match_is_marked_with_the_new_ref_and_the_answer_counts_it(self):
        self.setup()
        reply = self.say(replaces=[OLD])
        self.assertEqual(reply.status, 200)
        self.assertEqual(reply.body["status"], "ok")
        self.assertEqual(reply.body["replaced"], 1)
        self.assertEqual(reply.note, "replaced=1")
        ref = self.new_ref(reply)
        self.assertEqual(self.mark_of("old"), ref)
        self.assertIsNone(self.mark_of(ref))
        self.assertIsNone(self.mark_of("cello"))
        self.assertEqual(self.store.record("old")["text"], OLD)  # nothing is rewritten
        self.assertNotIn("replaces", self.store.received[0][0])  # the store never sees the key
        self.assertEqual(self.store.find_calls, [(OLD, 5)])

    def test_the_guards_see_the_key_so_a_guard_that_builds_new_dicts_must_carry_it(self):
        seen = []

        class Spy(write_module.WriteGuard):
            def before(self, messages, ctx):
                seen.append([dict(m) for m in messages])
                return messages

        self.setup(guards=[write_module.RedactGuard(), Spy()])
        self.say(replaces=[OLD])
        self.assertEqual(seen[0][0]["replaces"], [OLD])  # a guard that builds new dicts must carry it, as "cues"

    def test_a_quote_that_is_not_close_enough_marks_nothing_and_the_answer_says_zero(self):
        self.setup()
        reply = self.say(replaces=["the owner lives in the south of town"])  # 0.8 is the line: this one is lower
        self.assertEqual(reply.body["replaced"], 0)
        self.assertEqual(reply.note, "replaced=0")
        self.assertIsNone(self.mark_of("old"))

    def test_the_overlap_line_is_point_eight(self):
        from feiyu_memgate.gateway.app import REPLACE_OVERLAP
        self.assertEqual(REPLACE_OVERLAP, 0.8)

    def test_a_quote_a_little_different_from_the_stored_text_still_matches(self):
        self.setup()
        reply = self.say(replaces=[OLD.replace("old market", "old  market") + "."])
        self.assertEqual(reply.body["replaced"], 1)
        self.assertEqual(self.mark_of("old"), self.new_ref(reply))

    def test_the_new_memory_is_never_marked_by_its_own_quote(self):
        self.setup()
        reply = self.say(replaces=[NEW])  # the quote is the new text itself
        self.assertEqual(reply.body["replaced"], 0)
        self.assertIsNone(self.mark_of(self.new_ref(reply)))

    def test_a_memory_that_is_marked_already_is_not_taken_again(self):
        self.setup()
        self.store.set_fields("old", {MARK: "someone-else"})
        reply = self.say(replaces=[OLD])
        self.assertEqual(reply.body["replaced"], 0)
        self.assertEqual(self.mark_of("old"), "someone-else")

    def test_the_best_overlap_wins_and_a_tie_goes_to_the_best_ranked_hit(self):
        self.setup()
        self.store.put(OLD + " and the river", ref="longer", fields={"audience": "owner"})
        reply = self.say(replaces=[OLD])
        self.assertEqual(self.mark_of("old"), self.new_ref(reply))
        self.assertIsNone(self.mark_of("longer"))

    def test_two_equal_texts_take_the_first_ranked_one_only(self):
        self.setup()
        self.store.put(OLD, ref="twin", fields={"audience": "owner"})
        reply = self.say(replaces=[OLD])
        self.assertEqual(reply.body["replaced"], 1)
        marked = [r for r in ("old", "twin") if self.mark_of(r)]
        self.assertEqual(len(marked), 1)

    def test_up_to_three_quotes_each_mark_their_own_memory_and_one_memory_counts_once(self):
        self.setup()
        reply = self.say(replaces=[OLD, "the owner walks the dog every morning", OLD + " "])
        self.assertEqual(reply.body["replaced"], 2)
        ref = self.new_ref(reply)
        self.assertEqual((self.mark_of("old"), self.mark_of("dog"), self.mark_of("cello")), (ref, ref, None))
        self.assertEqual(len(self.store.find_calls), 2)  # the repeat was dropped by the cleaning

    def test_a_memory_the_client_may_not_see_is_not_marked(self):
        self.setup()
        self.store.set_fields("old", {"audience": "owner"})
        policy = ClientPolicy("g", write="s", recall=("s",), replace=True, audience="group", public=True)
        gw = self.gateway({"s": self.store}, {"g": policy}, audiences={"s": "group"})
        self.store.set_fields("old", {"audience": "owner"})
        reply = gw.remember("g", {"messages": one(NEW, replaces=[OLD])})
        self.assertEqual((reply.status, reply.body["replaced"]), (200, 0))
        self.assertIsNone(self.mark_of("old"))
        self.store.set_fields("old", {"audience": "group"})
        reply = gw.remember("g", {"messages": one(NEW, replaces=[OLD])})
        self.assertEqual(reply.body["replaced"], 1)

    def test_each_message_marks_with_its_own_ref(self):
        self.setup()
        reply = self.say({"replaces": [OLD], "content": "first new fact about the south"},
                         {"replaces": ["the owner walks the dog every morning"], "content": "second new fact"})
        refs = [self.new_ref(reply, 0), self.new_ref(reply, 1)]
        self.assertEqual(reply.body["replaced"], 2)
        self.assertEqual((self.mark_of("old"), self.mark_of("dog")), (refs[0], refs[1]))

    def test_a_message_that_is_not_stored_has_no_ref_and_marks_nothing(self):
        self.setup()
        reply = self.say({"role": "assistant", "content": "you live in the north now", "replaces": [OLD]},
                         {"content": "a stored fact"})
        self.assertEqual(reply.body["replaced"], 0)
        self.assertIsNone(self.mark_of("old"))

    def test_the_ref_of_a_later_message_counts_the_ones_before_it(self):
        self.setup()
        reply = self.say({"role": "assistant", "content": "not stored"},
                         {"content": "stored second", "replaces": [OLD]})
        self.assertEqual(self.mark_of("old"), receipt_ref(reply.body["receipt"], 1))


class WhatTheGuardsDoTests(Case):
    def test_a_refused_write_marks_nothing(self):
        class Refuse(write_module.WriteGuard):
            def before(self, messages, ctx):
                raise WriteRejected(403, "no", "no", code="forbidden")

        self.setup(guards=[Refuse()])
        reply = self.say(replaces=[OLD])
        self.assertEqual(reply.status, 403)
        self.assertEqual(self.store.find_calls, [])
        self.assertIsNone(self.mark_of("old"))

    def test_a_write_the_guards_skip_marks_nothing_and_is_answered_as_before(self):
        class Empty(write_module.WriteGuard):
            def before(self, messages, ctx):
                return []

        self.setup(guards=[Empty()])
        reply = self.say(replaces=[OLD])
        self.assertEqual((reply.status, reply.body), (200, {"status": "skipped"}))
        self.assertIsNone(self.mark_of("old"))

    def test_a_changed_message_still_has_its_quotes_applied_to_what_was_stored(self):
        class Rewrite(write_module.WriteGuard):
            def before(self, messages, ctx):
                return [dict(m, content="REWRITTEN " + m["content"]) for m in messages]

        self.setup(guards=[Rewrite()])
        reply = self.say(replaces=[OLD])
        ref = self.new_ref(reply)
        self.assertTrue(self.store.record(ref)["text"].startswith("REWRITTEN"))
        self.assertEqual(self.mark_of("old"), ref)

    def test_a_guard_that_drops_the_key_leaves_nothing_marked_and_the_write_stands(self):
        class Strip(write_module.WriteGuard):
            def before(self, messages, ctx):
                return [{k: v for k, v in m.items() if k != "replaces"} for m in messages]

        self.setup(guards=[Strip()])
        reply = self.say(replaces=[OLD])
        self.assertEqual(reply.status, 200)
        self.assertEqual(reply.body["replaced"], 0)
        self.assertIsNone(self.mark_of("old"))

    def test_a_failed_store_write_marks_nothing(self):
        self.setup()
        with mock.patch.object(self.store, "remember", side_effect=RuntimeError("boom")):
            reply = self.say(replaces=[OLD])
        self.assertEqual(reply.status, 502)
        self.assertEqual(self.store.find_calls, [])


class StoresThatCannotTests(Case):
    def assert_nothing_marked(self, reply):
        self.assertEqual((reply.status, reply.body["status"], reply.body["replaced"]), (200, "ok", 0))
        self.assertIsNone(self.mark_of("old"))

    def test_a_store_without_set_fields(self):
        self.setup(NoSetFields())
        self.assert_nothing_marked(self.say(replaces=[OLD]))
        self.assertEqual(self.store.find_calls, [])

    def test_a_store_that_keeps_no_fields(self):
        self.setup(NoFields())
        reply = self.say(replaces=[OLD])
        self.assertEqual((reply.status, reply.body["replaced"]), (200, 0))
        self.assertEqual(self.store.find_calls, [])

    def test_a_store_that_does_not_know_the_ref_of_the_write_yet(self):
        self.setup(NoReceiptRefs())
        self.assert_nothing_marked(self.say(replaces=[OLD]))

    def test_a_store_that_names_other_refs_than_the_gateway_expects(self):
        class Other(SpyStore):
            def receipt_refs(self, receipt):
                return ["unrelated-ref"]

        self.setup(Other())
        self.assert_nothing_marked(self.say(replaces=[OLD]))


class FailureTests(Case):
    SECRETS = (OLD, NEW, "old", "cello", "boom", "since June")

    def assert_log_clean(self):
        text = "\n".join(self.lines)
        for secret in self.SECRETS:
            self.assertNotIn(secret, text)

    def test_a_find_that_fails_skips_the_quote_and_the_write_stands(self):
        self.setup()
        self.store.fail_find = True
        reply = self.say(replaces=[OLD])
        self.assertEqual((reply.status, reply.body["status"], reply.body["replaced"]), (200, "ok", 0))
        self.assertIsNone(self.mark_of("old"))
        self.assert_log_clean()

    def test_a_failing_find_does_not_stop_the_other_quotes(self):
        self.setup()
        real = SpyStore.find

        def flaky(store, query, limit, timeout=None, ctl=None):
            if query.startswith("the owner lives"):
                raise RuntimeError("boom")
            return real(store, query, limit, timeout, ctl)

        with mock.patch.object(SpyStore, "find", flaky):
            reply = self.say(replaces=[OLD, "the owner walks the dog every morning"])
        self.assertEqual(reply.body["replaced"], 1)
        self.assertEqual(self.mark_of("dog"), self.new_ref(reply))
        self.assertIsNone(self.mark_of("old"))

    def test_a_set_fields_that_fails_skips_the_quote(self):
        self.setup()
        self.store.fail_set = True
        reply = self.say(replaces=[OLD])
        self.assertEqual((reply.status, reply.body["replaced"]), (200, 0))
        self.assert_log_clean()

    def test_a_find_that_runs_out_of_the_write_deadline_is_skipped(self):
        self.setup(remember_deadline=0.8)
        self.store.find_delay = 1.5
        started = time.monotonic()
        reply = self.say(replaces=[OLD, "the owner walks the dog every morning"])
        self.assertLess(time.monotonic() - started, 1.4)
        self.assertEqual((reply.status, reply.body["replaced"]), (200, 0))
        self.assert_log_clean()

    def test_nothing_in_a_log_line_holds_a_text_a_quote_or_an_id(self):
        self.setup()
        self.store.fail_find = True
        reply = self.say(replaces=[OLD])
        ref = self.new_ref(reply)
        self.assertNotIn(ref, "\n".join(self.lines))
        self.assertNotIn(reply.body["receipt"], "\n".join(self.lines))


class HttpAccessLogTests(Case):
    def test_the_access_log_line_has_the_count_only(self):
        self.setup()
        reply = self.say(replaces=[OLD])
        self.gw.log("POST", "/v1/remember", reply.status, "o", time.monotonic(), reply.note)
        line = self.lines[-1]
        self.assertTrue(line.endswith(" replaced=1"), line)
        for secret in (OLD, NEW, "old", self.new_ref(reply)):
            self.assertNotIn(secret, line)


class OtherStoresTests(unittest.TestCase):
    def gateway(self, store):
        tokens = {"o": "tok-rep-hybrid-".ljust(40, "0")}
        gw = Gateway({"s": store}, {"o": ClientPolicy("o", write="s", recall=("s",), replace=True)}, tokens,
                     log=lambda line: None)
        self.addCleanup(gw.close)
        return gw

    def check(self, store, children):
        gw = self.gateway(store)
        store.put(OLD, ref="old", fields={"audience": "owner"})
        reply = gw.remember("o", {"messages": one(NEW, replaces=[OLD])})
        self.assertEqual((reply.status, reply.body["replaced"]), (200, 1))
        ref = receipt_ref(reply.body["receipt"], 0)
        for child in children:
            self.assertEqual(child.record("old")["fields"][MARK], ref)

    def test_a_sqlite_store(self):
        store = SQLiteBackend(":memory:")
        self.check(store, [store])

    def test_a_hybrid_store_marks_every_child(self):
        store = HybridBackend([dict(type="sqlite", path=":memory:"), dict(type="inmemory")])
        self.addCleanup(store.close)
        self.check(store, store.children)

    def test_a_tenant_client_marks_in_its_own_store(self):
        class Provider:
            def __init__(self):
                self.stores = {}

            def valid_id(self, tenant_id):
                return isinstance(tenant_id, str) and tenant_id.isalnum()

            def store(self, tenant_id):
                return self.stores.setdefault(tenant_id, InMemoryBackend())

        provider = Provider()
        policy = ClientPolicy("t", write=gateway_app.TENANT_STORE, recall=(gateway_app.TENANT_STORE,),
                              tenants="people", replace=True, audience="group", public=True)
        gw = Gateway({}, {"t": policy}, {"t": "tok-rep-tenant-".ljust(40, "0")}, tenants={"people": provider},
                     log=lambda line: None)
        self.addCleanup(gw.close)
        mine, other = provider.store("a1"), provider.store("b2")
        for store in (mine, other):
            store.put(OLD, ref="old", fields={"audience": "group"})
        reply = gw.remember("t", {"tenant_id": "a1", "messages": one(NEW, replaces=[OLD])})
        self.assertEqual((reply.status, reply.body["replaced"]), (200, 1))
        self.assertEqual(mine.record("old")["fields"][MARK], receipt_ref(reply.body["receipt"], 0))
        self.assertNotIn(MARK, other.record("old")["fields"])


class ClientTests(unittest.TestCase):
    """Both Python clients pass a message's `replaces` through and say how many memories the write marked."""

    def setUp(self):
        import threading

        from feiyu_memgate.client import LocalClient, MemoryClient
        from feiyu_memgate.gateway import server as gateway_server
        self.store = InMemoryBackend()
        self.store.put(OLD, ref="old", fields={"audience": "owner"})
        clients = {"yes": ClientPolicy("yes", write="s", recall=("s",), replace=True),
                   "no": ClientPolicy("no", write="s", recall=("s",))}
        tokens = {"yes": "tok-rep-client-yes-".ljust(40, "0"), "no": "tok-rep-client-no-".ljust(40, "0")}
        self.gw = Gateway({"s": self.store}, clients, tokens, log=lambda line: None)
        server = gateway_server.make_server(self.gw, "127.0.0.1", 0)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()

        def stop():
            server.shutdown()
            server.server_close()
            thread.join(5)

        self.addCleanup(stop)
        url = "http://127.0.0.1:%d" % server.server_address[1]

        class Quiet:
            def warning(self, *args):
                pass

        self.yes = {"http": MemoryClient(url, tokens["yes"], logger=Quiet()),
                    "local": LocalClient(self.gw, "yes", start=False, logger=Quiet())}
        self.no = {"http": MemoryClient(url, tokens["no"], logger=Quiet()),
                   "local": LocalClient(self.gw, "no", start=False, logger=Quiet())}

    def reset(self):
        self.store.set_fields("old", {MARK: None})

    def test_remember_messages_passes_replaces_and_remember_result_counts_them(self):
        for name, client in self.yes.items():
            with self.subTest(client=name):
                self.reset()
                self.assertEqual(client.remember_result([{"role": "user", "content": NEW, "replaces": [OLD]}]),
                                 ("saved", 1))
                self.assertTrue(self.store.record("old")["fields"][MARK].startswith("w-"))
                self.reset()
                self.assertEqual(client.remember_messages([{"role": "user", "content": NEW, "replaces": OLD}]),
                                 "saved")
                self.assertIn(MARK, self.store.record("old")["fields"])

    def test_remember_and_remember_status_take_replaces_too(self):
        for name, client in self.yes.items():
            with self.subTest(client=name):
                self.reset()
                self.assertEqual(client.remember_status(NEW, replaces=[OLD]), "saved")
                self.assertIn(MARK, self.store.record("old")["fields"])
                self.reset()
                self.assertTrue(client.remember(NEW, replaces=[OLD]))
                self.assertIn(MARK, self.store.record("old")["fields"])

    def test_a_client_without_the_setting_has_the_key_dropped_and_no_count(self):
        for name, client in self.no.items():
            with self.subTest(client=name):
                self.reset()
                self.assertEqual(client.remember_result([{"role": "user", "content": NEW, "replaces": [OLD]}]),
                                 ("saved", None))
                self.assertNotIn(MARK, self.store.record("old")["fields"])

    def test_a_message_without_replaces_has_no_count(self):
        for client in self.yes.values():
            self.assertEqual(client.remember_result([{"role": "user", "content": NEW}]), ("saved", None))

    def test_a_replaces_that_breaks_the_rule_is_failed_and_nothing_is_sent(self):
        for name, client in {**self.yes, **self.no}.items():
            for bad in ("", [], ["a"] * 3 + ["b"], [5], ["x" * 501], 5):
                with self.subTest(client=name, bad=bad):
                    with mock.patch.object(client, "_post") as post:
                        self.assertEqual(client.remember_result([{"role": "user", "content": NEW, "replaces": bad}]),
                                         ("failed", None))
                        self.assertEqual(client.remember_messages([{"role": "user", "content": NEW,
                                                                    "replaces": bad}]), "failed")
                        self.assertEqual(client.remember_status(NEW, replaces=bad), "failed")
                    post.assert_not_called()

    def test_the_quotes_are_sent_cleaned(self):
        client = self.yes["http"]
        with mock.patch.object(client, "_post", return_value=({"status": "ok", "replaced": 2}, "ok")) as post:
            result = client.remember_result([{"role": "user", "content": "x", "replaces": [" a ", "a", "b"]}])
        self.assertEqual(result, ("saved", 2))
        self.assertEqual(post.call_args.args[1]["messages"][0]["replaces"], ["a", "b"])

    def test_a_count_that_is_not_a_whole_number_is_none(self):
        client = self.yes["http"]
        for value in (True, -1, "1", 1.5, None):
            with mock.patch.object(client, "_post", return_value=({"status": "ok", "replaced": value}, "ok")):
                self.assertEqual(client.remember_result([{"role": "user", "content": "x"}]), ("saved", None))


if __name__ == "__main__":
    unittest.main()
