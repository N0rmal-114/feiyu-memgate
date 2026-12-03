"""Recall cues in the embedding store: kept with a vector each, and used in find().

A memory scores as the better of its text and its cues: its cosine is max(text cosine, mean of its two best cue
cosines - cue_margin). The fake embeddings server of test_backend_embedding.py gives every text a vector that is
a function of the text, so the expected cosines are computed here from fake_vector, by hand, and each test checks
that its texts really have the cosines it relies on.
"""
import math
import os
import sqlite3
import unittest

from feiyu_memgate.backends import embedding as embedding_module
from feiyu_memgate.backends.hybrid import HybridBackend
from feiyu_memgate.errors import BackendError
from feiyu_memgate.gateway.app import Gateway
from feiyu_memgate.model import ClientPolicy
from tests.test_backend_cues import CueStoreTests
from tests.test_backend_embedding import DIMS, EmbeddingTestBase, FakeEmbeddingServer, fake_vector

TEXT = "the owner loves ice cream in the summer"
OTHER = "the owner walks the dog every morning"
CUE_A = "it is hot"
CUE_B = "heat wave coming"
CUE_C = "summer holiday plans"
MARGIN = 0.05  # the generic preset (a model the table does not know, "fake-model")


def cos(a, b):
    """The cosine of the fake embeddings of two texts, by hand."""
    va, vb = fake_vector(a, DIMS), fake_vector(b, DIMS)
    return sum(x * y for x, y in zip(va, vb)) / (math.sqrt(sum(x * x for x in va)) * math.sqrt(sum(y * y for y in vb)))


def score_of(be, cosine):
    return min(1.0, max(0.0, (cosine - be.floor) / (be.ceil - be.floor)))


def hit_of(be, query, ref):
    found = [h for h in be.find(query, 10) if h.ref == ref]
    return found[0] if found else None


class EmbeddingCueStoreTests(EmbeddingTestBase, CueStoreTests):
    """The shared checks of a store that keeps cues (record, records, replace, delete, remember)."""

    def test_search_ignores_cues_when_use_cues_is_false(self):
        self.skipTest("the embedding store searches by cues: see CueSearchTests")


class CueSearchTests(EmbeddingTestBase):
    def one(self, cues, **options):
        be = self.open(**options)
        be.put(TEXT, ref="m", cues=cues)
        be.put(OTHER, ref="o")
        return be

    def test_the_hand_made_cosines_are_what_the_tests_below_need(self):
        self.assertLess(cos(CUE_A, TEXT), 0.9 - MARGIN)
        self.assertLess(cos(CUE_B, TEXT), 0.9 - MARGIN)
        self.assertLess(cos(CUE_A, CUE_B), 0.9)

    def test_a_query_that_matches_a_cue_and_not_the_text_finds_the_memory_via_the_cue(self):
        be = self.one([CUE_A, CUE_B])
        hit = hit_of(be, CUE_A, "m")
        best = [1.0, cos(CUE_A, CUE_B)]
        expected = sum(best) / 2 - MARGIN
        self.assertIsNotNone(hit)
        self.assertEqual(hit.meta["via"], "cue")
        self.assertAlmostEqual(hit.meta["cosine"], expected, places=5)
        self.assertAlmostEqual(hit.score, score_of(be, expected), places=5)
        self.assertGreater(expected, cos(CUE_A, TEXT))
        self.assertEqual(hit.text, TEXT)  # the memory is returned, never the cue

    def test_without_cues_the_same_query_does_not_find_it_that_well(self):
        be = self.one(None)
        hit = hit_of(be, CUE_A, "m")
        self.assertTrue(hit is None or "via" not in hit.meta)
        if hit is not None:
            self.assertAlmostEqual(hit.meta["cosine"], cos(CUE_A, TEXT), places=5)

    def test_one_cue_is_that_cue_minus_the_margin(self):
        be = self.one([CUE_A])
        hit = hit_of(be, CUE_A, "m")
        self.assertEqual(hit.meta["via"], "cue")
        self.assertAlmostEqual(hit.meta["cosine"], 1.0 - MARGIN, places=5)
        self.assertAlmostEqual(hit.score, score_of(be, 1.0 - MARGIN), places=5)

    def test_of_three_cues_the_third_does_not_count(self):
        be = self.one([CUE_A, CUE_B, CUE_C])
        sims = sorted([1.0, cos(CUE_A, CUE_B), cos(CUE_A, CUE_C)], reverse=True)
        expected = (sims[0] + sims[1]) / 2 - MARGIN
        mean_of_all = sum(sims) / 3 - MARGIN
        self.assertGreater(abs(expected - mean_of_all), 0.01)  # the texts tell the two rules apart
        hit = hit_of(be, CUE_A, "m")
        self.assertAlmostEqual(hit.meta["cosine"], expected, places=5)

    def test_the_two_best_are_taken_wherever_they_stand_in_the_list(self):
        for cues in ([CUE_A, CUE_B, CUE_C], [CUE_C, CUE_B, CUE_A], [CUE_B, CUE_A, CUE_C]):
            be = self.open(path=os.path.join(os.path.dirname(self.path), "%s.db" % "".join(c[:2] for c in cues)))
            be.put(TEXT, ref="m", cues=cues)
            sims = sorted([1.0, cos(CUE_A, CUE_B), cos(CUE_A, CUE_C)], reverse=True)
            with self.subTest(cues=cues):
                self.assertAlmostEqual(hit_of(be, CUE_A, "m").meta["cosine"], (sims[0] + sims[1]) / 2 - MARGIN,
                                       places=5)

    def test_the_text_wins_when_it_is_higher_and_then_there_is_no_via(self):
        be = self.one([CUE_A, CUE_B])
        hit = hit_of(be, TEXT, "m")
        self.assertAlmostEqual(hit.meta["cosine"], 1.0, places=5)
        self.assertNotIn("via", hit.meta)

    def test_the_text_wins_also_when_the_cue_is_a_little_closer_but_not_by_the_margin(self):
        # the query is the cue; the text is the cue plus one character: its cosine is below 1 but above 1 - margin
        text = CUE_A + "!"
        self.assertGreater(cos(CUE_A, text), 1.0 - MARGIN)
        self.assertLess(cos(CUE_A, text), 1.0)
        be = self.open()
        be.put(text, ref="m", cues=[CUE_A])
        hit = hit_of(be, CUE_A, "m")
        self.assertAlmostEqual(hit.meta["cosine"], cos(CUE_A, text), places=5)
        self.assertNotIn("via", hit.meta)

    def test_a_memory_without_cues_is_scored_by_its_text_only(self):
        be = self.one([CUE_A])
        hit = hit_of(be, OTHER, "o")
        self.assertAlmostEqual(hit.meta["cosine"], 1.0, places=5)
        self.assertNotIn("via", hit.meta)

    def test_the_cue_margin_option(self):
        for margin in (0.0, 0.2, 0.3):
            be = self.open(path=os.path.join(os.path.dirname(self.path), "m%s.db" % margin), cue_margin=margin)
            be.put(TEXT, ref="m", cues=[CUE_A])
            with self.subTest(margin=margin):
                self.assertEqual(be.cue_margin, margin)
                self.assertAlmostEqual(hit_of(be, CUE_A, "m").meta["cosine"], 1.0 - margin, places=5)

    def test_the_margin_comes_from_the_preset_of_the_model(self):
        self.assertEqual(embedding_module.preset_for("bge-m3")[0]["cue_margin"], 0.03)
        for pattern, values in embedding_module.PRESETS:
            with self.subTest(pattern=pattern):
                self.assertEqual(values["cue_margin"], 0.03 if pattern == "bge-m3" else 0.05)
        self.assertEqual(embedding_module.GENERIC["cue_margin"], 0.05)
        self.assertEqual(self.open().cue_margin, 0.05)
        self.assertEqual(self.open(path=os.path.join(os.path.dirname(self.path), "b.db"), model="bge-m3").cue_margin,
                         0.03)

    def test_a_bad_cue_margin_is_refused(self):
        for value in (-0.01, 0.51, float("nan"), float("inf"), True, "0.1", [0.1]):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    self.open(path=":memory:", cue_margin=value)

    def test_use_cues_false_searches_as_if_there_were_none(self):
        with_cues = self.one([CUE_A, CUE_B], use_cues=False)
        plain = self.open(path=os.path.join(os.path.dirname(self.path), "plain.db"))
        plain.put(TEXT, ref="m")
        plain.put(OTHER, ref="o")
        for query in (CUE_A, CUE_B, TEXT, OTHER, "the owner", "something else"):
            with self.subTest(query=query):
                a = [(h.ref, h.score, h.meta) for h in with_cues.find(query, 10)]
                b = [(h.ref, h.score, h.meta) for h in plain.find(query, 10)]
                self.assertEqual(a, b)
        self.assertEqual(with_cues.record("m")["cues"], [CUE_A, CUE_B])  # still kept

    def test_a_bad_use_cues_is_refused(self):
        for value in ("yes", 1, None):
            with self.assertRaises(ValueError):
                self.open(path=":memory:", use_cues=value)

    def test_no_cues_no_change(self):
        # "before": a store that has cues searched with use_cues = false; "recorded": the cosine by hand
        texts = {"m": TEXT, "o": OTHER, "p": "cello lessons on weekends", "q": "dog food is in the pantry"}
        queries = (TEXT, OTHER, "the owner and the dog", "weekend cello", "pantry", "zzz qqq", CUE_A)
        plain = self.open()
        cued = self.open(path=os.path.join(os.path.dirname(self.path), "cued.db"), use_cues=False)
        for ref, text in texts.items():
            plain.put(text, ref=ref)
            cued.put(text, ref=ref, cues=[CUE_A, CUE_B] if ref == "m" else [text[:20]])
        for query in queries:
            with self.subTest(query=query):
                a = [(h.ref, h.score, h.text, h.date, h.meta, h.fields) for h in plain.find(query, 10)]
                b = [(h.ref, h.score, h.text, h.date, h.meta, h.fields) for h in cued.find(query, 10)]
                self.assertEqual(a, b)
                for h in plain.find(query, 10):
                    self.assertEqual(set(h.meta), {"cosine"})
                    self.assertAlmostEqual(h.meta["cosine"], cos(query, texts[h.ref]), places=5)
                    self.assertAlmostEqual(h.score, score_of(plain, cos(query, texts[h.ref])), places=5)

    def test_neighbours_use_the_text_vectors_only(self):
        with_cues = self.open(path=os.path.join(os.path.dirname(self.path), "w.db"))
        plain = self.open()
        for be, cues in ((with_cues, [CUE_A, TEXT[:10]]), (plain, None)):
            be.put(TEXT, ref="m", cues=cues)
            be.put(OTHER, ref="o")
            be.put("the owner walks the dog in the morning", ref="p")
        for ref in ("m", "o", "p"):
            self.assertEqual([(h.ref, h.score) for h in with_cues.neighbours(ref, 5)],
                             [(h.ref, h.score) for h in plain.neighbours(ref, 5)])


class CueWriteTests(EmbeddingTestBase):
    def inputs(self):
        return [t for r in self.server.requests for t in r["body"]["input"]]

    def test_cues_are_embedded_in_the_same_requests_as_the_texts(self):
        be = self.open()
        be.put(TEXT, ref="m", cues=[CUE_A, CUE_B])
        self.assertEqual(len(self.server.requests), 1)
        self.assertEqual(sorted(self.inputs()), sorted([TEXT, CUE_A, CUE_B]))

    def test_remember_and_put_many_batch_texts_and_cues_together(self):
        be = self.open(batch=2)
        be.remember([{"role": "user", "content": TEXT, "cues": [CUE_A, CUE_B]},
                     {"role": "user", "content": OTHER, "cues": [CUE_C]}])
        self.assertEqual([len(r["body"]["input"]) for r in self.server.requests], [2, 2, 1])  # five inputs
        self.assertEqual(sorted(self.inputs()), sorted([TEXT, OTHER, CUE_A, CUE_B, CUE_C]))
        be.put_many([{"text": "one two", "ref": "x", "cues": ["c1"]}, {"text": "three four", "ref": "y"}])
        self.assertEqual([len(r["body"]["input"]) for r in self.server.requests], [2, 2, 1, 2, 1])  # three more

    def test_the_document_prefix_goes_in_front_of_cues_too(self):
        be = self.open(document_prefix="doc: ")
        be.put(TEXT, ref="m", cues=[CUE_A])
        self.assertEqual(sorted(self.inputs()), sorted(["doc: " + TEXT, "doc: " + CUE_A]))

    def test_a_memory_without_cues_is_embedded_as_before(self):
        be = self.open()
        be.put(TEXT, ref="m")
        self.assertEqual(self.inputs(), [TEXT])

    def test_a_failing_endpoint_stores_neither_the_memory_nor_its_cues(self):
        be = self.open()
        self.server.set("garbage")
        with self.assertRaises(BackendError):
            be.put(TEXT, ref="m", cues=[CUE_A])
        with self.assertRaises(BackendError):
            be.remember([{"role": "user", "content": TEXT, "cues": [CUE_A]}])
        self.assertEqual(list(be.records()), [])
        db = sqlite3.connect(self.path)
        try:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM cues").fetchone()[0], 0)
        finally:
            db.close()

    def test_an_endpoint_that_refuses_a_cue_fails_the_whole_write(self):
        be = self.open()
        long_cue = "a cue of about forty characters in all x"
        self.assertGreater(len(long_cue), 30)
        self.server.refuse(400, 30)  # refuses any input over 30 characters; the memory text is shorter
        with self.assertRaises(BackendError):
            be.put("short text", ref="m", cues=[long_cue])
        self.assertEqual(list(be.records()), [])
        self.assertEqual(be.count(), 0)

    def test_a_cue_vector_of_another_size_is_refused(self):
        be = self.open()
        be.put(TEXT, ref="m")
        self.server.set(dims=DIMS + 8)
        with self.assertRaises(BackendError):
            be.put(OTHER, ref="o", cues=[CUE_A])
        self.assertEqual(be.count(), 1)

    def test_the_table_has_a_vector_column_and_one_row_per_cue(self):
        be = self.open()
        be.put(TEXT, ref="m", cues=[CUE_A, CUE_B])
        db = sqlite3.connect(self.path)
        try:
            columns = [row[1] for row in db.execute("PRAGMA table_info(cues)")]
            rows = db.execute("SELECT ref, n, text, length(vector) FROM cues ORDER BY n").fetchall()
        finally:
            db.close()
        self.assertEqual(columns, ["ref", "n", "text", "vector"])
        self.assertEqual(rows, [("m", 0, CUE_A, DIMS * 4), ("m", 1, CUE_B, DIMS * 4)])

    def test_replacing_and_deleting_take_the_cue_rows_along(self):
        be = self.open()
        be.put(TEXT, ref="m", cues=[CUE_A, CUE_B])
        be.put(TEXT, ref="m", cues=[CUE_C])
        be.put(OTHER, ref="o", cues=[CUE_A])
        db = sqlite3.connect(self.path)
        try:
            self.assertEqual(db.execute("SELECT ref, n, text FROM cues ORDER BY ref, n").fetchall(),
                             [("m", 0, CUE_C), ("o", 0, CUE_A)])
            be.delete("m")
            self.assertEqual(db.execute("SELECT ref FROM cues").fetchall(), [("o",)])
            be.put(OTHER, ref="o")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM cues").fetchone()[0], 0)
        finally:
            db.close()

    def test_a_replaced_memory_is_not_found_by_its_old_cues(self):
        be = self.open()
        be.put(TEXT, ref="m", cues=[CUE_A])
        be.put(TEXT, ref="m", cues=[CUE_C])
        hit = hit_of(be, CUE_A, "m")
        self.assertTrue(hit is None or "via" not in hit.meta)
        self.assertEqual(hit_of(be, CUE_C, "m").meta["via"], "cue")


class CueReopenTests(EmbeddingTestBase):
    def test_cues_and_their_search_survive_a_close_and_reopen(self):
        be = self.open()
        be.put(TEXT, ref="m", cues=[CUE_A, CUE_B])
        be.close()
        again = self.open()
        self.assertIs(again.stores_cues, True)
        self.assertEqual(again.record("m")["cues"], [CUE_A, CUE_B])
        hit = hit_of(again, CUE_A, "m")
        self.assertEqual(hit.meta["via"], "cue")
        self.assertAlmostEqual(hit.meta["cosine"], (1.0 + cos(CUE_A, CUE_B)) / 2 - MARGIN, places=5)

    def test_a_read_only_open_searches_by_the_cues_of_a_file_that_has_them(self):
        be = self.open()
        be.put(TEXT, ref="m", cues=[CUE_A])
        be.close()
        reader = self.open(writable=False)
        self.assertEqual(hit_of(reader, CUE_A, "m").meta["via"], "cue")

    def drop_table(self):
        db = sqlite3.connect(self.path)
        db.execute("DROP TABLE cues")
        db.commit()
        db.close()

    def test_a_read_only_open_of_a_file_without_the_table_has_no_cues(self):
        be = self.open()
        be.put(TEXT, ref="m")
        be.close()
        self.drop_table()
        reader = self.open(writable=False)
        self.assertIs(reader.stores_cues, False)
        self.assertNotIn("cues", reader.record("m"))
        hit = hit_of(reader, TEXT, "m")
        self.assertAlmostEqual(hit.meta["cosine"], 1.0, places=5)
        self.assertNotIn("via", hit.meta)
        db = sqlite3.connect(self.path)
        try:
            self.assertEqual(db.execute("SELECT name FROM sqlite_master WHERE name = 'cues'").fetchall(), [])
        finally:
            db.close()

    def test_a_writable_open_makes_the_table_of_an_older_file(self):
        be = self.open()
        be.put(TEXT, ref="m")
        be.close()
        self.drop_table()
        again = self.open()
        self.assertIs(again.stores_cues, True)
        again.put(OTHER, ref="o", cues=[CUE_A])
        self.assertEqual(hit_of(again, CUE_A, "o").meta["via"], "cue")


class CueCacheTests(EmbeddingTestBase):
    def two(self):
        return self.open(), self.open()

    def test_the_cache_holds_the_cue_vectors_and_follows_our_own_writes(self):
        be = self.open()
        be.put(TEXT, ref="m", cues=[CUE_A, CUE_B])
        be.find("anything", 1)  # loads the cache
        generation = be._generation
        be.put(OTHER, ref="o", cues=[CUE_C])
        self.assertEqual(be._generation, generation + 1)  # moved along, no reload needed
        self.assertEqual({ref: len(vecs) for ref, vecs in be._cue_vectors.items()}, {"m": 2, "o": 1})
        be.delete("m")
        self.assertEqual(set(be._cue_vectors), {"o"})
        self.assertEqual(hit_of(be, CUE_C, "o").meta["via"], "cue")

    def test_a_write_made_through_another_connection_is_seen_by_the_next_search(self):
        a, b = self.two()
        a.put(OTHER, ref="o")
        self.assertIsNone(hit_of(a, CUE_A, "m"))  # a's cache is loaded
        b.put(TEXT, ref="m", cues=[CUE_A])
        hit = hit_of(a, CUE_A, "m")
        self.assertIsNotNone(hit)
        self.assertEqual(hit.meta["via"], "cue")

    def test_a_delete_made_through_another_connection_is_seen_by_the_next_search(self):
        a, b = self.two()
        a.put(TEXT, ref="m", cues=[CUE_A])
        self.assertEqual(hit_of(a, CUE_A, "m").meta["via"], "cue")
        self.assertTrue(b.delete("m"))
        self.assertIsNone(hit_of(a, CUE_A, "m"))
        self.assertEqual(a._cue_vectors, {})

    def test_a_replace_with_other_cues_through_another_connection_is_seen(self):
        a, b = self.two()
        a.put(TEXT, ref="m", cues=[CUE_A])
        hit_of(a, CUE_A, "m")
        b.put(TEXT, ref="m", cues=[CUE_C])
        hit = hit_of(a, CUE_A, "m")
        self.assertTrue(hit is None or "via" not in hit.meta)
        self.assertEqual(hit_of(a, CUE_C, "m").meta["via"], "cue")


class HybridCueSearchTests(unittest.TestCase):
    def setUp(self):
        self.server = FakeEmbeddingServer()
        self.addCleanup(self.server.stop)

    def make(self):
        be = HybridBackend([{"type": "sqlite", "path": ":memory:"},
                            {"type": "embedding", "path": ":memory:", "url": self.server.url, "model": "fake-model"}])
        self.addCleanup(be.close)
        return be

    def test_cues_go_to_both_children_and_the_memory_is_found_by_its_cue(self):
        be = self.make()
        self.assertIs(be.stores_cues, True)
        be.put(TEXT, ref="m", cues=[CUE_A, CUE_B])
        be.put(OTHER, ref="o")
        for child in be.children:
            self.assertEqual(child.record("m")["cues"], [CUE_A, CUE_B])
        found = {h.ref: h for h in be.find(CUE_A, 5)}
        self.assertIn("m", found)
        self.assertGreater(found["m"].score, found["o"].score if "o" in found else 0.0)
        # in a hybrid the cues are searched on the vector side only (tests/test_cue_rules.py)
        self.assertIsNone(found["m"].meta["child_scores"][0])
        self.assertGreater(found["m"].meta["child_scores"][1], 0.5)

    def test_remember_hands_the_cues_to_both_children(self):
        be = self.make()
        receipt = be.remember([{"role": "user", "content": TEXT, "cues": [CUE_A]}])
        for child in be.children:
            self.assertEqual(child.record(receipt + "-0")["cues"], [CUE_A])


class ExplainedRecallTests(EmbeddingTestBase):
    def gateway(self, be):
        gw = Gateway({"s": be}, {"o": ClientPolicy("o", write="s", recall=("s",), explain=True)},
                     {"o": "tok-cue-o-".ljust(40, "0")}, log=lambda line: None)
        self.addCleanup(gw.close)
        return gw

    def test_a_candidate_that_owes_its_score_to_a_cue_says_so_and_the_plain_answer_does_not(self):
        be = self.open()
        gw = self.gateway(be)
        reply = gw.remember("o", {"messages": [{"role": "user", "content": TEXT, "cues": [CUE_A]},
                                               {"role": "user", "content": OTHER}]})
        self.assertEqual(reply.status, 200)
        explained = gw.explain("o", {"query": CUE_A})
        self.assertEqual(explained.status, 200)
        rows = {row["text"]: row for row in explained.body["candidates"]}
        self.assertEqual(rows[TEXT]["via"], "cue")
        self.assertEqual(rows[TEXT]["outcome"], "delivered")
        plain = gw.recall("o", {"query": CUE_A})
        self.assertEqual(plain.status, 200)
        self.assertEqual(plain.body["results"][0]["text"], TEXT)
        for item in plain.body["results"]:
            self.assertNotIn("via", item)
        self.assertEqual(set(plain.body["results"][0]), {"id", "source", "text", "score", "date"})
        self.assertNotIn("via", rows[OTHER])

    def test_a_text_match_has_no_via(self):
        be = self.open()
        gw = self.gateway(be)
        gw.remember("o", {"messages": [{"role": "user", "content": TEXT, "cues": [CUE_A]}]})
        rows = gw.explain("o", {"query": TEXT}).body["candidates"]
        self.assertEqual(len(rows), 1)
        self.assertNotIn("via", rows[0])


if __name__ == "__main__":
    unittest.main()
