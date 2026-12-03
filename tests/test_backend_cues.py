"""Recall cues kept by the stores: inmemory, sqlite and the hybrid that hands them to its children.

The embedding store (cues with vectors, searched) is in test_backend_embedding_cues.py. Here: what comes back
from record() / records(), replacing and deleting, the sqlite table, reopening, and that a store with no cue
answers exactly as it did.
"""
import os
import sqlite3
import tempfile
import unittest
from unittest import mock

from feiyu_memgate.backends.base import MemoryBackend
from feiyu_memgate.backends.hybrid import HybridBackend
from feiyu_memgate.backends.inmemory import InMemoryBackend
from feiyu_memgate.backends.sqlite import SQLiteBackend
from feiyu_memgate.errors import BackendError

TEXTS = {"a": "the owner loves ice cream in the summer", "b": "the owner walks the dog every morning",
         "c": "the owner plays the cello on weekends"}
CUES = {"a": ["it is hot", "heat wave", "summer holiday"], "b": ["need some exercise"], "c": []}
QUERIES = ("ice cream", "the owner", "dog morning", "cello weekends", "nothing here at all", "owner")


def hits_of(store, query):
    return [(h.ref, h.score, h.text, h.date, dict(h.fields)) for h in store.find(query, 10)]


class CueStoreTests:
    """The checks every store that keeps cues must pass; a subclass says how to open one."""

    def open(self, **options):
        raise NotImplementedError

    def fill(self, store, with_cues=True):
        for ref, text in TEXTS.items():
            store.put(text, ref=ref, date="2026-01-0" + str(1 + "abc".index(ref)),
                      cues=CUES[ref] if with_cues else None)

    def test_the_store_declares_it(self):
        self.assertIs(self.open().stores_cues, True)
        self.assertIs(MemoryBackend.stores_cues, False)

    def test_cues_come_back_in_order_from_record_and_records(self):
        store = self.open()
        self.fill(store)
        self.assertEqual(store.record("a")["cues"], ["it is hot", "heat wave", "summer holiday"])
        self.assertEqual(store.record("b")["cues"], ["need some exercise"])
        rows = {r["ref"]: r for r in store.records()}
        self.assertEqual(rows["a"]["cues"], ["it is hot", "heat wave", "summer holiday"])
        self.assertEqual(rows["b"]["cues"], ["need some exercise"])
        self.assertEqual(set(rows), set(TEXTS))

    def test_a_record_without_cues_has_no_cues_key(self):
        store = self.open()
        self.fill(store)
        self.assertNotIn("cues", store.record("c"))
        self.assertEqual({r["ref"] for r in store.records() if "cues" in r}, {"a", "b"})
        self.assertEqual(set(store.record("c")), {"ref", "text", "date", "fields"})

    def test_cues_are_cleaned_like_a_request_does(self):
        store = self.open()
        store.put("x y z", ref="r", cues=[" one ", "two", "one"])
        self.assertEqual(store.record("r")["cues"], ["one", "two"])

    def test_bad_cues_are_refused_and_nothing_is_stored(self):
        store = self.open()
        for value in ("hot", ["a"] * 7 + ["b"], [5], [""], ["x" * 61]):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    store.put("x y z", ref="bad", cues=value)
        self.assertEqual(list(store.records()), [])

    def test_replacing_a_ref_replaces_its_cues_and_none_given_clears_them(self):
        store = self.open()
        store.put("old wording", ref="r", cues=["one", "two"])
        store.put("new wording", ref="r", cues=["three"])
        self.assertEqual(store.record("r")["cues"], ["three"])
        store.put("newest wording", ref="r")
        self.assertNotIn("cues", store.record("r"))
        store.put("again", ref="r", cues=["four"])
        store.put("again", ref="r", cues=[])
        self.assertNotIn("cues", store.record("r"))

    def test_delete_takes_the_cues_along(self):
        store = self.open()
        self.fill(store)
        self.assertTrue(store.delete("a"))
        with self.assertRaises(KeyError):
            store.record("a")
        store.put("back again", ref="a")  # a new memory under the same ref does not inherit anything
        self.assertNotIn("cues", store.record("a"))
        self.assertEqual(store.record("b")["cues"], ["need some exercise"])

    def test_remember_keeps_the_cues_of_a_message(self):
        store = self.open()
        receipt = store.remember([{"role": "user", "content": TEXTS["a"], "cues": ["it is hot", "summer"]},
                                  {"role": "user", "content": TEXTS["b"]}])
        first, second = receipt + "-0", receipt + "-1"
        self.assertEqual(store.record(first)["cues"], ["it is hot", "summer"])
        self.assertNotIn("cues", store.record(second))

    def test_a_cancelled_remember_keeps_no_cue(self):
        store = self.open()
        ctl = mock.Mock(cancelled=True)
        with self.assertRaises(BackendError):
            store.remember([{"role": "user", "content": TEXTS["a"], "cues": ["it is hot"]}], ctl=ctl)
        self.assertEqual(list(store.records()), [])

    def test_search_ignores_cues_when_use_cues_is_false(self):
        # the stores search by cues now (test_backend_cue_search.py); use_cues=False is the text alone
        with_cues, without = self.open(use_cues=False), self.open()
        self.fill(with_cues)
        self.fill(without, with_cues=False)
        for query in QUERIES + ("it is hot", "heat wave", "need some exercise"):
            with self.subTest(query=query):
                self.assertEqual(hits_of(with_cues, query), hits_of(without, query))
        self.assertEqual(hits_of(with_cues, "it is hot"), [])

    def test_the_other_fields_of_a_record_are_not_disturbed(self):
        store = self.open()
        store.put("x y z", ref="r", date="2026-02-03", fields={"kind": "event", "audience": "owner"}, cues=["one"])
        self.assertEqual(store.record("r"), {"ref": "r", "text": "x y z", "date": "2026-02-03",
                                             "fields": {"kind": "event", "audience": "owner"}, "cues": ["one"]})


class InMemoryCueTests(CueStoreTests, unittest.TestCase):
    def open(self, **options):
        return InMemoryBackend(**options)

    def test_seeded_memories_have_no_cues(self):
        store = InMemoryBackend(memories=["one two three"])
        self.assertTrue(all("cues" not in r for r in store.records()))


class SQLiteCueTests(CueStoreTests, unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = os.path.join(self._tmp.name, "mem.db")

    def open(self, **options):
        store = SQLiteBackend(":memory:", **options)
        self.addCleanup(store.close)
        return store

    def open_file(self, **options):
        store = SQLiteBackend(self.path, **options)
        self.addCleanup(store.close)
        return store

    def rows(self, sql="SELECT ref, n, text FROM cues ORDER BY ref, n"):
        db = sqlite3.connect(self.path)
        try:
            return db.execute(sql).fetchall()
        finally:
            db.close()

    def test_the_table_is_made_with_the_documented_shape(self):
        self.open_file().close()
        sql = self.rows("SELECT sql FROM sqlite_master WHERE name = 'cues'")[0][0]
        normal = " ".join(sql.split()).replace("( ", "(").replace(" )", ")")
        self.assertIn("CREATE TABLE cues (ref TEXT NOT NULL, n INTEGER NOT NULL, text TEXT NOT NULL, "
                      "PRIMARY KEY (ref, n)) WITHOUT ROWID", normal.replace("IF NOT EXISTS ", ""))

    def test_no_index_marker_changes(self):
        store = self.open_file()
        store.put("x y z", ref="r", cues=["one"])
        store.close()
        info = dict(self.rows("SELECT key, value FROM info"))
        self.assertEqual(info["gram_scheme"], "3")
        self.assertEqual(info["record_version"], "2")
        self.assertEqual(set(info), {"gram_scheme", "record_version"})

    def test_rows_are_kept_in_step_with_put_replace_and_delete(self):
        store = self.open_file()
        store.put("one two three", ref="r", cues=["a", "b", "c"])
        store.put("four five six", ref="s", cues=["d"])
        self.assertEqual(self.rows(), [("r", 0, "a"), ("r", 1, "b"), ("r", 2, "c"), ("s", 0, "d")])
        store.put("one two three", ref="r", cues=["z"])
        self.assertEqual(self.rows(), [("r", 0, "z"), ("s", 0, "d")])
        store.put("one two three", ref="r")
        self.assertEqual(self.rows(), [("s", 0, "d")])
        store.delete("s")
        self.assertEqual(self.rows(), [])

    def test_a_failed_put_leaves_the_old_cues(self):
        store = self.open_file()
        store.put("one two three", ref="r", cues=["a"])
        with self.assertRaises(ValueError):
            store.put("one two three", ref="r", cues=["x" * 61])
        self.assertEqual(self.rows(), [("r", 0, "a")])

    def test_remember_writes_memories_and_cues_in_one_transaction(self):
        store = self.open_file()
        real = store._insert
        calls = []

        def failing(*args, **kwargs):
            calls.append(args[0])
            if len(calls) == 2:
                raise RuntimeError("boom")
            return real(*args, **kwargs)

        with mock.patch.object(store, "_insert", failing):
            with self.assertRaises(RuntimeError):
                store.remember([{"role": "user", "content": "one two three", "cues": ["a"]},
                                {"role": "user", "content": "four five six", "cues": ["b"]}])
        self.assertEqual(self.rows(), [])
        self.assertEqual(list(store.records()), [])

    def test_cues_survive_a_close_and_reopen(self):
        store = self.open_file()
        self.fill(store)
        store.close()
        again = self.open_file()
        self.assertIs(again.stores_cues, True)
        self.assertEqual(again.record("a")["cues"], CUES["a"])
        self.assertEqual({r["ref"]: r.get("cues") for r in again.records()},
                         {"a": CUES["a"], "b": CUES["b"], "c": None})

    def test_a_read_only_open_sees_the_cues_of_a_file_that_has_them(self):
        store = self.open_file()
        self.fill(store)
        store.close()
        reader = self.open_file(writable=False)
        self.assertIs(reader.stores_cues, True)
        self.assertEqual(reader.record("b")["cues"], CUES["b"])

    def test_a_read_only_open_of_a_file_without_the_table_has_no_cues_and_changes_nothing(self):
        store = self.open_file()
        self.fill(store, with_cues=False)
        store.close()
        db = sqlite3.connect(self.path)
        db.execute("DROP TABLE cues")
        db.commit()
        db.close()
        reader = self.open_file(writable=False)
        self.assertIs(reader.stores_cues, False)
        self.assertEqual(sorted(r["ref"] for r in reader.records()), ["a", "b", "c"])
        self.assertTrue(all("cues" not in r for r in reader.records()))
        self.assertNotIn("cues", reader.record("a"))
        self.assertEqual(self.rows("SELECT name FROM sqlite_master WHERE name = 'cues'"), [])

    def test_a_writable_open_makes_the_table_of_an_older_file(self):
        store = self.open_file()
        self.fill(store, with_cues=False)
        store.close()
        db = sqlite3.connect(self.path)
        db.execute("DROP TABLE cues")
        db.commit()
        db.close()
        again = self.open_file()
        self.assertIs(again.stores_cues, True)
        again.put("new memory text", ref="n", cues=["x"])
        self.assertEqual(again.record("n")["cues"], ["x"])
        self.assertNotIn("cues", again.record("a"))

    def test_a_file_written_with_cues_is_searched_with_todays_scoring_when_cues_are_off(self):
        with_cues = self.open_file()
        self.fill(with_cues)
        other = os.path.join(self._tmp.name, "plain.db")
        plain = SQLiteBackend(other)
        self.addCleanup(plain.close)
        self.fill(plain, with_cues=False)
        with_cues.close()
        again = self.open_file(use_cues=False)
        for query in QUERIES:
            with self.subTest(query=query):
                self.assertEqual(hits_of(again, query), hits_of(plain, query))

    def test_an_older_version_that_knows_nothing_of_the_table_still_reads_the_file(self):
        store = self.open_file()
        self.fill(store)
        store.close()
        db = sqlite3.connect(self.path)
        try:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM memories").fetchone()[0], 3)
            db.execute("DELETE FROM memories WHERE ref = 'a'")  # what an older version's delete does
            db.commit()
        finally:
            db.close()
        again = self.open_file()
        self.assertEqual(sorted(r["ref"] for r in again.records()), ["b", "c"])


class HybridCueTests(unittest.TestCase):
    def make(self, *children, **options):
        be = HybridBackend(list(children) or [dict(type="sqlite", path=":memory:", **options),
                                              dict(type="inmemory", **options)])
        self.addCleanup(be.close)
        return be

    def test_it_keeps_cues_when_every_child_does(self):
        self.assertIs(self.make().stores_cues, True)

    def test_a_child_without_cues_makes_the_hybrid_say_no_and_gets_none(self):
        class Old(InMemoryBackend):
            stores_cues = False

            def put(self, text, ref=None, date=None, fields=None):  # the signature before cues existed
                return super().put(text, ref=ref, date=date, fields=fields)

        with mock.patch("feiyu_memgate.backends.hybrid.registry.create", side_effect=lambda kind, spec: spec):
            be = HybridBackend([Old(), InMemoryBackend()])
        self.addCleanup(be.close)
        self.assertIs(be.stores_cues, False)
        be.put("one two three", ref="r", cues=["a"])  # the old child is called as before, the other keeps them
        self.assertEqual(be.children[1].record("r")["cues"], ["a"])
        self.assertNotIn("cues", be.children[0].record("r"))

    def test_put_and_remember_hand_the_cues_to_every_child(self):
        be = self.make()
        be.put("one two three", ref="r", cues=["a", "b"])
        be.put_many([{"text": "four five six", "ref": "s", "cues": ["c"]}, "seven eight nine"])
        receipt = be.remember([{"role": "user", "content": "ten eleven twelve", "cues": ["d"]}])
        for child in be.children:
            self.assertEqual(child.record("r")["cues"], ["a", "b"])
            self.assertEqual(child.record("s")["cues"], ["c"])
            self.assertEqual(child.record(receipt + "-0")["cues"], ["d"])
        self.assertEqual(be.record("r")["cues"], ["a", "b"])
        self.assertEqual({r["ref"]: r.get("cues") for r in be.records()}["s"], ["c"])

    def test_delete_goes_to_every_child_and_replacing_replaces(self):
        be = self.make()
        be.put("one two three", ref="r", cues=["a"])
        be.put("one two three", ref="r", cues=["b"])
        for child in be.children:
            self.assertEqual(child.record("r")["cues"], ["b"])
        be.delete("r")
        for child in be.children:
            with self.assertRaises(KeyError):
                child.record("r")

    def test_no_cues_no_change_for_the_hybrid(self):
        plain, cued = self.make(), self.make(use_cues=False)  # the children search by cues unless told not to
        for be, cues in ((plain, None), (cued, ["it is hot"])):
            be.put("the owner loves ice cream", ref="a", cues=cues)
            be.put("the owner walks the dog", ref="b")
        for query in ("ice cream", "owner dog", "it is hot"):
            self.assertEqual(hits_of(plain, query), hits_of(cued, query))


if __name__ == "__main__":
    unittest.main()
