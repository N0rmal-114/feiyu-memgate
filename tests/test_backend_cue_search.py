"""The keyword stores (inmemory, sqlite) search by recall cues too.

A cue is indexed apart from the text; document frequency counts texts and cues together out of memories plus
cues; a memory scores max(text score, best cue score - cue_margin) and a hit that owes its score to a cue has
meta["via"] == "cue". A store with no cue answers exactly as before. The stores agree score for score.
"""
import os
import sqlite3
import tempfile
import time
import unittest
from unittest import mock

from feiyu_memgate.backends.hybrid import HybridBackend
from feiyu_memgate.backends.inmemory import InMemoryBackend
from feiyu_memgate.backends.sqlite import SQLiteBackend
from feiyu_memgate.core.tidy import PreparedQuery, gram_weights, terms
from feiyu_memgate.errors import BackendError

TEXTS = {"a": "the owner loves ice cream in the summer", "b": "the owner walks the dog every morning",
         "c": "the owner plays the cello on weekends"}
CUES = {"a": ["it is hot", "heat wave", "summer holiday"], "b": ["need some exercise"], "c": []}
QUERIES = ("ice cream", "the owner", "dog morning", "cello weekends", "nothing here at all", "owner", "x",
           "heat wave tonight", "some exercise", "summer holiday owner")


def expected(query, cue, texts, cues, margin=0.0):
    """The score of `cue` for `query` worked out by hand: the document frequency counts the texts and the cues
    that hold a term, out of memories plus cues, and the score is PreparedQuery's containment."""
    held = [set(terms(t)) for t in list(texts) + list(cues)]
    weights = gram_weights(query, lambda term: sum(term in h for h in held), len(held))
    return PreparedQuery(query, weights).score(cue) - margin


def view(store, query, limit=10):
    return [(h.ref, h.score, h.meta.get("via")) for h in store.find(query, limit)]


class CueSearchTests:
    """Checks both keyword stores must pass; a subclass says how to open one."""

    def open(self, **options):
        raise NotImplementedError

    def fill(self, store, texts=TEXTS, cues=CUES):
        for ref, text in texts.items():
            store.put(text, ref=ref, cues=cues.get(ref))

    def everything(self, texts=TEXTS, cues=CUES):
        return list(texts.values()), [c for ref in texts for c in cues.get(ref, [])]

    def test_a_remark_that_shares_words_with_a_cue_only_finds_the_memory_with_via(self):
        store = self.open()
        self.fill(store)
        found = store.find("heat wave tonight", 10)
        self.assertEqual([h.ref for h in found], ["a"])
        self.assertEqual(found[0].meta.get("via"), "cue")
        self.assertEqual(found[0].text, TEXTS["a"])
        texts, cues = self.everything()
        self.assertAlmostEqual(found[0].score, expected("heat wave tonight", "heat wave", texts, cues), places=12)
        self.assertGreater(found[0].score, 0.0)

    def test_the_cue_margin_is_taken_off_a_cue_score(self):
        store = self.open(cue_margin=0.1)
        self.assertEqual(store.cue_margin, 0.1)
        self.fill(store)
        found = store.find("heat wave tonight", 10)
        texts, cues = self.everything()
        self.assertAlmostEqual(found[0].score, expected("heat wave tonight", "heat wave", texts, cues, 0.1), places=12)
        self.assertEqual(found[0].meta.get("via"), "cue")

    def test_a_cue_that_falls_to_nothing_after_the_margin_does_not_find_the_memory(self):
        store = self.open(cue_margin=0.5)
        self.fill(store)
        # "heat" is one of three query terms: its cue score is well under 0.5
        self.assertEqual(store.find("heat tonight everyone", 10), [])

    def test_the_text_wins_when_it_scores_higher_and_the_hit_has_no_via(self):
        store = self.open()
        store.put("cello lessons on weekends", ref="d", cues=["cello"])
        found = store.find("cello lessons", 10)
        self.assertEqual([h.ref for h in found], ["d"])
        self.assertNotIn("via", found[0].meta)
        self.assertAlmostEqual(found[0].score, expected("cello lessons", "cello lessons on weekends",
                                                        ["cello lessons on weekends"], ["cello"]), places=12)

    def test_the_best_cue_counts_not_their_mean(self):
        store = self.open()
        store.put("something entirely different", ref="e", cues=["heat wave", "unrelated words here", "other things"])
        found = store.find("heat wave", 10)
        texts, cues = ["something entirely different"], ["heat wave", "unrelated words here", "other things"]
        self.assertAlmostEqual(found[0].score, expected("heat wave", "heat wave", texts, cues), places=12)
        self.assertEqual(found[0].meta.get("via"), "cue")
        self.assertGreater(found[0].score, 0.5)

    def test_the_options_are_checked(self):
        for value in (-0.1, 0.6, "x", True, None, float("nan")):
            with self.subTest(cue_margin=value):
                with self.assertRaises(ValueError):
                    self.open(cue_margin=value)
        for value in (1, "yes", None, 0):
            with self.subTest(use_cues=value):
                with self.assertRaises(ValueError):
                    self.open(use_cues=value)
        self.assertEqual(self.open().cue_margin, 0.0)
        self.assertIs(self.open().use_cues, True)
        self.assertEqual(self.open(cue_margin=0).cue_margin, 0.0)
        self.assertEqual(self.open(cue_margin=0.5).cue_margin, 0.5)
        self.assertIs(self.open(use_cues=False).use_cues, False)

    def test_use_cues_false_searches_the_text_alone(self):
        off, plain = self.open(use_cues=False), self.open()
        self.fill(off)
        self.fill(plain, cues={})
        for query in QUERIES:
            with self.subTest(query=query):
                self.assertEqual(view(off, query), view(plain, query))
        self.assertEqual(off.find("heat wave tonight", 10), [])

    def test_a_store_without_any_cue_answers_as_with_use_cues_false(self):
        on, off = self.open(), self.open(use_cues=False)
        self.fill(on, cues={})
        self.fill(off, cues={})
        for query in QUERIES:
            with self.subTest(query=query):
                self.assertEqual(view(on, query), view(off, query))
                self.assertTrue(all(via is None for _ref, _score, via in view(on, query)))

    def test_replacing_a_memory_replaces_its_cue_terms(self):
        store = self.open()
        store.put("old wording here", ref="r", cues=["heat wave"])
        self.assertEqual([h.ref for h in store.find("heat wave", 10)], ["r"])
        store.put("old wording here", ref="r", cues=["cold snap"])
        self.assertEqual(store.find("heat wave", 10), [])
        self.assertEqual([h.ref for h in store.find("cold snap", 10)], ["r"])
        store.put("old wording here", ref="r")
        self.assertEqual(store.find("cold snap", 10), [])

    def test_a_deleted_memory_is_not_found_by_its_cue_and_its_terms_stop_counting(self):
        store, fresh = self.open(), self.open()
        self.fill(store)
        self.assertEqual([h.ref for h in store.find("heat wave tonight", 10)], ["a"])
        store.delete("a")
        self.assertEqual(store.find("heat wave tonight", 10), [])
        self.fill(fresh, {k: v for k, v in TEXTS.items() if k != "a"}, CUES)
        for query in QUERIES:
            with self.subTest(query=query):
                self.assertEqual(view(store, query), view(fresh, query))

    def test_remember_indexes_the_cues_of_a_message(self):
        store = self.open()
        receipt = store.remember([{"role": "user", "content": "nothing alike", "cues": ["heat wave"]}])
        found = store.find("heat wave", 10)
        self.assertEqual([h.ref for h in found], [receipt + "-0"])
        self.assertEqual(found[0].meta.get("via"), "cue")

    def test_document_frequency_counts_texts_and_cues_together(self):
        # "alpha" is in one text and in three cues; "omega" in one text only: a word that cues repeat counts for
        # less than it did, so the same memory scores differently with and without them
        store = self.open()
        store.put("alpha omega", ref="t")
        for i in range(3):
            store.put("filler number %d" % i, ref="f%d" % i, cues=["alpha"])
        found = {h.ref: h for h in store.find("alpha omega", 10)}
        texts = ["alpha omega"] + ["filler number %d" % i for i in range(3)]
        cues = ["alpha"] * 3
        held = [set(terms(x)) for x in texts + cues]
        weights = gram_weights("alpha omega", lambda term: sum(term in h for h in held), len(held))
        self.assertAlmostEqual(found["t"].score, PreparedQuery("alpha omega", weights).score("alpha omega"),
                               places=12)
        self.assertAlmostEqual(found["f0"].score, PreparedQuery("alpha omega", weights).score("alpha"), places=12)


class InMemoryCueSearchTests(CueSearchTests, unittest.TestCase):
    def open(self, **options):
        return InMemoryBackend(**options)


class SQLiteCueSearchTests(CueSearchTests, unittest.TestCase):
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

    def rows(self, sql):
        db = sqlite3.connect(self.path)
        try:
            return db.execute(sql).fetchall()
        finally:
            db.close()

    # ---- the table

    def test_the_cue_terms_table_has_the_documented_shape(self):
        self.open_file().close()
        sql = self.rows("SELECT sql FROM sqlite_master WHERE name = 'cue_terms'")[0][0]
        normal = " ".join(sql.split()).replace("( ", "(").replace(" )", ")")
        self.assertIn("CREATE TABLE cue_terms (term TEXT NOT NULL, ref TEXT NOT NULL, n INTEGER NOT NULL, "
                      "PRIMARY KEY (term, ref, n)) WITHOUT ROWID", normal.replace("IF NOT EXISTS ", ""))
        self.assertEqual(self.rows("SELECT name FROM sqlite_master WHERE name = 'cue_terms_by_ref'"),
                         [("cue_terms_by_ref",)])
        self.assertIn("ref", self.rows("SELECT sql FROM sqlite_master WHERE name = 'cue_terms_by_ref'")[0][0])

    def test_no_index_marker_changes(self):
        store = self.open_file()
        store.put("x y z", ref="r", cues=["one"])
        store.close()
        self.assertEqual(set(dict(self.rows("SELECT key, value FROM info"))), {"gram_scheme", "record_version"})

    def test_rows_follow_put_replace_and_delete(self):
        store = self.open_file()
        store.put("one two three", ref="r", cues=["alpha beta", "gamma"])
        store.put("four five six", ref="s", cues=["alpha"])
        self.assertEqual(self.rows("SELECT term, ref, n FROM cue_terms ORDER BY term, ref, n"),
                         [("alpha", "r", 0), ("alpha", "s", 0), ("beta", "r", 0), ("gamma", "r", 1)])
        store.put("one two three", ref="r", cues=["delta"])
        self.assertEqual(self.rows("SELECT term, ref, n FROM cue_terms ORDER BY term, ref, n"),
                         [("alpha", "s", 0), ("delta", "r", 0)])
        store.put("one two three", ref="r")
        store.delete("s")
        self.assertEqual(self.rows("SELECT * FROM cue_terms"), [])

    def test_a_failed_remember_leaves_no_cue_terms(self):
        store = self.open_file()
        real = store._insert
        calls = []

        def failing(*args, **kwargs):
            calls.append(1)
            if len(calls) == 2:
                raise RuntimeError("boom")
            return real(*args, **kwargs)

        with mock.patch.object(store, "_insert", failing):
            with self.assertRaises(RuntimeError):
                store.remember([{"role": "user", "content": "one two three", "cues": ["alpha"]},
                                {"role": "user", "content": "four five six", "cues": ["beta"]}])
        self.assertEqual(self.rows("SELECT * FROM cue_terms"), [])

    # ---- a file written by the version that kept cues without searching them

    def old_file(self):
        """What d3dcf15 wrote: memories, terms and cues, no cue_terms."""
        store = self.open_file(use_cues=False)
        self.fill(store, texts={"a": TEXTS["a"], "b": TEXTS["b"]}, cues={"a": CUES["a"], "b": CUES["b"]})
        store.close()
        db = sqlite3.connect(self.path)
        db.execute("DROP TABLE cue_terms")
        db.commit()
        db.close()

    def test_a_writable_open_fills_in_the_cue_terms_of_such_a_file(self):
        self.old_file()
        self.assertEqual(self.rows("SELECT name FROM sqlite_master WHERE name = 'cue_terms'"), [])
        store = self.open_file()
        self.assertEqual([h.ref for h in store.find("heat wave tonight", 10)], ["a"])
        self.assertEqual(store.find("heat wave tonight", 10)[0].meta.get("via"), "cue")
        self.assertEqual(self.rows("SELECT term, ref, n FROM cue_terms WHERE ref = 'b' ORDER BY term"),
                         [("exercise", "b", 0), ("need", "b", 0), ("some", "b", 0)])
        again = self.open_file()  # a second open changes nothing
        self.assertEqual(view(again, "heat wave tonight"), view(store, "heat wave tonight"))

    def test_a_read_only_open_of_such_a_file_searches_the_text_alone_and_changes_nothing(self):
        self.old_file()
        before = self.rows("SELECT name FROM sqlite_master ORDER BY name")
        reader = self.open_file(writable=False)
        self.assertEqual(reader.find("heat wave tonight", 10), [])
        self.assertEqual([h.ref for h in reader.find("ice cream", 10)], ["a"])
        self.assertEqual(reader.record("a")["cues"], CUES["a"])
        self.assertEqual(self.rows("SELECT name FROM sqlite_master ORDER BY name"), before)

    def test_a_read_only_open_of_a_file_with_cue_terms_searches_by_cues(self):
        store = self.open_file()
        self.fill(store)
        store.close()
        reader = self.open_file(writable=False)
        self.assertEqual([h.ref for h in reader.find("heat wave tonight", 10)], ["a"])

    def test_a_read_only_store_of_an_older_scheme_ignores_cues(self):
        store = self.open_file()
        self.fill(store)
        store.close()
        db = sqlite3.connect(self.path)  # make it look like a scheme 2 file: the grams table, no terms
        db.execute("DROP TABLE terms")
        db.execute("DROP TABLE grams")
        db.execute("CREATE TABLE grams (gram TEXT NOT NULL, ref TEXT NOT NULL, PRIMARY KEY (gram, ref)) "
                   "WITHOUT ROWID")
        db.execute("INSERT OR REPLACE INTO info (key, value) VALUES ('gram_scheme', '2')")
        db.commit()
        db.close()
        reader = self.open_file(writable=False)
        self.assertEqual(reader.find("heat wave tonight", 10), [])

    # ---- bounds

    def test_max_postings_holds_for_cue_postings(self):
        be = SQLiteBackend(":memory:", max_postings=5)
        self.addCleanup(be.close)
        for i in range(60):
            be.put("plain note %d" % i, ref="p%d" % i, cues=["quiet evening"])
        self.assertLessEqual(len(be.find("quiet", 50)), 5)
        mixed = SQLiteBackend(":memory:", max_postings=7)
        self.addCleanup(mixed.close)
        for i in range(30):
            mixed.put("quiet note %d" % i, ref="t%d" % i)
            mixed.put("plain note %d" % i, ref="p%d" % i, cues=["quiet evening"])
        self.assertLessEqual(len(mixed.find("quiet", 50)), 7)

    def test_max_candidates_holds_for_cue_postings(self):
        be = SQLiteBackend(":memory:", max_candidates=3)
        self.addCleanup(be.close)
        for i in range(30):
            be.put("plain note %d" % i, ref="p%d" % i, cues=["quiet evening"])
        self.assertLessEqual(len(be.find("quiet evening", 50)), 3)

    def test_work_does_not_grow_with_query_length_when_cues_do_the_finding(self):
        be = SQLiteBackend(":memory:", max_candidates=10, max_postings=100)
        self.addCleanup(be.close)
        for i in range(400):
            be.put("plain note %d" % i, ref="c%d" % i, cues=["common words about tea"])
        be.put("plain note rare", ref="rare", cues=["common words about tea and the zyxqwv"])
        query = "common words about tea " * 20 + "zyxqwv"
        hits = be.find(query, 5)
        self.assertLessEqual(len(hits), 5)
        self.assertEqual(hits[0].ref, "rare")

    def slow_store(self):
        store = SQLiteBackend(os.path.join(self._tmp.name, "slow.db"))
        self.addCleanup(store.close)
        for i in range(300):
            store.put("plain note number %d" % i, ref="r%d" % i, cues=["common words about tea"])
        return store

    def test_out_of_time_while_scoring_a_cue_search_returns_the_best_so_far(self):
        store = self.slow_store()
        real = PreparedQuery.score

        def slow(prepared, text):
            time.sleep(0.02)
            return real(prepared, text)

        started = time.monotonic()
        with mock.patch.object(PreparedQuery, "score", slow):
            hits = store.find("common words about tea", 5, timeout=0.3)
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertTrue(0 < len(hits) <= 5)
        self.assertTrue(all(h.meta.get("via") == "cue" for h in hits))

    def test_out_of_time_while_collecting_cue_candidates_raises(self):
        store = self.slow_store()
        real = SQLiteBackend._candidates

        def late(self_, db, prepared, run):
            time.sleep(0.3)
            return real(self_, db, prepared, run)

        with mock.patch.object(SQLiteBackend, "_candidates", late):
            with self.assertRaises(BackendError):
                store.find("common words about tea", 5, timeout=0.1)

    def test_a_cancelled_cue_search_raises(self):
        store = self.slow_store()

        class Ctl:
            cancelled = False

            def on_cancel(self, fn):
                self.fn = fn

        ctl = Ctl()
        real = PreparedQuery.score
        calls = []

        def score(prepared, text):
            calls.append(1)
            if len(calls) == 3:
                ctl.cancelled = True
            return real(prepared, text)

        with mock.patch.object(PreparedQuery, "score", score):
            with self.assertRaises(BackendError):
                store.find("common words about tea", 5, ctl=ctl)
        self.assertLess(len(calls), 40)


class AgreementTests(unittest.TestCase):
    """The two stores give the same scores, and say the same about `via`, on a corpus where some memories have
    cues and some do not."""

    CORPUS = [
        ("m1", "the owner loves ice cream in the summer", ["it is hot", "heat wave", "summer holiday"]),
        ("m2", "the owner walks the dog every morning", ["need some exercise"]),
        ("m3", "the owner plays the cello on weekends", None),
        ("m4", "cello lessons on weekends", ["cello"]),
        ("m5", "rain on the roof all night", ["it is cold", "stay inside", "heat wave"]),
        ("m6", "通勤路上听播客", ["地铁很挤", "早高峰"]),
        ("m7", "周末去爬山看日出", None),
        ("m8", "早高峰的地铁", ["通勤"]),
    ]
    QUERIES = ("heat wave tonight", "it is hot today", "cello lessons", "some exercise for the dog", "owner",
               "地铁 早高峰", "通勤", "爬山", "stay inside tonight", "nothing matches this at all", "a", "heat")

    def stores(self, **options):
        sqlite_store = SQLiteBackend(":memory:", **options)
        self.addCleanup(sqlite_store.close)
        memory = InMemoryBackend(**options)
        for store in (sqlite_store, memory):
            for ref, text, cues in self.CORPUS:
                store.put(text, ref=ref, cues=cues)
        return sqlite_store, memory

    @staticmethod
    def canon(hits):
        return sorted(((h.ref, h.score, h.meta.get("via")) for h in hits), key=lambda r: (-r[1], r[0]))

    def test_they_agree_score_for_score(self):
        for options in ({}, {"cue_margin": 0.07}, {"use_cues": False}):
            sqlite_store, memory = self.stores(**options)
            for query in self.QUERIES:
                with self.subTest(options=options, query=query):
                    self.assertEqual(self.canon(sqlite_store.find(query, 20)), self.canon(memory.find(query, 20)))

    def test_some_hits_come_through_a_cue(self):
        sqlite_store, memory = self.stores()
        for store in (sqlite_store, memory):
            self.assertIn("cue", {via for _r, _s, via in self.canon(store.find("heat wave tonight", 20))})

    def test_they_agree_after_a_replace_and_a_delete(self):
        sqlite_store, memory = self.stores()
        for store in (sqlite_store, memory):
            store.put("rain on the roof all night", ref="m5", cues=["umbrella"])
            store.delete("m1")
        for query in self.QUERIES + ("umbrella",):
            with self.subTest(query=query):
                self.assertEqual(self.canon(sqlite_store.find(query, 20)), self.canon(memory.find(query, 20)))


class HybridCueSearchTests(unittest.TestCase):
    def test_a_memory_found_only_by_a_cue_through_the_keyword_child_is_in_the_fused_answer(self):
        be = HybridBackend([{"type": "sqlite", "path": ":memory:"}, {"type": "inmemory"}])
        self.addCleanup(be.close)
        be.put("the owner loves ice cream in the summer", ref="a", cues=["heat wave"])
        be.put("the owner walks the dog every morning", ref="b")
        found = be.find("heat wave tonight", 5)
        self.assertEqual([h.ref for h in found], ["a"])
        for child in be.children:
            self.assertEqual([h.ref for h in child.find("heat wave tonight", 5)], ["a"])

    def test_the_options_reach_the_children(self):
        be = self.make({"cue_margin": 0.2}, {"use_cues": False})
        self.assertEqual(be.children[0].cue_margin, 0.2)
        self.assertIs(be.children[1].use_cues, False)

    def make(self, first, second):
        be = HybridBackend([dict(type="sqlite", path=":memory:", **first), dict(type="inmemory", **second)])
        self.addCleanup(be.close)
        return be


if __name__ == "__main__":
    unittest.main()
