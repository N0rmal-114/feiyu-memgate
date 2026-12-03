"""Three rules for memories with recall cues, each chosen on the dev split of the chat set.

1. The more cues a memory has, the higher the bar for a match through them (more cues, more chances that two of
   them match a remark by accident): the margin grows with every cue beyond the third.
2. A memory that has cues can be found two ways, so its match has to be stronger: under the "broad" profile a
   store may declare a stricter line for such memories (`broad_cued_min_score`). A memory without cues, and a
   store without cues, keep the line they had.
3. In a hybrid store the cues are searched on the vector side only: cue search on the keyword side added nothing
   there and delivered more on remarks with nothing to recall.
"""
import math
import unittest

from feiyu_memgate.backends.hybrid import HybridBackend
from feiyu_memgate.backends.inmemory import InMemoryBackend
from feiyu_memgate.backends.sqlite import SQLiteBackend
from feiyu_memgate.core import stages
from tests.test_backend_embedding import DIMS, EmbeddingTestBase, FakeEmbeddingServer, fake_vector
from tests.test_stages import StageTestCase

TEXT = "the owner loves ice cream in the summer"
OTHER = "the owner walks the dog every morning"
CUES = ["it is hot", "heat wave coming", "summer holiday plans", "craving something cold", "walking past the shop",
        "after a long day"]
MARGIN, STEP = 0.05, 0.01  # the generic preset ("fake-model")


def cos(a, b):
    va, vb = fake_vector(a, DIMS), fake_vector(b, DIMS)
    return sum(x * y for x, y in zip(va, vb)) / (math.sqrt(sum(x * x for x in va)) * math.sqrt(sum(y * y for y in vb)))


def cue_cosine(query, cues):
    best = sorted((cos(query, c) for c in cues), reverse=True)[:2]
    return sum(best) / len(best)


class MarginGrowsWithTheNumberOfCuesTest(EmbeddingTestBase):
    def hit(self, cues, **options):
        be = self.open(**options)
        be.put(TEXT, ref="m", cues=cues)
        found = [h for h in be.find(CUES[0], 10) if h.ref == "m"]
        return found[0]

    def test_up_to_three_cues_the_margin_is_the_plain_one(self):
        for count in (1, 2, 3):
            with self.subTest(count=count):
                hit = self.hit(CUES[:count])
                self.assertEqual(hit.meta["via"], "cue")
                self.assertAlmostEqual(hit.meta["cosine"], cue_cosine(CUES[0], CUES[:count]) - MARGIN, places=5)

    def test_every_cue_beyond_the_third_adds_a_step(self):
        for count in (4, 5, 6):
            with self.subTest(count=count):
                hit = self.hit(CUES[:count])
                expected = cue_cosine(CUES[0], CUES[:count]) - MARGIN - STEP * (count - 3)
                self.assertAlmostEqual(hit.meta["cosine"], expected, places=5)

    def test_the_step_is_an_option_and_comes_from_the_preset(self):
        self.assertEqual(self.open().cue_margin_step, STEP)
        self.assertEqual(self.open(path=":memory:", model="bge-m3").cue_margin_step, 0.01)
        hit = self.hit(CUES, cue_margin_step=0.02)
        self.assertAlmostEqual(hit.meta["cosine"], cue_cosine(CUES[0], CUES) - MARGIN - 0.02 * 3, places=5)
        flat = self.hit(CUES, cue_margin_step=0)
        self.assertAlmostEqual(flat.meta["cosine"], cue_cosine(CUES[0], CUES) - MARGIN, places=5)

    def test_a_bad_step_is_refused(self):
        for value in (-0.01, 0.11, "0.01", True, float("nan")):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    self.open(path=":memory:", cue_margin_step=value)


class CuedMemoriesAreMarkedTest(EmbeddingTestBase):
    def test_a_memory_with_cues_is_marked_whichever_way_it_was_found(self):
        be = self.open()
        be.put(TEXT, ref="m", cues=CUES[:3])
        be.put(OTHER, ref="o")
        by_text = {h.ref: h for h in be.find(TEXT, 10)}
        self.assertIs(by_text["m"].meta.get("cued"), True)
        self.assertNotIn("via", by_text["m"].meta)
        self.assertNotIn("cued", by_text["o"].meta)
        by_cue = {h.ref: h for h in be.find(CUES[0], 10)}
        self.assertIs(by_cue["m"].meta.get("cued"), True)

    def test_without_cue_search_nothing_is_marked(self):
        be = self.open(use_cues=False)
        be.put(TEXT, ref="m", cues=CUES[:3])
        self.assertNotIn("cued", be.find(TEXT, 10)[0].meta)


class Store:
    default_min_score = 0.7
    broad_min_score = 0.4
    broad_cued_min_score = 0.5


class StoreWithoutACuedLine:
    default_min_score = 0.7
    broad_min_score = 0.4


class CuedLineTests(StageTestCase):
    def kept(self, stage, store, score, cued):
        candidate = self.cand(score=score, store=store, meta={"cued": True} if cued else {})
        return bool(stage.prepare([candidate], self.ctx()))

    def test_a_memory_with_cues_is_held_to_the_stricter_line_under_broad(self):
        stage = stages.MinScore()
        self.assertTrue(self.kept(stage, Store(), 0.45, cued=False))
        self.assertFalse(self.kept(stage, Store(), 0.45, cued=True))
        self.assertTrue(self.kept(stage, Store(), 0.50, cued=True))

    def test_a_store_without_a_cued_line_keeps_its_line(self):
        stage = stages.MinScore()
        self.assertTrue(self.kept(stage, StoreWithoutACuedLine(), 0.45, cued=True))
        self.assertTrue(self.kept(stage, None, 0.5, cued=True))

    def test_the_precise_profile_is_not_changed(self):
        stage = stages.MinScore(profile="precise")
        self.assertFalse(self.kept(stage, Store(), 0.69, cued=True))
        self.assertTrue(self.kept(stage, Store(), 0.70, cued=True))
        self.assertTrue(self.kept(stage, Store(), 0.70, cued=False))

    def test_an_explicit_value_or_a_per_store_line_wins(self):
        self.assertTrue(self.kept(stages.MinScore(value=0.3), Store(), 0.35, cued=True))
        self.assertTrue(self.kept(stages.MinScore(per_store={"a": 0.3}), Store(), 0.35, cued=True))

    def test_the_hybrid_store_declares_its_cued_line(self):
        self.assertEqual(HybridBackend.broad_cued_min_score, 0.5)


class EmbeddingCuedLineTest(EmbeddingTestBase):
    def test_only_the_measured_model_has_a_cued_line(self):
        self.assertEqual(self.open(path=":memory:", model="bge-m3").broad_cued_min_score, 0.4)
        self.assertIsNone(self.open().broad_cued_min_score)  # the generic preset: its one broad line
        self.assertIsNone(self.open(path=":memory:", model="qwen3-embedding:0.6b").broad_cued_min_score)


class HybridSearchesCuesOnTheVectorSideTest(unittest.TestCase):
    def setUp(self):
        self.server = FakeEmbeddingServer()
        self.addCleanup(self.server.stop)

    def make(self, **options):
        be = HybridBackend([{"type": "sqlite", "path": ":memory:"},
                            {"type": "embedding", "path": ":memory:", "url": self.server.url, "model": "fake-model"}],
                           **options)
        self.addCleanup(be.close)
        be.put(TEXT, ref="m", cues=CUES[:2])
        be.put(OTHER, ref="o")
        return be

    def test_the_keyword_child_does_not_search_by_cues(self):
        be = self.make()
        hit = {h.ref: h for h in be.find(CUES[0], 5)}["m"]
        self.assertIsNone(hit.meta["child_scores"][0])       # the cue's words are not in the text
        self.assertGreater(hit.meta["child_scores"][1], 0.5)  # the vector side finds it by the cue
        self.assertEqual(be.children[0].record("m")["cues"], CUES[:2])  # the cues are still kept there

    def test_the_fused_hit_says_that_the_memory_has_cues_and_how_it_was_found(self):
        be = self.make()
        hit = {h.ref: h for h in be.find(CUES[0], 5)}["m"]
        self.assertIs(hit.meta.get("cued"), True)
        self.assertEqual(hit.meta.get("via"), "cue")
        other = {h.ref: h for h in be.find(OTHER, 5)}["o"]
        self.assertNotIn("cued", other.meta)
        self.assertNotIn("via", other.meta)

    def test_keyword_cues_can_be_switched_on(self):
        be = self.make(keyword_cues=True)
        hit = {h.ref: h for h in be.find(CUES[0], 5)}["m"]
        self.assertGreater(hit.meta["child_scores"][0], 0.0)

    def test_a_bad_keyword_cues_is_refused(self):
        with self.assertRaises(ValueError):
            HybridBackend([{"type": "sqlite", "path": ":memory:"}], keyword_cues="yes")

    def test_a_hybrid_of_keyword_stores_only_keeps_their_cue_search(self):
        be = HybridBackend([{"type": "sqlite", "path": ":memory:"}, {"type": "inmemory"}])
        self.addCleanup(be.close)
        be.put(TEXT, ref="m", cues=CUES[:2])
        hit = {h.ref: h for h in be.find(CUES[0], 5)}["m"]
        self.assertGreater(hit.meta["child_scores"][0], 0.0)


class SwitchingCueSearchOnAStoreTest(unittest.TestCase):
    def test_both_keyword_stores_can_be_told_not_to_search_by_cues(self):
        for make in (lambda: SQLiteBackend(":memory:"), InMemoryBackend):
            be = make()
            self.addCleanup(getattr(be, "close", lambda: None))
            be.put(TEXT, ref="m", cues=CUES[:2])
            self.assertEqual([h.ref for h in be.find(CUES[0], 5)], ["m"])
            be.search_by_cues(False)
            self.assertEqual(be.find(CUES[0], 5), [])
            be.search_by_cues(True)
            self.assertEqual([h.ref for h in be.find(CUES[0], 5)], ["m"])


if __name__ == "__main__":
    unittest.main()
