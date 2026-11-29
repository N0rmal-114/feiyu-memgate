"""The terms of the keyword index (scheme 3: words for Latin text, character grams for CJK text).

No network, no model. The invariant comes first: a text made only of CJK characters and dropped characters (spaces,
punctuation, symbols) gives exactly the grams of the old cut (scheme 2) and every score is the same number. The
legacy numbers are computed here, with the old cut, on the same data: a hand-made scheme-2 store opened read-only
searches the way the previous version did.
"""
import json
import os
import random
import sqlite3
import tempfile
import unittest
from unittest import mock

from feiyu_memgate.backends.inmemory import InMemoryBackend
from feiyu_memgate.backends.sqlite import SQLiteBackend
from feiyu_memgate.core.tidy import PreparedQuery, gram_weights, index_grams, normalize, term_set, terms
from feiyu_memgate.errors import BackendError

ACUTE = chr(0x301)  # a combining acute accent
BENCH_DEV = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bench", "dev")


def load_dev():
    with open(os.path.join(BENCH_DEV, "memories.json"), encoding="utf-8") as f:
        memories = json.load(f)
    with open(os.path.join(BENCH_DEV, "queries.json"), encoding="utf-8") as f:
        queries = json.load(f)
    return {ref: m["text"] for ref, m in memories.items()}, [q["query"] for q in queries.values()]


def make_old_store(path, texts, scheme="2"):
    """A database file as the previous version wrote it: memories, the `grams` table cut the old way
    (`scheme` "2": bigrams and single Han ideographs, "1": bigrams only) and the marker."""
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE memories (ref TEXT PRIMARY KEY, text TEXT NOT NULL, created_at INTEGER NOT NULL, date TEXT);
        CREATE TABLE grams (gram TEXT NOT NULL, ref TEXT NOT NULL, PRIMARY KEY (gram, ref)) WITHOUT ROWID;
        CREATE INDEX grams_by_ref ON grams (ref);
        CREATE INDEX memories_by_created ON memories (created_at);
        CREATE TABLE info (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    """)
    for i, (ref, text) in enumerate(texts.items()):
        db.execute("INSERT INTO memories VALUES (?, ?, ?, NULL)", (ref, text, i))
        db.executemany("INSERT OR IGNORE INTO grams VALUES (?, ?)",
                       [(g, ref) for g in index_grams(normalize(text), scheme == "2")])
    db.execute("INSERT INTO info VALUES ('gram_scheme', ?)", (scheme,))
    db.commit()
    db.close()


class CjkInvariantTest(unittest.TestCase):
    """Nothing changes for text made only of CJK characters and dropped characters."""

    @classmethod
    def setUpClass(cls):
        cls.texts, cls.queries = load_dev()

    def test_the_data_is_what_the_invariant_is_about(self):
        # every text and query of the development set is CJK plus dropped characters only
        for text in list(self.texts.values()) + self.queries:
            for char in normalize(text):
                self.assertTrue(
                    "一" <= char <= "鿿" or "㐀" <= char <= "䶿", (text, char))

    def test_the_terms_are_todays_grams(self):
        for text in list(self.texts.values()) + self.queries:
            old = index_grams(normalize(text), True)
            new = terms(text, 3)
            self.assertEqual(set(new), old, text)
            self.assertEqual(len(new), len(set(new)), text)  # no term twice
            self.assertEqual(new, sorted(old), text)
            self.assertEqual(terms(text, 2), sorted(old), text)
            self.assertEqual(terms(text, 1), sorted(index_grams(normalize(text), False)), text)
            self.assertEqual(terms(text, 3, unigrams=False), sorted(index_grams(normalize(text), False)), text)

    def hits_of(self, backend, query):
        return [(h.ref, h.score) for h in backend.find(query, 100000)]

    def test_sqlite_scores_are_the_numbers_of_the_scheme_2_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_path = os.path.join(tmp, "old.db")
            make_old_store(old_path, self.texts)
            old = SQLiteBackend(old_path, writable=False)  # not migrated: it searches with the old cut
            new = SQLiteBackend(os.path.join(tmp, "new.db"))
            try:
                for ref, text in self.texts.items():
                    new.put(text, ref=ref)
                total = 0
                for query in self.queries:
                    before, after = self.hits_of(old, query), self.hits_of(new, query)
                    self.assertEqual(after, before, query)  # same refs, same order, exactly the same floats
                    total += len(before)
                self.assertGreater(total, 5000)  # the comparison covers thousands of (query, memory) hits
            finally:
                old.close()
                new.close()

    def test_inmemory_scores_are_the_numbers_of_the_scheme_2_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_path = os.path.join(tmp, "old.db")
            make_old_store(old_path, self.texts)
            old = SQLiteBackend(old_path, writable=False)
            new = InMemoryBackend()
            try:
                for ref, text in self.texts.items():
                    new.put(text, ref=ref)
                for query in self.queries:
                    before = {r: s for r, s in self.hits_of(old, query)}
                    after = {r: s for r, s in self.hits_of(new, query)}
                    self.assertEqual(after, before, query)
            finally:
                old.close()


class CutTest(unittest.TestCase):
    """What scheme 3 makes of text with word characters in it."""

    def check(self, text, expected, **options):
        self.assertEqual(terms(text, 3, **options), sorted(set(expected)), text)

    def test_the_examples_of_the_design(self):
        self.check("Green tea, 2 cups", ["green", "tea", "2", "cups"])
        self.check("我用Java写", ["我用", "java", "我", "用", "写"])
        self.check("我今年30岁", ["我今", "今年", "30", "我", "今", "年", "岁"])

    def test_punctuation_and_spaces_between_cjk_characters_do_not_break_a_run(self):
        self.check("你好，世界", ["你好", "好世", "世界", "你", "好", "世", "界"])
        self.check("你 好\t世。界", ["你好", "好世", "世界", "你", "好", "世", "界"])
        self.assertEqual(terms("你好，世界"), terms("你好世界"))

    def test_a_word_character_breaks_a_run_and_a_dropped_one_ends_a_word(self):
        self.check("你好a世界", ["你好", "a", "世界", "你", "好", "世", "界"])  # no pair 好世
        self.check("你好 a 世界", ["你好", "a", "世界", "你", "好", "世", "界"])
        self.check("ice-cream/ice_cream", ["ice", "cream"])  # "_" is punctuation
        self.check("tea\ttea  tea", ["tea"])

    def test_single_letters_and_digits_are_words(self):
        self.check("a b 7", ["a", "b", "7"])
        self.check("x", ["x"])

    def test_full_width_letters_and_digits_are_cut_like_the_narrow_ones(self):
        self.check("ＡＢＣ　ｄｅｆ", ["abc", "def"])
        self.check("ｇｒｅｅｎ ｔｅａ １２", ["green", "tea", "12"])
        self.assertEqual(terms("ＪＡＶＡ写"), terms("java写"))

    def test_digits(self):
        self.check("2025年11月", ["2025", "11", "年", "月"])
        self.check("A1B2 c3", ["a1b2", "c3"])

    def test_a_decimal_number_and_an_apostrophe_are_dropped_characters(self):
        self.check("pi is 3.14", ["pi", "is", "3", "14"])
        self.check("don't stop", ["don", "t", "stop"])
        self.check("it’s", ["it", "s"])

    def test_other_alphabets_and_combining_marks_are_word_characters(self):
        self.check("Привет, мир", ["привет", "мир"])
        self.check("Ελληνικά", ["ελληνικά"])
        # NFKC puts the accent into the letter, then lower-case
        self.check("cafe" + ACUTE + " CAF" + chr(0xC9), ["caf" + chr(0xE9)])
        self.check("e" + ACUTE * 2 + "x", [chr(0xE9) + ACUTE + "x"])  # a second mark stays inside its word

    def test_mixed_kana_and_han(self):
        # every pair of adjacent characters of the run, only the Han characters on their own
        self.check("東京タワー", ["東京", "京タ", "タワ", "ワー", "東", "京"])
        self.check("ひらがな漢字", ["ひら", "らが", "がな", "な漢", "漢字", "漢", "字"])
        self.check("あ", [])  # a lone kana is no pair and no ideograph
        self.check("あ", [], unigrams=False)

    def test_hangul(self):
        self.check("한국어 사랑", ["한국", "국어", "어사", "사랑"])  # a space does not break a run
        self.check("나는Java", ["나는", "java"])
        jamo = "".join(chr(code) for code in (0x1112, 0x119E, 0x11AB))
        self.check(jamo, [jamo[:2], jamo[1:]])  # conjoining jamo are CJK too

    def test_half_width_katakana_is_folded_to_the_full_width_ones(self):
        self.assertEqual(terms("ﾀﾜｰ"), terms("タワー"))

    def test_without_unigrams_only_the_pairs_and_the_words_remain(self):
        self.check("我用Java写后端", ["我用", "java", "写后", "后端"], unigrams=False)
        self.check("茶", [], unigrams=False)

    def test_empty_text_and_only_dropped_characters(self):
        for text in ("", " ", "，。！？ \t\n", "---", "©®", "+=<>", chr(0x3000), chr(0xA0)):
            self.assertEqual(terms(text, 3), [], repr(text))
            self.assertEqual(terms(text, 2), [], repr(text))
        self.assertEqual(terms(chr(0x200B)), [chr(0x200B)])  # a zero-width space is not dropped today either

    def test_the_result_is_sorted_and_without_repeats(self):
        found = terms("tea tea 茶茶 tea 茶茶")
        self.assertEqual(found, sorted(set(found)))
        self.assertEqual(found, ["tea", "茶", "茶茶"])

    def test_the_old_schemes_are_the_old_cuts(self):
        for text in ("ab茶", "Green tea, 2 cups", "我用Java写", "", "a"):
            self.assertEqual(terms(text, 2), sorted(index_grams(normalize(text), True)), text)
            self.assertEqual(terms(text, 1), sorted(index_grams(normalize(text), False)), text)
        # English under the old cut: the letter pairs of the text with its spaces removed
        self.assertEqual(terms("green tea", 2), ["ea", "ee", "en", "gr", "nt", "re", "te"])
        with self.assertRaises(ValueError):
            terms("tea", 4)
        with self.assertRaises(ValueError):
            terms("tea", 0)


class WordsOutrankLongTextTest(unittest.TestCase):
    """Cut into letter pairs a long English text holds nearly every pair of any question, so it outranks the short
    memory that holds the question's rare words. Cut into words it does not."""

    QUERY = "which jar holds the zephyrous quillfeather"
    SHORT = "A zephyrous quillfeather sits in the blue jar"
    COMMON = ("the of and to in is you that it he was for on are as with his they at be this from have or by one had "
              "not but what all were when we there can an your which their said if do will each about how up out them "
              "then she many some so these would other into has more her two like him see time could no make than "
              "first been its who now people my made over did down only way find use may water long little very "
              "after words called just where most know get through back much before go good new write our me man too "
              "any day same right look think also around another came come work three word must because does part "
              "even place well such here take why help put different away again off went old number great tell men "
              "say small every found still between name should home big give air line set own under read last never "
              "us left end along while might next sound below saw something thought both few those always show large "
              "often together asked house don world going want school important until form food keep children feet "
              "land side without boy once animals life enough took sometimes four head above kind began almost live "
              "page got earth need far hand high year mother light country father let night picture being study "
              "second soon story since white ever paper hard near sentence better best across during today however "
              "jar holds").split()

    def paragraph(self):
        """About 2,500 characters of common words that holds every letter pair of the query (it is made so:
        a missing pair is added as a two-letter fragment) and none of its rare words."""
        rng = random.Random(11)
        words = []
        while len(" ".join(words)) < 2400:
            words.append(rng.choice(self.COMMON))
        text = " ".join(words)
        pairs = {normalize(self.QUERY)[i:i + 2] for i in range(len(normalize(self.QUERY)) - 1)}
        missing = sorted(p for p in pairs if p not in normalize(text))
        text += " " + " ".join(missing)
        return text

    def corpus(self):
        rng = random.Random(5)
        memories = {"long": self.paragraph(), "short": self.SHORT}
        for i in range(30):  # ordinary memories: they make the common words common
            memories["f%d" % i] = " ".join(rng.choice(self.COMMON) for _ in range(18))
        return memories

    def test_the_case_is_what_it_says_it_is(self):
        memories = self.corpus()
        self.assertGreaterEqual(len(memories["long"]), 2400)
        self.assertLessEqual(len(memories["short"]), 60)
        text = normalize(memories["long"])
        for rare in ("zephyrous", "quillfeather"):
            self.assertNotIn(rare, text)
            self.assertNotIn(rare, " ".join(memories[k] for k in memories if k not in ("short",)))
        wanted = normalize(self.QUERY)
        self.assertTrue(all(wanted[i:i + 2] in text for i in range(len(wanted) - 1)))  # every query pair is in it

    def test_scheme_2_ranks_the_paragraph_first_and_scheme_3_the_short_memory(self):
        memories = self.corpus()
        for scheme, first in ((2, "long"), (3, "short")):
            counts = {}
            for text in memories.values():
                for term in term_set(text, scheme):
                    counts[term] = counts.get(term, 0) + 1
            prepared = PreparedQuery(self.QUERY, gram_weights(self.QUERY, counts.get, len(memories), scheme), scheme)
            ranked = sorted(memories, key=lambda ref: -prepared.score(memories[ref]))
            self.assertEqual(ranked[0], first, scheme)
        self.assertEqual(prepared.score(memories["long"]) < prepared.score(memories["short"]), True)

    def test_a_store_of_the_old_cut_ranks_the_paragraph_first_and_the_migrated_one_the_short_memory(self):
        memories = self.corpus()
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "old.db")
            make_old_store(path, memories)
            old = SQLiteBackend(path, writable=False)
            try:
                self.assertEqual(old.find(self.QUERY, 3)[0].ref, "long")
            finally:
                old.close()
            migrated = SQLiteBackend(path)
            try:
                self.assertEqual(migrated.find(self.QUERY, 3)[0].ref, "short")
                self.assertGreater(migrated.find(self.QUERY, 3)[0].score, 0.5)
            finally:
                migrated.close()

    def test_both_backends_rank_the_short_memory_first(self):
        memories = self.corpus()
        memory_store = InMemoryBackend()
        sqlite_store = SQLiteBackend(":memory:")
        self.addCleanup(sqlite_store.close)
        for ref, text in memories.items():
            memory_store.put(text, ref=ref)
            sqlite_store.put(text, ref=ref)
        for store in (memory_store, sqlite_store):
            hits = store.find(self.QUERY, 5)
            self.assertEqual(hits[0].ref, "short")
            self.assertGreater(hits[0].score, hits[1].score + 0.2)


class MixedTextTest(unittest.TestCase):
    TEXT = "我用Java写后端"

    def stores(self):
        memory_store = InMemoryBackend()
        sqlite_store = SQLiteBackend(":memory:")
        self.addCleanup(sqlite_store.close)
        for store in (memory_store, sqlite_store):
            store.put(self.TEXT, ref="mixed")
            store.put("今天天气不错，适合出去走走", ref="other")
            store.put("Python is a good language", ref="py")
        return memory_store, sqlite_store

    def test_found_by_the_word_and_by_the_chinese_words_but_not_by_a_piece_of_the_word(self):
        for store in self.stores():
            self.assertEqual([h.ref for h in store.find("Java", 5)], ["mixed"], type(store))
            self.assertEqual([h.ref for h in store.find("java", 5)], ["mixed"], type(store))
            self.assertEqual([h.ref for h in store.find("后端", 5)], ["mixed"], type(store))
            self.assertEqual(store.find("ava", 5), [], type(store))
            self.assertEqual(store.find("Jav", 5), [], type(store))
            self.assertEqual(store.find("Pyth", 5), [], type(store))

    def test_a_word_inside_chinese_is_matched_without_spaces_around_it(self):
        for store in self.stores():
            self.assertEqual(store.find("用Java写", 5)[0].ref, "mixed")
            self.assertAlmostEqual(store.find("用Java写", 5)[0].score, 1.0)


class MigrationTest(unittest.TestCase):
    CORPUS = {
        "m0": "I like green tea a lot",
        "m1": "The deploy happens on Friday",
        "m2": "我最喜欢的饮料是乌龙茶",
        "m3": "我用Java写后端，每天写200行",
        "m4": "She said: don't forget the 3.5 kg of oolong tea!",
        "m5": "東京タワーに行った",
    }
    QUERIES = ("green tea", "deploy friday", "喜欢的饮料", "Java后端", "oolong tea kg", "東京タワー", "200行",
               "nothing matches xyzzy")

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = os.path.join(self._tmp.name, "m.db")

    def open(self, **options):
        be = SQLiteBackend(self.path, **options)
        self.addCleanup(be.close)
        return be

    def fresh(self):
        be = SQLiteBackend(os.path.join(self._tmp.name, "fresh.db"))
        self.addCleanup(be.close)
        for ref, text in self.CORPUS.items():
            be.put(text, ref=ref)
        return be

    def answers(self, be):
        return [[(h.ref, h.score) for h in be.find(q, 10)] for q in self.QUERIES]

    def inspect(self):
        """What a second connection sees: table names with their columns, the marker, the rows of every table."""
        db = sqlite3.connect(self.path)
        try:
            tables = {}
            for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"):
                columns = [row[1] for row in db.execute("PRAGMA table_info(%s)" % name)]
                tables[name] = (columns, sorted(db.execute("SELECT * FROM %s" % name).fetchall()))
            return tables
        finally:
            db.close()

    def test_a_writable_open_migrates_a_scheme_2_store(self):
        make_old_store(self.path, self.CORPUS, "2")
        be = self.open()
        found = self.inspect()
        self.assertEqual(dict(found["info"][1])["gram_scheme"], "3")
        self.assertIn("terms", found)
        self.assertEqual(found["grams"][0], ["moved_to_terms"])  # the tombstone
        self.assertEqual(found["grams"][1], [])
        self.assertEqual(len(found["memories"][1]), len(self.CORPUS))
        fresh = self.fresh()
        self.assertEqual(self.answers(be), self.answers(fresh))
        self.assertEqual(be.find("green tea", 1)[0].ref, "m0")

    def test_the_migrated_index_is_the_one_a_fresh_store_builds(self):
        make_old_store(self.path, self.CORPUS, "2")
        self.open().close()
        migrated = self.inspect()["terms"]
        fresh_path = os.path.join(self._tmp.name, "fresh.db")
        self.fresh().close()
        db = sqlite3.connect(fresh_path)
        try:
            built = sorted(db.execute("SELECT * FROM terms").fetchall())
        finally:
            db.close()
        self.assertEqual(migrated[1], built)
        self.assertEqual(migrated[0], ["term", "ref"])

    def test_a_writable_open_migrates_a_scheme_1_store(self):
        make_old_store(self.path, self.CORPUS, "1")
        be = self.open()
        found = self.inspect()
        self.assertEqual(dict(found["info"][1])["gram_scheme"], "3")
        self.assertEqual(found["grams"][0], ["moved_to_terms"])
        self.assertEqual(self.answers(be), self.answers(self.fresh()))

    def test_a_store_with_no_marker_at_all_is_migrated_too(self):
        make_old_store(self.path, self.CORPUS, "1")
        db = sqlite3.connect(self.path)
        db.execute("DELETE FROM info")
        db.commit()
        db.close()
        be = self.open()
        self.assertEqual(dict(self.inspect()["info"][1])["gram_scheme"], "3")
        self.assertEqual(self.answers(be), self.answers(self.fresh()))

    def test_the_migration_reads_the_texts_in_batches(self):
        make_old_store(self.path, self.CORPUS, "2")
        from feiyu_memgate.backends import sqlite as sqlite_mod
        with mock.patch.object(sqlite_mod, "SCAN_BATCH", 2):
            be = self.open()
        self.assertEqual(self.answers(be), self.answers(self.fresh()))

    def test_a_read_only_open_does_not_touch_the_store_and_searches_with_the_old_cut(self):
        for scheme in ("2", "1"):
            with self.subTest(scheme=scheme):
                if os.path.exists(self.path):
                    os.remove(self.path)
                make_old_store(self.path, self.CORPUS, scheme)
                before = self.inspect()
                be = self.open(writable=False)
                self.assertEqual(be.find("green tea", 1)[0].ref, "m0")
                self.assertEqual(self.inspect()["grams"], before["grams"])
                self.assertEqual(self.inspect()["memories"], before["memories"])
                self.assertEqual(dict(self.inspect()["info"][1]), {"gram_scheme": scheme})
                self.assertNotIn("terms", self.inspect())
                # the numbers are those of the old cut: letter pairs, not words ("greentea" -> gr, re, ee, ...)
                counts = {}
                for text in self.CORPUS.values():
                    for gram in term_set(text, int(scheme)):
                        counts[gram] = counts.get(gram, 0) + 1
                weights = gram_weights("green tea", counts.get, len(self.CORPUS), int(scheme))
                expected = PreparedQuery("green tea", weights, int(scheme))
                for hit in be.find("green tea", 10):
                    self.assertEqual(hit.score, expected.score(hit.text))
                self.assertGreater(len(be.find("green tea", 10)), 1)  # letter pairs: more than the one memory has it
                self.assertEqual([h.ref for h in be.find("Java", 10)][:1], ["m3"])
                with self.assertRaises(PermissionError):
                    be.put("x y")
                be.close()

    def test_two_opens_one_after_the_other_migrate_once(self):
        make_old_store(self.path, self.CORPUS, "2")
        self.open().close()
        with mock.patch("feiyu_memgate.backends.sqlite.terms", side_effect=AssertionError("indexed again")):
            second = self.open()
        self.assertEqual(dict(self.inspect()["info"][1])["gram_scheme"], "3")
        self.assertEqual(second.find("green tea", 1)[0].ref, "m0")

    def test_an_open_that_looked_before_the_other_process_migrated_does_not_do_it_again(self):
        make_old_store(self.path, self.CORPUS, "2")
        self.open().close()
        real = SQLiteBackend._marker
        calls = []

        def stale_first(self):
            calls.append(1)
            return "2" if len(calls) == 1 else real(self)  # the first look is out of date, the second is not

        with mock.patch.object(SQLiteBackend, "_marker", stale_first), \
                mock.patch("feiyu_memgate.backends.sqlite.terms", side_effect=AssertionError("indexed again")):
            be = self.open()
        self.assertEqual(len(calls), 2)  # it read the marker again under the write lock
        self.assertEqual(be.find("green tea", 1)[0].ref, "m0")
        self.assertEqual(self.inspect()["grams"][0], ["moved_to_terms"])

    def test_a_migration_that_fails_midway_leaves_the_store_as_it_was(self):
        make_old_store(self.path, self.CORPUS, "2")
        before = self.inspect()
        real = terms
        calls = []

        def failing(*args, **kw):
            calls.append(1)
            if len(calls) == 3:
                raise ValueError("cannot index the third memory")
            return real(*args, **kw)

        with mock.patch("feiyu_memgate.backends.sqlite.terms", failing):
            with self.assertRaises(ValueError):
                SQLiteBackend(self.path)
        self.assertEqual(self.inspect(), before)  # marker, tables, rows: everything
        self.assertNotIn("terms", self.inspect())
        again = self.open()  # and a later open still migrates it
        self.assertEqual(self.answers(again), self.answers(self.fresh()))

    def test_a_marker_from_a_newer_version_is_refused(self):
        for writable in (True, False):
            with self.subTest(writable=writable):
                if os.path.exists(self.path):
                    os.remove(self.path)
                make_old_store(self.path, self.CORPUS, "2")
                db = sqlite3.connect(self.path)
                db.execute("UPDATE info SET value = '4'")
                db.commit()
                db.close()
                before = self.inspect()
                with self.assertRaises(BackendError) as caught:
                    SQLiteBackend(self.path, writable=writable)
                self.assertIn("newer version", str(caught.exception))
                self.assertEqual(self.inspect(), before)

    def test_an_older_version_run_against_a_migrated_file_fails_instead_of_finding_nothing(self):
        make_old_store(self.path, self.CORPUS, "2")
        self.open().close()
        db = sqlite3.connect(self.path)
        try:
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("SELECT ref FROM grams WHERE gram = ?", ("tea",)).fetchall()
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("SELECT COUNT(*) FROM (SELECT 1 FROM grams WHERE gram = ? LIMIT ?)", ("tea", 5)).fetchone()
            # what the older code does first when it opens the file: its schema script finds the tombstone where
            # it expects the index (the table is not created again, the index on `ref` has no such column), so
            # it cannot even open the file
            with self.assertRaises(sqlite3.OperationalError):
                db.executescript("CREATE TABLE IF NOT EXISTS grams (gram TEXT NOT NULL, ref TEXT NOT NULL, "
                                 "PRIMARY KEY (gram, ref)) WITHOUT ROWID; "
                                 "CREATE INDEX IF NOT EXISTS grams_by_ref ON grams (ref);")
        finally:
            db.close()

    def test_a_new_store_has_the_current_marker_the_terms_and_the_tombstone(self):
        be = self.open()
        be.put("乌龙茶 and Green Tea", ref="a")
        found = self.inspect()
        self.assertEqual(dict(found["info"][1])["gram_scheme"], "3")
        self.assertEqual(found["grams"][0], ["moved_to_terms"])
        self.assertEqual({t for t, ref in found["terms"][1] if ref == "a"},
                         {"乌龙", "龙茶", "乌", "龙", "茶", "and", "green", "tea"})
        be.put("红茶", ref="a")  # replacing a memory replaces its terms
        self.assertEqual({t for t, ref in self.inspect()["terms"][1]}, {"红茶", "红", "茶"})
        self.assertTrue(be.delete("a"))
        self.assertEqual(self.inspect()["terms"][1], [])

    def test_a_read_only_open_of_a_file_nobody_used_yet_finds_nothing_and_does_not_fail(self):
        be = self.open(writable=False)
        self.assertEqual(be.find("anything at all", 5), [])
        self.assertEqual(be.count(), 0)

    def test_a_read_only_open_of_memories_without_any_index_finds_nothing_and_does_not_fail(self):
        # a file that has the memories table but was never indexed by this backend (no marker, no index table):
        # as before, a read-only open cannot build an index, so it finds nothing; it must not raise
        db = sqlite3.connect(self.path)
        db.execute("CREATE TABLE memories (ref TEXT PRIMARY KEY, text TEXT NOT NULL, created_at INTEGER NOT NULL, "
                   "date TEXT)")
        db.execute("INSERT INTO memories VALUES ('a', 'green tea', 1, NULL)")
        db.commit()
        db.close()
        be = self.open(writable=False)
        self.assertEqual(be.find("green tea", 5), [])
        self.assertEqual(be.count(), 1)

    def test_the_migration_does_not_keep_the_old_index_beside_the_new_one(self):
        # the pages of the old index are given back before the new one is written, so the file does not end up
        # holding both: after migrating, it is no bigger than a store that was built with the new index
        texts = {"m%04d" % i: " ".join("word%d" % ((i * 7 + k * 13) % 900) for k in range(60)) for i in range(400)}
        make_old_store(self.path, texts, "2")
        old_size = os.path.getsize(self.path)
        self.open().close()
        self.assertLessEqual(os.path.getsize(self.path), old_size)


class BackendsAgreeOnMixedTextTest(unittest.TestCase):
    CORPUS = [
        "I like green tea with honey, 2 cups a day",
        "我用Java写后端，也写一点Python",
        "今天是2026年11月29日，天气很好",
        "東京タワーに行った。ラーメンも食べた",
        "한국어를 공부하고 있어요 Seoul 2025",
        "Привет, как дела? Меня зовут Анна",
        "The deploy happens on Friday afternoon, v2.1.0 goes out",
        "不吃香菜，不吃 cilantro, no coriander",
        "  ,,, ！！！  ",
        "a",
    ]
    QUERIES = ("green tea", "Java后端", "2026年11月", "東京タワー", "공부", "Привет Анна", "deploy v2 friday",
               "香菜 cilantro", "tea 茶", "Python", "a", "日期")

    def test_same_scores_and_order(self):
        memory_store = InMemoryBackend()
        sqlite_store = SQLiteBackend(":memory:")
        self.addCleanup(sqlite_store.close)
        for i, text in enumerate(self.CORPUS):
            memory_store.put(text, ref="r%d" % i)
            sqlite_store.put(text, ref="r%d" % i)
        for query in self.QUERIES:
            a = [(h.ref, h.score) for h in memory_store.find(query, 20)]
            b = [(h.ref, h.score) for h in sqlite_store.find(query, 20)]
            self.assertEqual(sorted(a), sorted(b), query)
            self.assertEqual([s for _, s in a], [s for _, s in b], query)


if __name__ == "__main__":
    unittest.main()
