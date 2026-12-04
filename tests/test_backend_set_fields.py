"""The record field `superseded_by` and the store capability set_fields(ref, changes).

The field is the last of model.FIELDS; set_fields changes named fields of one stored memory and nothing else (text,
date, cues, vectors and index stay). The rules are the same on the four stores that keep fields, and the files that
were made before the field existed are opened as they were: a writable one gets the column, a read-only one keeps
every field it had and simply has no marks.
"""
import os
import sqlite3
import tempfile
import unittest
from unittest import mock

from feiyu_memgate import model
from feiyu_memgate.backends.hybrid import HybridBackend
from feiyu_memgate.backends.inmemory import InMemoryBackend
from feiyu_memgate.backends.sqlite import SQLiteBackend
from feiyu_memgate.errors import BackendError
from tests.test_backend_embedding import EmbeddingTestBase

TEXTS = {"a": "the owner lives in the south of town", "b": "the owner moved to the north of town",
         "c": "the owner plays the cello on weekends"}
DATES = {"a": "2026-01-01", "b": "2026-06-01", "c": None}
FIELDS = {"a": {"kind": "event", "audience": "owner"}, "b": {"audience": "owner"}, "c": {"speaker": "owner"}}
CUES = {"a": ["where the owner sleeps"], "b": [], "c": []}
QUERIES = ("south of town", "north of town", "the owner", "cello weekends", "where the owner sleeps")
MARK = "superseded_by"


def fill(store):
    for ref, text in TEXTS.items():
        store.put(text, ref=ref, date=DATES[ref], fields=FIELDS[ref], cues=CUES[ref])


def answers(store):
    return {q: [(h.ref, h.score, h.text, h.date, dict(h.fields), dict(h.meta)) for h in store.find(q, 10)]
            for q in QUERIES}


def records(store):
    return sorted(store.records(), key=lambda r: r["ref"])


class FieldRuleTests(unittest.TestCase):
    def test_superseded_by_is_the_last_field_and_not_a_request_field(self):
        self.assertEqual(model.FIELDS[-1], MARK)
        self.assertEqual(model.FIELDS[:7], ("speaker", "about", "channel", "audience", "origin", "event_date", "kind"))
        self.assertNotIn(MARK, model.REQUEST_FIELDS)

    def test_clean_fields_keeps_it_as_a_short_non_empty_string(self):
        self.assertEqual(model.clean_fields({MARK: "w-1-0"}), {MARK: "w-1-0"})
        self.assertEqual(model.clean_fields({MARK: None}), {})
        for bad in ("", 5, ["x"], "x" * (model.MAX_FIELD + 1)):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    model.clean_fields({MARK: bad})
        self.assertEqual(model.clean_fields({MARK: "x" * model.MAX_FIELD}), {MARK: "x" * model.MAX_FIELD})

    def test_a_client_may_list_it_in_its_fields_setting(self):
        from feiyu_memgate import config
        policy = config.client_policy("c", {"recall": [], "fields": [MARK]})
        self.assertEqual(policy.fields, (MARK,))


class SetFieldsChecks:
    """What a store has to do; a subclass says how to open one."""

    def open(self, **options):
        raise NotImplementedError

    def test_it_sets_the_named_field_and_nothing_else(self):
        store = self.open()
        fill(store)
        before = store.record("a")
        self.assertIs(store.set_fields("a", {MARK: "b"}), True)
        after = store.record("a")
        self.assertEqual(after["fields"], dict(before["fields"], **{MARK: "b"}))
        self.assertEqual({k: v for k, v in after.items() if k != "fields"},
                         {k: v for k, v in before.items() if k != "fields"})
        self.assertNotIn(MARK, store.record("b")["fields"])  # the others are not touched
        hits = {h.ref: h for h in store.find("south of town", 10)}
        self.assertEqual(hits["a"].fields[MARK], "b")

    def test_none_removes_the_field_and_unnamed_fields_stay(self):
        store = self.open()
        fill(store)
        store.set_fields("a", {MARK: "b"})
        self.assertIs(store.set_fields("a", {MARK: None}), True)
        self.assertEqual(store.record("a")["fields"], FIELDS["a"])

    def test_several_fields_at_once_and_a_field_that_is_not_there_is_fine_to_remove(self):
        store = self.open()
        fill(store)
        self.assertIs(store.set_fields("c", {MARK: "b", "kind": "plan", "about": None}), True)
        self.assertEqual(store.record("c")["fields"], {"speaker": "owner", "kind": "plan", MARK: "b"})
        self.assertIs(store.set_fields("c", {MARK: None, "channel": None}), True)
        self.assertEqual(store.record("c")["fields"], {"speaker": "owner", "kind": "plan"})

    def test_a_missing_memory_gives_false_and_changes_nothing(self):
        store = self.open()
        fill(store)
        before = (answers(store), records(store))
        self.assertIs(store.set_fields("nope", {MARK: "b"}), False)
        self.assertEqual((answers(store), records(store)), before)

    def test_text_date_cues_and_search_are_untouched(self):
        changed, fresh = self.open(), self.open()
        fill(changed)
        fill(fresh)
        changed.set_fields("a", {MARK: "b"})
        for ref in ("b", "c"):
            self.assertEqual(changed.record(ref), fresh.record(ref))
        a, f = changed.record("a"), fresh.record("a")
        self.assertEqual((a["text"], a["date"], a["cues"]), (f["text"], f["date"], f["cues"]))
        gone = {q: [(h.ref, h.score, h.text) for h in changed.find(q, 10)] for q in QUERIES}
        kept = {q: [(h.ref, h.score, h.text) for h in fresh.find(q, 10)] for q in QUERIES}
        self.assertEqual(gone, kept)

    def test_a_unknown_field_or_a_bad_value_is_refused_and_nothing_changes(self):
        store = self.open()
        fill(store)
        before = records(store)
        for changes in ({"colour": "red"}, {MARK: ""}, {MARK: 5}, {MARK: "x" * (model.MAX_FIELD + 1)},
                        {"kind": "plan", "colour": "red"}, "superseded_by", None, {5: "x"}):
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):
                    store.set_fields("a", changes)
        self.assertEqual(records(store), before)

    def test_a_read_only_store_refuses(self):
        store = self.open(writable=False)
        with self.assertRaises(PermissionError):
            store.set_fields("a", {MARK: "b"})

    def test_it_takes_timeout_and_ctl(self):
        store = self.open()
        fill(store)
        self.assertIs(store.set_fields("a", {MARK: "b"}, timeout=5.0, ctl=None), True)


class InMemorySetFieldsTests(SetFieldsChecks, unittest.TestCase):
    def open(self, **options):
        return InMemoryBackend(**options)


class SQLiteSetFieldsTests(SetFieldsChecks, unittest.TestCase):
    def open(self, **options):
        store = SQLiteBackend(":memory:", **options)
        self.addCleanup(store.close)
        return store

    def test_a_store_that_keeps_no_fields_refuses(self):
        store = self.open()
        store.stores_fields = False
        with self.assertRaises(PermissionError):
            store.set_fields("a", {MARK: "b"})

    def test_a_file_store_keeps_the_mark_after_reopening(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "mem.db")
            store = SQLiteBackend(path)
            try:
                fill(store)
                store.set_fields("a", {MARK: "b"})
            finally:
                store.close()
            again = SQLiteBackend(path)
            try:
                self.assertEqual(again.record("a")["fields"][MARK], "b")
            finally:
                again.close()


def legacy_file(path):
    """A store file as the version before the field wrote it: the memories table has the seven older field columns
    and no `superseded_by`."""
    store = SQLiteBackend(path)
    try:
        fill(store)
    finally:
        store.close()
    db = sqlite3.connect(path)
    try:
        db.executescript("""
            CREATE TABLE memories_old (ref TEXT PRIMARY KEY, text TEXT NOT NULL, created_at INTEGER NOT NULL,
                date TEXT, speaker TEXT, about TEXT, channel TEXT, audience TEXT, origin TEXT, event_date TEXT,
                kind TEXT);
            INSERT INTO memories_old SELECT ref, text, created_at, date, speaker, about, channel, audience, origin,
                event_date, kind FROM memories;
            DROP TABLE memories;
            ALTER TABLE memories_old RENAME TO memories;
        """)
        db.commit()
    finally:
        db.close()


def columns(path):
    db = sqlite3.connect(path)
    try:
        return [row[1] for row in db.execute("PRAGMA table_info(memories)")]
    finally:
        db.close()


class LegacyFileTests(unittest.TestCase):
    def test_a_writable_open_adds_the_column_and_keeps_the_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "old.db")
            legacy_file(path)
            self.assertNotIn(MARK, columns(path))
            store = SQLiteBackend(path)
            try:
                self.assertIn(MARK, columns(path))
                self.assertTrue(store.stores_fields)
                self.assertEqual(len(records(store)), 3)
                self.assertEqual(store.record("a")["fields"], FIELDS["a"])
                self.assertEqual(store.record("a")["text"], TEXTS["a"])
                self.assertIs(store.set_fields("a", {MARK: "b"}), True)
                self.assertEqual(store.record("a")["fields"][MARK], "b")
            finally:
                store.close()

    def test_a_read_only_open_keeps_every_older_field_and_has_no_marks(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "old.db")
            legacy_file(path)
            store = SQLiteBackend(path, writable=False)
            try:
                self.assertNotIn(MARK, columns(path))  # a read-only open changes nothing
                self.assertTrue(store.stores_fields)
                self.assertEqual(store.record("a")["fields"], FIELDS["a"])
                self.assertEqual(store.record("c")["fields"], {"speaker": "owner"})
                hits = {h.ref: h for h in store.find("south of town", 10)}
                self.assertEqual(hits["a"].fields, FIELDS["a"])
                self.assertEqual([h.ref for h in store.dated("2026-01-01", "2026-12-31", 10)], ["b", "a"])
                self.assertEqual(store.dated("2026-01-01", "2026-12-31", 10)[1].fields, FIELDS["a"])
                with self.assertRaises(PermissionError):
                    store.set_fields("a", {MARK: "b"})
            finally:
                store.close()

    def test_an_embedding_file_made_before_the_field_opens_both_ways(self):
        from tests.test_backend_embedding import FakeEmbeddingServer
        server = FakeEmbeddingServer()
        self.addCleanup(server.stop)
        with tempfile.TemporaryDirectory() as tmp:
            from feiyu_memgate.backends.embedding import EmbeddingBackend
            path = os.path.join(tmp, "v.db")
            first = EmbeddingBackend(path, server.url, "fake-model")
            try:
                for ref, text in TEXTS.items():
                    first.put(text, ref=ref, date=DATES[ref], fields=FIELDS[ref])
            finally:
                first.close()
            db = sqlite3.connect(path)
            try:
                db.executescript("""
                    CREATE TABLE m2 (ref TEXT PRIMARY KEY, text TEXT NOT NULL, created_at INTEGER NOT NULL, date TEXT,
                        vector BLOB NOT NULL, speaker TEXT, about TEXT, channel TEXT, audience TEXT, origin TEXT,
                        event_date TEXT, kind TEXT);
                    INSERT INTO m2 SELECT ref, text, created_at, date, vector, speaker, about, channel, audience,
                        origin, event_date, kind FROM memories;
                    DROP TABLE memories;
                    ALTER TABLE m2 RENAME TO memories;
                """)
                db.commit()
            finally:
                db.close()
            reader = EmbeddingBackend(path, server.url, "fake-model", writable=False)
            try:
                self.assertTrue(reader.stores_fields)
                self.assertEqual(reader.record("a")["fields"], FIELDS["a"])
                self.assertEqual([h.fields for h in reader.find("south of town", 5) if h.ref == "a"], [FIELDS["a"]])
            finally:
                reader.close()
            writer = EmbeddingBackend(path, server.url, "fake-model")
            try:
                self.assertIn(MARK, columns(path))
                self.assertEqual(writer.record("a")["fields"], FIELDS["a"])
                self.assertIs(writer.set_fields("a", {MARK: "b"}), True)
                self.assertEqual(writer.record("a")["fields"][MARK], "b")
            finally:
                writer.close()


class EmbeddingSetFieldsTests(EmbeddingTestBase, SetFieldsChecks):
    def open(self, path=None, **options):
        return EmbeddingTestBase.open(
            self, path or os.path.join(self._tmp.name, "v%d.db" % len(os.listdir(self._tmp.name))), **options)

    def test_no_request_to_the_embedding_service_and_the_vectors_stay(self):
        store = self.open()
        fill(store)
        store.find("south of town", 5)
        sent = len(self.server.requests)
        vectors = store._db.execute("SELECT ref, vector FROM memories ORDER BY ref").fetchall()
        store.set_fields("a", {MARK: "b"})
        self.assertEqual(len(self.server.requests), sent)
        self.assertEqual(store._db.execute("SELECT ref, vector FROM memories ORDER BY ref").fetchall(), vectors)

    def test_search_answers_the_same_apart_from_the_mark(self):
        store, fresh = self.open(), self.open()
        fill(store)
        fill(fresh)
        store.set_fields("a", {MARK: "b"})
        marked = {q: [(h.ref, h.score) for h in store.find(q, 10)] for q in QUERIES}
        plain = {q: [(h.ref, h.score) for h in fresh.find(q, 10)] for q in QUERIES}
        self.assertEqual(marked, plain)


class HybridSetFieldsTests(SetFieldsChecks, unittest.TestCase):
    def open(self, **options):
        be = HybridBackend([dict(type="sqlite", path=":memory:", **options), dict(type="inmemory", **options)],
                           writable=options.get("writable", True))
        self.addCleanup(be.close)
        return be

    def test_every_child_that_keeps_fields_gets_the_change(self):
        be = self.open()
        fill(be)
        self.assertIs(be.set_fields("a", {MARK: "b"}), True)
        for child in be.children:
            self.assertEqual(child.record("a")["fields"][MARK], "b")

    def test_a_child_that_fails_gets_the_others_put_back_and_the_call_fails(self):
        be = self.open()
        fill(be)
        with mock.patch.object(be.children[1], "set_fields", side_effect=RuntimeError("boom")):
            with self.assertRaises(BackendError):
                be.set_fields("a", {MARK: "b"})
        for child in be.children:
            self.assertEqual(child.record("a")["fields"], FIELDS["a"])

    def test_a_child_that_keeps_no_fields_is_left_alone(self):
        class Plain(InMemoryBackend):
            stores_fields = False

            def set_fields(self, ref, changes, timeout=None, ctl=None):
                raise AssertionError("must not be called")

        with mock.patch("feiyu_memgate.backends.hybrid.registry.create", side_effect=lambda kind, spec: spec):
            be = HybridBackend([InMemoryBackend(), Plain()])
        self.addCleanup(be.close)
        fill(be)
        self.assertIs(be.set_fields("a", {MARK: "b"}), True)
        self.assertEqual(be.children[0].record("a")["fields"][MARK], "b")

    def test_a_hybrid_with_no_child_that_keeps_fields_refuses(self):
        class Plain(InMemoryBackend):
            stores_fields = False

        with mock.patch("feiyu_memgate.backends.hybrid.registry.create", side_effect=lambda kind, spec: spec):
            be = HybridBackend([Plain(), Plain()])
        self.addCleanup(be.close)
        with self.assertRaises(PermissionError):
            be.set_fields("a", {MARK: "b"})

    def test_a_missing_memory_is_false_in_every_child(self):
        be = self.open()
        self.assertIs(be.set_fields("nope", {MARK: "b"}), False)


if __name__ == "__main__":
    unittest.main()
