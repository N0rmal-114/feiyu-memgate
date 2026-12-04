"""Forgetting.forget_now(key, store, refs): archive and delete named memories at once, leaving the ledger and the
archive as a sweep would, so that `forget restore` brings a memory back."""
import unittest

from feiyu_memgate.backends.sqlite import SQLiteBackend
from tests.test_forgetting_engine import DAY, T0, EngineCase, FailingArchive, FakeStore, PlainStore, date_of


class ForgetNowTests(EngineCase):
    def store(self):
        store = FakeStore({"a": ("a text", date_of(T0 - 300 * DAY)), "b": ("b text", date_of(T0 - 2 * DAY)),
                           "c": ("c text", None)})
        self.manage("private", store)
        return store

    def test_the_named_memories_are_archived_and_deleted_and_counted(self):
        store = self.store()
        report = self.engine.forget_now("private", store, ["a", "b"])
        self.assertEqual(report, {"forgotten": 2, "missing": 0, "failed": 0})
        self.assertEqual(set(store.items), {"c"})
        self.assertEqual(self.archive.get("private", "a").text, "a text")
        self.assertEqual(self.archive.get("private", "b").text, "b text")
        self.assertIsNone(self.archive.get("private", "c"))
        self.assertEqual({e.ref for e in self.ledger.entries("private")}, {"c"})

    def test_a_ref_the_store_does_not_hold_is_counted_and_the_others_still_go(self):
        store = self.store()
        report = self.engine.forget_now("private", store, ["nope", "a", "nope2"])
        self.assertEqual(report, {"forgotten": 1, "missing": 2, "failed": 0})
        self.assertNotIn("a", store.items)
        self.assertIsNone(self.archive.get("private", "nope"))

    def test_a_repeated_ref_is_forgotten_once(self):
        store = self.store()
        self.assertEqual(self.engine.forget_now("private", store, ["a", "a"]),
                         {"forgotten": 1, "missing": 0, "failed": 0})

    def test_a_pinned_memory_is_forgotten_too_because_the_owner_said_so(self):
        store = self.store()
        self.engine.pin("private", ["a"])
        self.assertEqual(self.engine.forget_now("private", store, ["a"])["forgotten"], 1)
        self.assertNotIn("a", store.items)

    def test_a_memory_with_no_ledger_row_is_forgotten_as_well(self):
        store = FakeStore({"z": ("z text", date_of(T0))})
        self.assertEqual(self.engine.forget_now("private", store, ["z"])["forgotten"], 1)
        self.assertEqual(self.archive.get("private", "z").uses, 0)

    def test_a_failing_archive_keeps_the_memory_and_counts_it_as_failed(self):
        self.make_engine(archive=FailingArchive(":memory:"))
        store = self.store()
        self.assertEqual(self.engine.forget_now("private", store, ["a"]), {"forgotten": 0, "missing": 0, "failed": 1})
        self.assertIn("a", store.items)

    def test_a_store_that_fails_to_delete_keeps_the_memory_and_leaves_no_archive_copy(self):
        store = self.store()
        store.fail_delete = True
        self.assertEqual(self.engine.forget_now("private", store, ["a"])["failed"], 1)
        self.assertIn("a", store.items)
        self.assertIsNone(self.archive.get("private", "a"))

    def test_the_state_is_the_one_a_sweep_leaves(self):
        swept, named = self.store(), self.store()
        self.engine.sweep({"private": swept})  # only "a" is due: 300 days old
        archived_by_sweep = self.archive.get("private", "a")
        ledger_by_sweep = {e.ref for e in self.ledger.entries("private")}
        self.archive.remove("private", "a")
        self.manage("private", named)
        self.ledger.touch("private", [("a", None)], T0)  # one ledger row again for the same memory
        self.engine.forget_now("private", named, ["a"])
        archived_now = self.archive.get("private", "a")
        self.assertEqual((archived_now.text, archived_now.date, archived_now.uses, archived_now.fields),
                         (archived_by_sweep.text, archived_by_sweep.date, archived_by_sweep.uses,
                          archived_by_sweep.fields))
        self.assertEqual((archived_now.forgotten_at, archived_now.expires_at),
                         (archived_by_sweep.forgotten_at, archived_by_sweep.expires_at))
        self.assertEqual({e.ref for e in self.ledger.entries("private")} - {"a"}, ledger_by_sweep - {"a"})
        self.assertNotIn("a", {e.ref for e in self.ledger.entries("private")})

    def test_the_uses_of_the_ledger_go_into_the_archive(self):
        store = self.store()
        self.engine.record_use("private", [("b", store.items["b"][1])] * 1)
        self.engine.record_use("private", [("b", store.items["b"][1])])
        self.engine.forget_now("private", store, ["b"])
        self.assertEqual(self.archive.get("private", "b").uses, 2)

    def test_restore_brings_a_memory_back_with_its_fields_and_a_fresh_ledger_row(self):
        store = SQLiteBackend(":memory:")
        self.addCleanup(store.close)
        store.put("kept text", ref="k", date="2026-01-01", fields={"kind": "event", "audience": "owner"},
                  cues=["a cue"])
        self.assertEqual(self.engine.forget_now("private", store, ["k"])["forgotten"], 1)
        with self.assertRaises(KeyError):
            store.record("k")
        self.assertTrue(self.engine.restore("private", "k", store))
        record = store.record("k")
        self.assertEqual((record["text"], record["date"], record["fields"]),
                         ("kept text", "2026-01-01", {"kind": "event", "audience": "owner"}))
        self.assertIsNone(self.archive.get("private", "k"))
        self.assertEqual(self.ledger.get_many("private", ["k"])["k"].last_used, T0)

    def test_the_report_has_numbers_only(self):
        report = self.engine.forget_now("private", self.store(), ["a", "nope"])
        self.assertNotIn("text", repr(report))
        self.assertTrue(all(isinstance(v, int) for v in report.values()))

    def test_a_store_without_the_capabilities_is_refused(self):
        with self.assertRaises(ValueError):
            self.engine.forget_now("private", PlainStore(), ["a"])

    def test_nothing_named_does_nothing(self):
        store = self.store()
        self.assertEqual(self.engine.forget_now("private", store, []), {"forgotten": 0, "missing": 0, "failed": 0})
        self.assertEqual(set(store.items), {"a", "b", "c"})


if __name__ == "__main__":
    unittest.main()
