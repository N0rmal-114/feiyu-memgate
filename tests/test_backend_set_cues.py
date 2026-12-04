"""set_cues(ref, cues): replace the recall cues of one stored memory, on the four stores that keep cues.

The rule every store has to meet: after set_cues the store answers exactly as a store that was filled by put()
with the new cues would (search results, record(), and for the files the cue tables).
"""
import os
import sqlite3
import tempfile
import unittest
from unittest import mock

from feiyu_memgate.backends.hybrid import HybridBackend
from feiyu_memgate.backends.inmemory import InMemoryBackend
from feiyu_memgate.backends.sqlite import SQLiteBackend
from feiyu_memgate.errors import BackendError
from tests.test_backend_embedding import EmbeddingTestBase

TEXTS = {"a": "the owner loves ice cream in the summer", "b": "the owner walks the dog every morning",
         "c": "the owner plays the cello on weekends"}
DATES = {"a": "2026-01-01", "b": "2026-01-02", "c": None}
FIELDS = {"a": {"kind": "event", "audience": "owner"}, "b": {}, "c": {"speaker": "owner"}}
OLD = {"a": ["it is hot", "heat wave"], "b": ["need some exercise"], "c": []}
QUERIES = ("ice cream", "the owner", "dog morning", "cello weekends", "it is hot", "heat wave", "cold snow",
           "need some exercise", "winter holiday", "owner", "holiday")
NEW = ["winter holiday", "cold snow", "the owner"]


def fill(store, cues):
    for ref, text in TEXTS.items():
        store.put(text, ref=ref, date=DATES[ref], fields=FIELDS[ref], cues=cues.get(ref))


def answers(store):
    return {q: [(h.ref, h.score, h.text, h.date, dict(h.fields), dict(h.meta)) for h in store.find(q, 10)]
            for q in QUERIES}


def records(store):
    return sorted(store.records(), key=lambda r: r["ref"])


class SetCuesChecks:
    """What a store has to do; a subclass says how to open one and how to read its internals."""

    def open(self, **options):
        raise NotImplementedError

    def test_it_replaces_the_cues_and_nothing_else(self):
        store = self.open()
        fill(store, OLD)
        before = store.record("a")
        self.assertIs(store.set_cues("a", NEW), True)
        after = store.record("a")
        self.assertEqual(after["cues"], NEW)
        self.assertEqual({k: v for k, v in after.items() if k != "cues"},
                         {k: v for k, v in before.items() if k != "cues"})
        self.assertEqual(store.record("b")["cues"], OLD["b"])  # the others are not touched
        self.assertNotIn("cues", store.record("c"))

    def test_a_missing_memory_gives_false_and_changes_nothing(self):
        store = self.open()
        fill(store, OLD)
        before = (answers(store), records(store))
        self.assertIs(store.set_cues("nope", NEW), False)
        self.assertEqual((answers(store), records(store)), before)

    def test_an_empty_list_or_none_removes_all_cues(self):
        for empty in ([], None):
            with self.subTest(empty=empty):
                store = self.open()
                fill(store, OLD)
                self.assertIs(store.set_cues("a", empty), True)
                self.assertNotIn("cues", store.record("a"))
                self.assertEqual(store.record("a")["text"], TEXTS["a"])

    def test_it_can_give_cues_to_a_memory_that_had_none(self):
        store = self.open()
        fill(store, OLD)
        self.assertIs(store.set_cues("c", ["weekend music"]), True)
        self.assertEqual(store.record("c")["cues"], ["weekend music"])

    def test_the_cues_are_cleaned_like_put_does_and_bad_ones_refused(self):
        store = self.open()
        fill(store, OLD)
        store.set_cues("a", [" one ", "two", "one"])
        self.assertEqual(store.record("a")["cues"], ["one", "two"])
        for value in ("hot", ["a"] * 7 + ["b"], [5], [""], ["x" * 61]):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    store.set_cues("a", value)
        self.assertEqual(store.record("a")["cues"], ["one", "two"])

    def test_the_store_ends_as_a_fresh_put_of_the_same_memory(self):
        changed, fresh = self.open(), self.open()
        fill(changed, OLD)
        fill(fresh, dict(OLD, a=NEW))
        changed.set_cues("a", NEW)
        self.assertEqual(answers(changed), answers(fresh))
        self.assertEqual(records(changed), records(fresh))
        self.assertEqual(self.index_of(changed), self.index_of(fresh))

    def test_removing_all_cues_ends_as_a_fresh_put_without_them(self):
        changed, fresh = self.open(), self.open()
        fill(changed, OLD)
        fill(fresh, dict(OLD, a=[]))
        changed.set_cues("a", [])
        self.assertEqual(answers(changed), answers(fresh))
        self.assertEqual(records(changed), records(fresh))
        self.assertEqual(self.index_of(changed), self.index_of(fresh))

    def test_setting_the_same_cues_again_changes_nothing(self):
        changed, fresh = self.open(), self.open()
        fill(changed, OLD)
        fill(fresh, OLD)
        changed.set_cues("a", OLD["a"])
        self.assertEqual(answers(changed), answers(fresh))
        self.assertEqual(self.index_of(changed), self.index_of(fresh))

    def test_a_read_only_store_refuses(self):
        store = self.open(writable=False)
        with self.assertRaises(PermissionError):
            store.set_cues("a", NEW)

    def test_a_store_that_keeps_no_cues_refuses(self):
        store = self.open()
        store.stores_cues = False
        with self.assertRaises(PermissionError):
            store.set_cues("a", NEW)

    def index_of(self, store):
        """What the store keeps besides the records, to compare two stores (a subclass overrides it)."""
        return None


class InMemorySetCuesTests(SetCuesChecks, unittest.TestCase):
    def open(self, **options):
        return InMemoryBackend(**options)

    def index_of(self, store):
        return dict(store._cue_frequency), {r: list(c) for r, c in store._cues.items()}


class SQLiteSetCuesTests(SetCuesChecks, unittest.TestCase):
    def open(self, **options):
        store = SQLiteBackend(":memory:", **options)
        self.addCleanup(store.close)
        return store

    def index_of(self, store):
        db = store._db
        return (db.execute("SELECT ref, n, text FROM cues ORDER BY ref, n").fetchall(),
                db.execute("SELECT term, ref, n FROM cue_terms ORDER BY term, ref, n").fetchall(),
                db.execute("SELECT term, ref FROM terms ORDER BY term, ref").fetchall())

    def test_a_file_store_keeps_the_new_cues_after_reopening(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "mem.db")
            store = SQLiteBackend(path)
            try:
                fill(store, OLD)
                store.set_cues("a", NEW)
            finally:
                store.close()
            again = SQLiteBackend(path)
            try:
                self.assertEqual(again.record("a")["cues"], NEW)
                db = sqlite3.connect(path)
                try:
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM cue_terms WHERE ref = 'a' AND n = 2"
                                                ).fetchone()[0] > 0, True)
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM cue_terms WHERE term = 'hot'").fetchone()[0], 0)
                finally:
                    db.close()
            finally:
                again.close()

    def test_a_failure_in_the_middle_leaves_the_old_cues(self):
        store = self.open()
        fill(store, OLD)
        before = self.index_of(store)
        with mock.patch.object(store, "_replace_cue_terms", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                store.set_cues("a", NEW)
        self.assertEqual(self.index_of(store), before)
        self.assertEqual(store.record("a")["cues"], OLD["a"])

    def test_a_read_only_file_without_the_cue_table_refuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "mem.db")
            store = SQLiteBackend(path)
            fill(store, {})
            store.close()
            db = sqlite3.connect(path)
            db.execute("DROP TABLE cues")
            db.commit()
            db.close()
            reader = SQLiteBackend(path, writable=False)
            try:
                self.assertIs(reader.stores_cues, False)
                with self.assertRaises(PermissionError):
                    reader.set_cues("a", NEW)
            finally:
                reader.close()


class EmbeddingSetCuesTests(EmbeddingTestBase, SetCuesChecks):
    def open(self, path=None, **options):
        return EmbeddingTestBase.open(self, path or os.path.join(self._tmp.name, "v%d.db" % len(os.listdir(self._tmp.name))),
                            **options)

    def index_of(self, store):
        db = store._db
        return (db.execute("SELECT ref, n, text, vector FROM cues ORDER BY ref, n").fetchall(),
                db.execute("SELECT ref, vector FROM memories ORDER BY ref").fetchall())

    def test_only_the_new_cues_are_embedded_in_one_request(self):
        store = self.open()
        fill(store, OLD)
        sent = len(self.server.requests)
        store.set_cues("a", NEW)
        new = self.server.requests[sent:]
        self.assertEqual(len(new), 1)
        self.assertEqual(new[0]["body"]["input"], NEW)  # no text, no other memory (the generic preset has no prefix)

    def test_no_request_when_the_cues_are_removed_or_the_memory_is_missing(self):
        store = self.open()
        fill(store, OLD)
        sent = len(self.server.requests)
        store.set_cues("a", [])
        store.set_cues("nope", NEW)
        self.assertEqual(len(self.server.requests), sent)

    def test_the_cache_of_the_same_instance_follows_and_so_does_another_instance(self):
        path = os.path.join(self._tmp.name, "shared.db")
        one, other = self.open(path), self.open(path)
        fill(one, OLD)
        before = {q: [h.ref for h in one.find(q, 10)] for q in QUERIES}  # loads both caches
        other.find("owner", 5)
        one.set_cues("a", NEW)
        fresh = self.open()
        fill(fresh, dict(OLD, a=NEW))
        self.assertEqual(answers(one), answers(fresh))
        self.assertEqual(answers(other), answers(fresh))
        self.assertNotEqual(before, {q: [h.ref for h in one.find(q, 10)] for q in QUERIES})

    def test_a_failing_service_changes_nothing_and_raises_backend_error(self):
        store = self.open()
        fill(store, OLD)
        before = (answers(store), records(store), self.index_of(store))
        self.server.set("error")
        with self.assertRaises(BackendError):
            store.set_cues("a", NEW)
        self.server.set("ok")
        self.assertEqual((answers(store), records(store), self.index_of(store)), before)

    def test_a_cue_vector_of_the_wrong_size_is_refused(self):
        store = self.open()
        fill(store, OLD)
        before = self.index_of(store)
        self.server.set("ok", dims=32)
        with self.assertRaises(BackendError):
            store.set_cues("a", NEW)
        self.assertEqual(self.index_of(store), before)

    def test_with_use_cues_off_the_cues_are_still_stored(self):
        store = self.open(use_cues=False)
        fill(store, OLD)
        store.set_cues("a", NEW)
        self.assertEqual(store.record("a")["cues"], NEW)
        fresh = self.open(use_cues=False)
        fill(fresh, dict(OLD, a=NEW))
        self.assertEqual(answers(store), answers(fresh))

    def test_the_signature_takes_timeout_and_ctl(self):
        store = self.open()
        fill(store, OLD)
        self.assertIs(store.set_cues("a", NEW, timeout=5.0, ctl=None), True)


class HybridSetCuesTests(SetCuesChecks, unittest.TestCase):
    def open(self, **options):
        be = HybridBackend([dict(type="sqlite", path=":memory:", **options), dict(type="inmemory", **options)],
                           writable=options.get("writable", True))
        self.addCleanup(be.close)
        return be

    def index_of(self, store):
        return [SQLiteSetCuesTests.index_of(self, store.children[0]),
                InMemorySetCuesTests.index_of(self, store.children[1])]

    def test_every_child_gets_the_new_cues(self):
        be = self.open()
        fill(be, OLD)
        self.assertIs(be.set_cues("a", NEW), True)
        for child in be.children:
            self.assertEqual(child.record("a")["cues"], NEW)

    def test_a_missing_memory_is_false_in_every_child(self):
        be = self.open()
        self.assertIs(be.set_cues("nope", NEW), False)

    def test_a_child_that_fails_gets_the_others_put_back_and_the_call_fails(self):
        be = self.open()
        fill(be, OLD)
        with mock.patch.object(be.children[1], "set_cues", side_effect=RuntimeError("boom")):
            with self.assertRaises(BackendError):
                be.set_cues("a", NEW)
        for child in be.children:
            self.assertEqual(child.record("a")["cues"], OLD["a"])

    def test_a_child_without_set_cues_makes_the_hybrid_refuse(self):
        class Old(InMemoryBackend):
            stores_cues = False

        with mock.patch("feiyu_memgate.backends.hybrid.registry.create", side_effect=lambda kind, spec: spec):
            be = HybridBackend([Old(), InMemoryBackend()])
        self.addCleanup(be.close)
        self.assertIs(be.stores_cues, False)
        with self.assertRaises(PermissionError):
            be.set_cues("a", NEW)

    def test_a_hybrid_with_an_embedding_child_embeds_only_the_cues(self):
        from tests.test_backend_embedding import FakeEmbeddingServer
        server = FakeEmbeddingServer()
        self.addCleanup(server.stop)
        be = HybridBackend([dict(type="sqlite", path=":memory:"),
                            dict(type="embedding", path=":memory:", url=server.url, model="fake-model")])
        self.addCleanup(be.close)
        fill(be, OLD)
        sent = len(server.requests)
        self.assertIs(be.set_cues("a", NEW), True)
        new = server.requests[sent:]
        self.assertEqual([r["body"]["input"] for r in new], [NEW])
        self.assertEqual(be.record("a")["cues"], NEW)


if __name__ == "__main__":
    unittest.main()
