"""The vector store's numpy path (`fast_scan`): it may only be faster, never different.

Every check here opens two stores over the same memories, one with `fast_scan=True` and one with `False`, and
asks for the very same hits: refs, order, scores, cosines, the "via" and "cued" marks. The tests that need numpy
are skipped where it is not installed (the store then scans the way it always did, whatever the option says).
"""
import os
import unittest
from unittest import mock

from feiyu_memgate.backends import embedding as embedding_module
from feiyu_memgate.backends.embedding import EmbeddingBackend

from tests import test_backend_embedding as base
from tests.test_backend_embedding import EmbeddingTestBase

HAS_NUMPY = embedding_module._numpy() is not None
needs_numpy = unittest.skipUnless(HAS_NUMPY, "numpy is not installed")

WORDS = ("tea", "green", "black", "coffee", "morning", "walk", "river", "cat", "dog", "garden", "rain", "book",
         "train", "station", "sister", "birthday", "cake", "piano", "lesson", "doctor", "tooth", "bicycle", "red",
         "blue", "window", "kitchen", "soup", "noodle", "market", "friday", "乌龙茶", "散步", "下雨", "生日", "钢琴",
         "牙医", "自行车", "厨房", "面条", "周五")


def text_of(i):
    """A memory text made of a few of WORDS, different for every i, in a fixed way."""
    picks = [WORDS[(i * k + k * k) % len(WORDS)] for k in (1, 3, 7, 11, 13)[: 2 + i % 4]]
    return " ".join(picks) + " %d" % (i % 9)


def seen(hits):
    return [(h.ref, h.score, h.text, h.date, sorted(h.meta.items()), sorted(h.fields.items())) for h in hits]


QUERIES = ["green tea in the morning", "a walk by the river", "乌龙茶", "生日 cake", "piano lesson friday",
           "the cat and the dog", "下雨 散步", "train station", "red bicycle", "kitchen soup noodle", "tooth doctor",
           "nothing like any of them xyzzy", "tea", "周五 面条 market"]


class Pair(EmbeddingTestBase):
    """Two stores, `fast` and `plain`, filled the same way by fill()."""

    def setUp(self):
        super().setUp()
        folder = os.path.dirname(self.path)
        self.fast = self.open(os.path.join(folder, "fast.db"), fast_scan=True)
        self.plain = self.open(os.path.join(folder, "plain.db"), fast_scan=False)

    def both(self, do):
        return do(self.fast), do(self.plain)

    def fill(self, count=120, cues=True):
        items = []
        for i in range(count):
            item = {"text": text_of(i), "ref": "m%03d" % i, "date": "2026-01-%02d" % (1 + i % 28)}
            if cues and i % 3 == 0:
                item["cues"] = [WORDS[(i + k) % len(WORDS)] + " " + WORDS[(i * 5 + k) % len(WORDS)]
                                for k in range(1 + i % 6)]
            if i % 10 == 0:
                item["fields"] = {"kind": "identity"}
            items.append(item)
        # the same text under several refs: equal cosines, so the order among them is decided by the ref
        items += [{"text": text_of(4), "ref": "twin%d" % n} for n in range(6)]
        self.both(lambda be: be.put_many(items))

    def same_everywhere(self):
        for query in QUERIES:
            for limit in (1, 3, 8, 500):
                fast, plain = self.both(lambda be: seen(be.find(query, limit)))
                self.assertEqual(fast, plain, (query, limit))
        for ref in ("m000", "m004", "m045", "twin2", "m119", "not-there"):
            for limit in (1, 5, 500):
                fast, plain = self.both(lambda be: seen(be.neighbours(ref, limit)))
                self.assertEqual(fast, plain, (ref, limit))


class OptionTest(EmbeddingTestBase):
    def test_the_option_must_be_true_or_false(self):
        for bad in ("yes", 1, None, "auto"):
            with self.assertRaises(ValueError):
                EmbeddingBackend(self.path, self.server.url, "fake-model", fast_scan=bad)

    def test_it_is_off_unless_switched_on(self):
        self.assertFalse(self.open().fast_scan)
        self.assertTrue(self.open(self.path + "2", fast_scan=True).fast_scan)

    def test_a_store_that_did_not_ask_never_looks_for_numpy(self):
        # Loading numpy can block for good in some processes (on Windows, while another thread waits on a piped
        # standard input), so a store must not touch it unless its configuration says so.
        with mock.patch.object(embedding_module, "_numpy", side_effect=AssertionError("looked for numpy")):
            for n, options in enumerate(({}, {"fast_scan": False})):
                be = self.open(self.path + str(n), **options)
                be.put_many([{"text": text_of(i), "ref": "m%d" % i} for i in range(10)])
                self.assertEqual(len(be.find("green tea in the morning", 3)), 3)
                self.assertEqual(len(be.neighbours("m3", 3)), 3)

    def test_numpy_is_looked_for_when_the_store_opens_and_never_during_a_search(self):
        with mock.patch.object(embedding_module, "_numpy", side_effect=embedding_module._numpy) as looked:
            be = self.open(fast_scan=True)
            self.assertEqual(looked.call_count, 1)
            be.put_many([{"text": text_of(i), "ref": "m%d" % i, "cues": ["tea time"]} for i in range(10)])
            self.assertEqual(len(be.find("green tea in the morning", 3)), 3)
            self.assertEqual(len(be.neighbours("m3", 3)), 3)
            self.assertEqual(looked.call_count, 1)

    def test_asked_for_without_numpy_the_store_says_so_and_scans_the_plain_way(self):
        with mock.patch.object(embedding_module, "_numpy", lambda: None):
            with self.assertLogs("feiyu_memgate.backends.embedding", "WARNING") as logs:
                be = self.open(fast_scan=True)
            self.assertEqual(len([line for line in logs.output if "numpy" in line]), 1)
            be.put_many([{"text": text_of(i), "ref": "m%d" % i, "cues": ["tea time"]} for i in range(30)])
            calls = []
            real = embedding_module._sumprod
            with mock.patch.object(embedding_module, "_sumprod", lambda a, b: calls.append(1) or real(a, b)):
                hits = be.find("green tea in the morning", 5)
                near = be.neighbours("m3", 5)
        self.assertEqual(len(hits), 5)
        self.assertEqual(len(near), 5)
        self.assertGreaterEqual(len(calls), 30 + 30 + 29)  # every text and every cue for find, every other text


@needs_numpy
class SameHitsTest(Pair):
    def test_find_and_neighbours_give_the_same_hits_with_and_without_numpy(self):
        self.fill()
        self.same_everywhere()

    def test_the_same_without_cues_in_the_store(self):
        self.fill(cues=False)
        self.same_everywhere()

    def test_the_same_when_the_store_does_not_search_by_cues(self):
        folder = os.path.dirname(self.path)
        self.fast = self.open(os.path.join(folder, "fast-nc.db"), fast_scan=True, use_cues=False)
        self.plain = self.open(os.path.join(folder, "plain-nc.db"), fast_scan=False, use_cues=False)
        self.fill()
        self.same_everywhere()

    def test_an_empty_store_and_a_store_of_one(self):
        self.same_everywhere()
        self.both(lambda be: be.put("green tea in the morning", ref="m000"))
        self.same_everywhere()

    def test_memories_that_are_almost_the_same_keep_their_exact_order(self):
        # Forty vectors that differ from each other by less than single precision can tell in a dot product: the
        # numpy pass cannot rank them, so all of them must go to the exact pass.
        def close(text, dims=base.DIMS):
            vec = [0.0] * dims
            vec[0] = 1.0
            if text.startswith("near"):
                n = int(text.split()[1])
                vec[1 + n % 7] = 1e-4 * (1 + n)
                vec[9] = 3e-5 * (n % 5)
            return vec

        with mock.patch.object(base, "fake_vector", close):
            self.both(lambda be: be.put_many([{"text": "near %d" % n, "ref": "n%02d" % n} for n in range(40)]))
            for limit in (1, 5, 12, 40):
                fast, plain = self.both(lambda be: seen(be.find("the query", limit)))
                self.assertEqual(fast, plain, limit)
                fast, plain = self.both(lambda be: seen(be.neighbours("n07", limit)))
                self.assertEqual(fast, plain, limit)
        self.assertEqual(len(self.fast.find("the query", 12)), 12)

    def test_vectors_that_cannot_be_laid_out_as_a_matrix_are_scanned_the_plain_way(self):
        self.fill(count=40)
        for refuse in (ValueError("vectors of different lengths"), MemoryError()):
            with mock.patch.object(embedding_module, "_Scan", side_effect=refuse) as scan:
                self.both(lambda be: be.put("one more about green tea", ref="extra"))  # a new state of the cache
                self.same_everywhere()
            self.assertEqual(scan.call_count, 1)  # asked once for this state of the cache, not once per search
        self.same_everywhere()

    def test_the_numpy_path_scores_only_a_few_memories_exactly(self):
        self.fill(count=300)
        real = embedding_module._sumprod
        counts = {}
        for name, be in (("fast", self.fast), ("plain", self.plain)):
            be.find("green tea in the morning", 5)  # loads the cache
            calls = []
            with mock.patch.object(embedding_module, "_sumprod", lambda a, b, c=calls: c.append(1) or real(a, b)):
                be.find("a walk by the river", 5)
                be.neighbours("m045", 5)
            counts[name] = len(calls)
        self.assertGreaterEqual(counts["plain"], 306 + 305)
        self.assertLess(counts["fast"], 150)


@needs_numpy
class FollowsWritesTest(Pair):
    def test_after_every_kind_of_write_the_numpy_path_gives_what_the_plain_one_gives(self):
        self.fill(count=60)
        self.same_everywhere()
        self.both(lambda be: be.put("a new memory about green tea and a piano", ref="new1", cues=["music at home"]))
        self.same_everywhere()
        self.both(lambda be: be.put("replaced: the red bicycle was sold", ref="m004"))
        self.same_everywhere()
        self.both(lambda be: be.delete("m000"))
        self.same_everywhere()
        self.both(lambda be: be.set_cues("m045", ["rain on the window", "下雨"]))
        self.same_everywhere()
        self.both(lambda be: be.set_cues("m003", []))
        self.same_everywhere()
        self.assertEqual([h.ref for h in self.fast.find("a new memory about green tea and a piano", 1)], ["new1"])
        self.assertNotIn("m000", [h.ref for h in self.fast.find(text_of(0), 500)])

    def test_a_write_by_another_object_on_the_same_file_is_seen(self):
        self.fill(count=30)
        self.same_everywhere()
        folder = os.path.dirname(self.path)
        for name in ("fast.db", "plain.db"):
            other = self.open(os.path.join(folder, name))
            other.put("the piano lesson moved to friday", ref="other1")
            other.delete("m001")
        self.same_everywhere()
        self.assertEqual(self.fast.find("the piano lesson moved to friday", 1)[0].ref, "other1")


if __name__ == "__main__":
    unittest.main()
