"""The keyword store scores a candidate from its index instead of cutting the text again: never a different
hit, only less work.

Every check opens two stores over the same memories. `indexed` works the way the store does; `plain` has the
shortcut switched off (`_index_scores = False`), so it cuts every candidate's text and cues the way the store
always did. Both must give the very same hits: refs, order, scores, the "via" mark, fields.
"""
import os
import tempfile
import unicodedata
import unittest
from types import SimpleNamespace
from unittest import mock

from feiyu_memgate.backends import sqlite as sqlite_module
from feiyu_memgate.backends.sqlite import SQLiteBackend
from feiyu_memgate.core import tidy
from feiyu_memgate.core.tidy import PreparedQuery, gram_weights, term_set

WORDS = ("tea", "green", "black", "coffee", "morning", "walk", "river", "cat", "dog", "garden", "rain", "book",
         "train", "station", "sister", "birthday", "cake", "piano", "lesson", "doctor", "tooth", "bicycle", "red",
         "blue", "window", "kitchen", "soup", "noodle", "market", "friday", "乌龙茶", "散步", "下雨", "生日", "钢琴",
         "牙医", "自行车", "厨房", "面条", "周五", "我", "的", "喜欢", "Ｊａｖａ", "Café", "２０２６")
JOINS = (" ", "，", "", " - ", "。", "\n")


def text_of(i, low=3):
    """A memory text of a few WORDS, different for every i, in a fixed way; the joins mix spaces, Chinese
    punctuation and nothing at all."""
    picks = [WORDS[(i * k + k * k) % len(WORDS)] for k in (1, 3, 7, 11, 13, 17, 19)[: low + i % 4]]
    out = picks[0]
    for n, word in enumerate(picks[1:]):
        out += JOINS[(i + n) % len(JOINS)] + word
    return out


def cue_of(i):
    """A recall cue: a short text_of without a line break."""
    return text_of(i, low=1).replace("\n", " ")[:60]


def seen(hits):
    return [(h.ref, h.score, h.text, h.date, sorted(h.meta.items()), sorted(h.fields.items())) for h in hits]


QUERIES = ["green tea in the morning", "a walk by the river", "乌龙茶", "生日 cake", "piano lesson friday",
           "the cat and the dog", "下雨 散步", "train station", "red bicycle", "kitchen soup noodle", "tooth doctor",
           "nothing like any of them xyzzy", "tea", "周五 面条 market", "我喜欢的钢琴", "java café 2026", "a", "我",
           "，。", ""]


class Pair(unittest.TestCase):
    """Two stores, `indexed` and `plain`, filled the same way by fill()."""

    options: dict = {}

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.indexed = self.open("indexed.db", **self.options)
        self.plain = self.open("plain.db", **self.options)
        self.plain._index_scores = False

    def open(self, name, **options):
        be = SQLiteBackend(os.path.join(self._tmp.name, name), **options)
        self.addCleanup(be.close)
        return be

    def both(self, do):
        return do(self.indexed), do(self.plain)

    def fill(self, count=150, cues=True):
        items = []
        for i in range(count):
            item = {"text": text_of(i), "ref": "m%03d" % i, "date": "2026-01-%02d" % (1 + i % 28)}
            if cues and i % 3 == 0:
                item["cues"] = [cue_of(i * 7 + k) for k in range(1 + i % 4)]
            if i % 10 == 0:
                item["fields"] = {"kind": "identity"}
            items.append(item)
        # the same text under several refs: equal scores, so the order among them must not move either
        items += [{"text": text_of(4), "ref": "twin%d" % n} for n in range(6)]
        # a text and a cue with nothing to index
        items += [{"text": "，。！", "ref": "empty", "cues": ["……", "green tea"]}]
        for item in items:
            self.both(lambda be: be.put(**item))

    def same_everywhere(self):
        for query in QUERIES:
            for limit in (1, 3, 8, 500):
                indexed, plain = self.both(lambda be: seen(be.find(query, limit)))
                self.assertEqual(indexed, plain, (query, limit))


class SameHitsTest(Pair):
    def test_the_same_hits_with_and_without_the_shortcut(self):
        self.fill()
        self.same_everywhere()
        self.assertTrue(self.indexed.find("green tea in the morning", 5))  # the comparison is not of nothing

    def test_the_same_without_cues_in_the_store(self):
        self.fill(cues=False)
        self.same_everywhere()

    def test_a_memory_found_through_a_cue_alone_keeps_its_score_and_mark(self):
        self.both(lambda be: be.put("the dentist appointment", ref="a", cues=["牙医 周五", "tooth doctor friday"]))
        self.both(lambda be: be.put("something else entirely", ref="b", cues=["piano"]))
        self.same_everywhere()
        hit = self.indexed.find("tooth doctor", 3)[0]
        self.assertEqual((hit.ref, hit.meta.get("via")), ("a", "cue"))

    def test_after_every_kind_of_write(self):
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
        self.assertEqual(self.indexed.find("replaced: the red bicycle was sold", 1)[0].ref, "m004")
        self.assertNotIn("m000", [h.ref for h in self.indexed.find(text_of(0), 500)])


class CueMarginTest(SameHitsTest):
    options = {"cue_margin": 0.1}


class TextOnlyTest(SameHitsTest):
    options = {"use_cues": False}

    def test_a_memory_found_through_a_cue_alone_keeps_its_score_and_mark(self):
        self.both(lambda be: be.put("the dentist appointment", ref="a", cues=["tooth doctor friday"]))
        self.same_everywhere()
        self.assertEqual(self.indexed.find("tooth doctor", 3), [])


class SmallBudgetTest(SameHitsTest):
    """With an index budget too small for the rows of the query's terms, the store asks the index about the
    terms it could not read to the end, for the candidates only; the hits are still the same."""
    options = {"max_postings": 25}


class TinyBudgetTest(SameHitsTest):
    options = {"max_postings": 3}


class SmallBudgetCuttingTest(SameHitsTest):
    """More terms left unread than the store will ask the index about: it cuts the texts, as it always did."""
    options = {"max_postings": 25}

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(sqlite_module, "INDEX_LOOKUP_TERMS", 0)
        patcher.start()
        self.addCleanup(patcher.stop)


class FewCandidatesTest(SameHitsTest):
    options = {"max_candidates": 7}


class WrittenDuringASearchTest(Pair):
    """Another connection writes between the moment a search has read the index rows and the moment it reads
    the texts: the hits must be what the store gave before the shortcut, scored from the texts and cues it
    returns, not from index rows that are no longer theirs."""

    def writing_after_the_candidates(self, write):
        for name, be in (("indexed.db", self.indexed), ("plain.db", self.plain)):
            other = self.open(name)  # a second connection to the same file

            def then_written(db, prepared, run, real=be._candidates, other=other):
                got = real(db, prepared, run)
                write(other)
                return got

            be._candidates = then_written

    def test_a_memory_replaced_meanwhile_is_scored_from_the_text_it_returns(self):
        self.fill(count=60)
        query = text_of(4)
        new_text = sorted(term_set(query))[0] + " zzzqqq"
        self.writing_after_the_candidates(lambda other: other.put(new_text, ref="m004"))
        indexed, plain = self.both(lambda be: seen(be.find(query, 500)))
        self.assertEqual(indexed, plain)
        self.assertIn(new_text, [hit[2] for hit in indexed])

    def test_cues_written_meanwhile_count_as_they_did(self):
        self.fill(count=60, cues=False)
        query = text_of(4)
        weakest = self.plain.find(query, 500)[-1].ref  # a candidate that shares little with the query
        self.writing_after_the_candidates(lambda other: other.set_cues(weakest, [query.replace(chr(10), " ")[:60]]))
        indexed, plain = self.both(lambda be: seen(be.find(query, 500)))
        self.assertEqual(indexed, plain)
        self.assertEqual([hit[4] for hit in indexed if hit[0] == weakest], [[("via", "cue")]])


def cuts_during(be, query, limit=5):
    """How many texts are cut into terms while `be` answers `query`."""
    real = tidy.term_set
    calls = []
    with mock.patch.object(tidy, "term_set", lambda *a, **k: calls.append(1) or real(*a, **k)):
        be.find(query, limit)
    return len(calls)


class LessWorkTest(Pair):
    def test_the_texts_of_the_candidates_are_not_cut_again(self):
        self.fill(count=300, cues=False)
        found = len(self.plain.find("green tea in the morning", 500))
        self.assertGreater(found, 50)
        self.assertGreaterEqual(cuts_during(self.plain, "green tea in the morning"), found)
        self.assertLessEqual(cuts_during(self.indexed, "green tea in the morning"), 5)  # the query itself

    def test_only_the_cues_of_memories_a_cue_led_to_are_cut(self):
        self.fill(count=300, cues=False)
        before = cuts_during(self.indexed, "green tea in the morning")
        self.both(lambda be: be.put("unrelated words here", ref="c1", cues=["green tea", "piano", "black coffee"]))
        self.both(lambda be: be.put("green tea again", ref="c2", cues=["piano", "river walk"]))
        self.assertEqual(cuts_during(self.indexed, "green tea in the morning"), before + 3)  # the three cues of c1
        self.same_everywhere()

    def small(self):
        store = self.open("small.db", max_postings=25)
        for i in range(300):
            store.put(text_of(i), ref="m%03d" % i)
        return store

    def test_a_budget_too_small_for_the_rows_asks_the_index_about_the_rest(self):
        self.assertLessEqual(cuts_during(self.small(), "green tea in the morning"), 5)  # the query itself

    def test_too_many_terms_left_unread_fall_back_to_cutting(self):
        store = self.small()
        with mock.patch.object(sqlite_module, "INDEX_LOOKUP_TERMS", 2):
            self.assertGreater(cuts_during(store, "green tea in the morning"), 10)


class HeldScoreTest(unittest.TestCase):
    def test_the_score_of_the_terms_held_is_the_score_of_the_text(self):
        texts = [text_of(i) for i in range(80)] + ["", "，。", "green tea in the morning", "乌龙茶"]
        for query in QUERIES:
            weights = gram_weights(query, {"tea": 3, "green": 40, "乌龙": 2, "我": 70}.get, 90)
            prepared = PreparedQuery(query, weights)
            if len(prepared.norm) < 2:
                continue  # such a query is not scored by its terms
            for text in texts:
                self.assertEqual(prepared.held_score(term_set(text)), prepared.score(text), (query, text))
                held = {term for term in term_set(text) if term in weights}
                self.assertEqual(prepared.held_score(held), prepared.score(text), (query, text))

    def test_a_weighted_score_normalises_the_text_once(self):
        calls = []
        counting = SimpleNamespace(
            normalize=lambda form, text: calls.append(text) or unicodedata.normalize(form, text),
            category=unicodedata.category)
        prepared = PreparedQuery("green tea", gram_weights("green tea", {"tea": 3}.get, 90))
        with mock.patch.object(tidy, "unicodedata", counting):
            self.assertGreater(prepared.score("I like green tea"), 0.0)
            self.assertEqual(prepared.score("，。"), 0.0)
        self.assertEqual(calls, ["I like green tea", "，。"])


if __name__ == "__main__":
    unittest.main()
