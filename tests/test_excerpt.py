"""A memory longer than the whole budget is delivered as one marked excerpt (step 4a).

`tidy.excerpt_span` picks the piece; the `budget` stage decides when a memory is cut; the answer says so with an
"excerpt" object. A memory that fits is delivered whole, as before.
"""
import copy
import json
import logging
import random
import threading
import unittest
import urllib.request

from feiyu_memgate import config, registry
from feiyu_memgate.backends.inmemory import InMemoryBackend
from feiyu_memgate.client import LocalClient, MemoryClient
from feiyu_memgate.core import stages, tidy
from feiyu_memgate.core.recall import DEFER, KEEP
from feiyu_memgate.errors import ConfigError
from feiyu_memgate.gateway import server as gateway_server
from feiyu_memgate.gateway.app import Gateway
from feiyu_memgate.model import Candidate, ClientPolicy
from tests.test_stages import StageTestCase

TOKEN = "tok-excerpt-own-".ljust(40, "0")


def span(text, query, max_chars):
    start, end = tidy.excerpt_span(text, query, max_chars)
    return text[start:end]


class SpanPropertyTests(unittest.TestCase):
    def sentences(self, count=40):
        return " ".join("Sentence number %d talks about topic%d." % (i, i) for i in range(count))

    def test_bounds_stripping_and_the_query_word(self):
        text = self.sentences()
        for max_chars in (30, 100, 250):
            start, end = tidy.excerpt_span(text, "topic20", max_chars)
            piece = text[start:end]
            self.assertTrue(0 <= start < end <= len(text), (start, end))
            self.assertLessEqual(end - start, max_chars)
            self.assertEqual(piece, piece.strip())
            self.assertIn("topic20", piece)

    def test_deterministic(self):
        text = self.sentences()
        first = tidy.excerpt_span(text, "topic7 topic8", 120)
        for _ in range(5):
            self.assertEqual(tidy.excerpt_span(text, "topic7 topic8", 120), first)

    def test_a_text_that_fits_gives_the_whole_stripped_text(self):
        self.assertEqual(tidy.excerpt_span("  hello world.  ", "world", 50), (2, 14))
        self.assertEqual(tidy.excerpt_span("hello world.", "zzz", 12), (0, 12))  # exactly max_chars
        self.assertEqual(tidy.excerpt_span("\n\n  a b  \n", "", 3), (4, 7))

    def test_random_texts_keep_every_bound(self):
        rng = random.Random(20261129)
        pieces = ["alpha", "beta", "gamma", "。", "！", "?", ".", ";", "\n", " ", "，", "你好", "世界", "x" * 30, "3.5"]
        for _ in range(300):
            text = "".join(rng.choice(pieces) for _ in range(rng.randint(1, 120)))
            query = " ".join(rng.choice(pieces) for _ in range(rng.randint(0, 3)))
            max_chars = rng.randint(1, 80)
            if not text.strip():
                continue
            start, end = tidy.excerpt_span(text, query, max_chars)
            piece = text[start:end]
            self.assertTrue(0 <= start < end <= len(text), (text, query, max_chars, start, end))
            self.assertLessEqual(end - start, max_chars, (text, query, max_chars))
            self.assertEqual(piece, piece.strip(), (text, query, max_chars))
            self.assertEqual(tidy.excerpt_span(text, query, max_chars), (start, end))


class SpanUnitTests(unittest.TestCase):
    def test_units_end_after_each_listed_character(self):
        for ender in "。！？!?；;":
            with self.subTest(ender=ender):
                text = "alpha{0}beta{0}gamma{0}delta{0}".format(ender)
                self.assertEqual(span(text, "gamma", 6), "gamma" + ender)

    def test_a_full_stop_ends_a_unit_before_whitespace_or_at_the_end(self):
        self.assertEqual(span("alpha. beta. gamma. delta.", "gamma", 6), "gamma.")
        self.assertEqual(span("alpha. beta. gamma. delta.", "delta", 6), "delta.")

    def test_a_line_break_ends_a_unit(self):
        self.assertEqual(span("alpha\nbeta\ngamma\ndelta", "gamma", 5), "gamma")
        self.assertEqual(span("alpha\r\nbeta\r\ngamma\r\ndelta", "gamma", 5), "gamma")

    def test_a_decimal_number_does_not_end_a_unit(self):
        text = "Weight is 3.5 kg. Then rest."
        self.assertEqual(span(text, "kg", len("Weight is 3.5 kg.")), "Weight is 3.5 kg.")

    def test_an_over_long_unit_is_cut_at_a_comma_in_its_last_fifth(self):
        text = "a" * 17 + "," + "b" * 30
        self.assertEqual(tidy.excerpt_span(text, "a" * 17, 20), (0, 18))

    def test_an_over_long_unit_is_cut_at_whitespace_in_its_last_fifth(self):
        text = "a" * 18 + " " + "b" * 25
        self.assertEqual(tidy.excerpt_span(text, "a" * 18, 20), (0, 18))

    def test_an_over_long_unit_is_cut_hard_when_there_is_no_place(self):
        text = "a" * 20 + "b" * 20 + "c" * 20
        self.assertEqual(tidy.excerpt_span(text, "b" * 20, 20), (20, 40))

    def test_a_delimiter_outside_the_last_fifth_is_not_used(self):
        text = "aaaaa," + "b" * 40  # the comma is at 5 of 20: not in the last fifth
        self.assertEqual(tidy.excerpt_span(text, "aaaaa", 20), (0, 20))
        self.assertEqual(span(text, "aaaaa", 20), "aaaaa," + "b" * 14)


class SpanSeedTests(unittest.TestCase):
    def test_the_seed_is_the_unit_with_the_rare_query_word(self):
        text = "the cat sat. the dog ran. the rare zebra arrived. the end came."
        self.assertEqual(span(text, "the zebra", len("the rare zebra arrived.")), "the rare zebra arrived.")

    def test_a_word_every_unit_holds_does_not_pull_the_seed_to_the_start(self):
        text = "one fox. two fox. three fox. four fox quokka."
        self.assertEqual(span(text, "fox quokka", len("four fox quokka.")), "four fox quokka.")

    def test_the_earliest_unit_wins_a_tie(self):
        text = "red apple. green pear. red apple."
        self.assertEqual(span(text, "apple", len("red apple.")), "red apple.")
        self.assertEqual(tidy.excerpt_span(text, "apple", len("red apple.")), (0, 10))


class SpanGrowTests(unittest.TestCase):
    def test_growth_prefers_the_side_that_adds_a_new_query_term(self):
        left = "The beta part. The rarequery piece. The plain filler."
        right = "The plain filler. The rarequery piece. The beta part."
        for text, wanted in ((left, "The beta part. The rarequery piece."),
                             (right, "The rarequery piece. The beta part.")):
            with self.subTest(text=text):
                self.assertEqual(span(text, "beta rarequery", 38), wanted)

    def test_a_term_the_span_holds_already_adds_nothing(self):
        text = "The beta part. The rarequery one. The rarequery two. Plain."
        # seed: the first rarequery unit; the second one adds nothing new, the beta unit does
        self.assertEqual(span(text, "beta rarequery", 37), "The beta part. The rarequery one.")

    def test_ties_alternate_after_then_before(self):
        text = "aa1. aa2. aa3. aa4. aa5. aa6. aa7."
        self.assertEqual(span(text, "aa4", 9), "aa4. aa5.")
        self.assertEqual(span(text, "aa4", 14), "aa3. aa4. aa5.")
        self.assertEqual(span(text, "aa4", 19), "aa3. aa4. aa5. aa6.")
        self.assertEqual(span(text, "aa4", 24), "aa2. aa3. aa4. aa5. aa6.")

    def test_when_only_one_side_fits_it_is_taken(self):
        text = "aa1. aa2. aa3. aa4. aa5. aa6. aa7."
        self.assertEqual(span(text, "aa7", 14), "aa5. aa6. aa7.")
        self.assertEqual(span(text, "aa1", 14), "aa1. aa2. aa3.")
        long_after = "aa1. aa2. " + "z" * 30 + "."
        self.assertEqual(span(long_after, "aa2", 14), "aa1. aa2.")

    def test_growth_stops_when_neither_neighbour_fits(self):
        text = "aa1. aa2. aa3. aa4. aa5."
        self.assertEqual(span(text, "aa3", 13), "aa3. aa4.")  # the tie takes the unit after; 14 would not fit


class SpanNoMatchTests(unittest.TestCase):
    TEXT = "aa1. aa2. aa3. aa4. aa5."

    def test_no_shared_term_gives_the_beginning(self):
        self.assertEqual(span(self.TEXT, "zzzz", 14), "aa1. aa2. aa3.")
        self.assertEqual(tidy.excerpt_span(self.TEXT, "zzzz", 14), (0, 14))

    def test_an_empty_query_gives_the_beginning(self):
        for query in ("", "   ", "。，！"):
            self.assertEqual(tidy.excerpt_span(self.TEXT, query, 14), (0, 14), repr(query))

    def test_the_beginning_starts_after_leading_whitespace(self):
        self.assertEqual(span("\n  aa1. aa2. aa3.", "zzzz", 9), "aa1. aa2.")

    def test_the_beginning_of_one_long_unit_is_its_first_piece(self):
        self.assertEqual(tidy.excerpt_span("a" * 50, "zzzz", 20), (0, 20))


class SpanLanguageTests(unittest.TestCase):
    ZH = "今天天气很好。我们去公园散步。公园里有很多樱花。晚上吃了火锅。回家后看了电影。"

    def test_chinese_text(self):
        wanted = "公园里有很多樱花。"
        self.assertEqual(span(self.ZH, "樱花", len(wanted)), wanted)

    def test_chinese_ties_take_the_unit_after_first(self):
        got = span(self.ZH, "樱花", 18)
        self.assertEqual(got, "公园里有很多樱花。晚上吃了火锅。")

    def test_mixed_text(self):
        text = "我今天用 Python 写了一个小工具。Rust 的编译器真的很严格。昨天 deploy 到了服务器!"
        unit2 = "Rust 的编译器真的很严格。"
        unit3 = "昨天 deploy 到了服务器!"
        self.assertEqual(span(text, "Rust 编译器", len(unit2)), unit2)
        self.assertEqual(span(text, "deploy", len(unit3)), unit3)

    def test_a_full_stop_glued_to_chinese_text_is_no_boundary(self):
        text = "alpha.beta.gamma.delta"
        self.assertEqual(tidy.excerpt_span(text, "gamma", 6), (0, 6))  # one unit, cut hard


# ------------------------------------------------------------------------------------------------ the stage


def long_text(length, marker=None):
    """Sentences of 60 characters each up to about `length`, with `marker` in the last third."""
    out = []
    i = 0
    while sum(len(s) + 1 for s in out) < length:
        out.append("Sentence %03d is about nothing in particular here ok." % i)
        i += 1
    if marker:
        out[len(out) * 5 // 6] = marker
    return " ".join(out)


class ExcerptLineStore:
    """Stands for a backend that declares the line a memory has to reach to be delivered as an excerpt."""
    default_min_score = 0.3
    broad_min_score = 0.25
    excerpt_min_score = 0.5


class PreciseOnlyStore:
    """Stands for a backend that declares score lines but none for excerpts."""
    default_min_score = 0.7
    broad_min_score = 0.4


class BudgetExcerptTests(StageTestCase):
    def accept(self, ctx, size):
        ctx.accepted.append(self.cand("x" * size, ref="used%d" % len(ctx.accepted)))

    def test_options_and_defaults(self):
        stage = stages.Budget()
        self.assertEqual((stage.max_chars, stage.excerpt, stage.excerpt_chars, stage.excerpt_room),
                         (1500, True, 600, 200))

    def test_a_memory_that_fits_is_kept_whole_after_excerpted_ones(self):
        ctx = self.ctx(query="marker word")
        stage = stages.Budget(max_chars=1000)
        long = self.cand(long_text(1200, "The marker word lives here."), ref="long")
        self.assertEqual(stage.admit(long, ctx), KEEP)
        self.assertIsNotNone(long.excerpt)
        ctx.accepted.append(long)
        short = self.cand("y" * 300, ref="short")
        self.assertEqual(stage.admit(short, ctx), KEEP)
        self.assertEqual((short.text, short.excerpt), ("y" * 300, None))

    def test_a_memory_longer_than_the_room_but_not_than_the_budget_is_deferred_not_cut(self):
        ctx = self.ctx()
        stage = stages.Budget(max_chars=1000)
        self.accept(ctx, 600)
        middle = self.cand("z" * 700)
        self.assertEqual(stage.admit(middle, ctx), DEFER)
        self.assertEqual((middle.text, middle.excerpt), ("z" * 700, None))
        exact = self.cand("z" * 1000)  # exactly the whole budget: could be delivered whole in an empty answer
        self.assertEqual(stage.admit(exact, ctx), DEFER)
        self.assertEqual(exact.excerpt, None)

    def test_a_memory_longer_than_the_whole_budget_is_excerpted_to_the_smaller_of_the_two_limits(self):
        text = long_text(3000, "The marker word lives here.")
        for used, cap in ((0, 600), (700, 300), (400, 600)):
            with self.subTest(used=used):
                ctx = self.ctx(query="marker word")
                if used:
                    self.accept(ctx, used)
                c = self.cand(text)
                self.assertEqual(stage_admit(c, ctx), KEEP)
                self.assertLessEqual(len(c.text), min(cap, 1000 - used))
                self.assertGreater(len(c.text), min(cap, 1000 - used) - 70)  # about one sentence short at most
                self.assertEqual(c.excerpt, {"start": c.excerpt["start"], "end": c.excerpt["end"], "of": len(text)})
                self.assertEqual(c.text, text[c.excerpt["start"]:c.excerpt["end"]])
                self.assertIn("marker word", c.text)

    def test_the_excerpt_chars_option_is_used(self):
        ctx = self.ctx(query="marker word")
        c = self.cand(long_text(3000, "The marker word lives here."))
        self.assertEqual(stages.Budget(max_chars=1000, excerpt_chars=100).admit(c, ctx), KEEP)
        self.assertLessEqual(len(c.text), 100)
        self.assertIn("marker word", c.text)

    def test_a_small_room_defers_and_the_boundary_excerpts(self):
        text = long_text(3000)
        ctx = self.ctx()
        self.accept(ctx, 850)  # room 150 < 200
        c = self.cand(text)
        self.assertEqual(stages.Budget(max_chars=1000).admit(c, ctx), DEFER)
        self.assertEqual((c.text, c.excerpt), (text, None))
        ctx = self.ctx()
        self.accept(ctx, 800)  # room 200 = excerpt_room
        c = self.cand(text)
        self.assertEqual(stages.Budget(max_chars=1000).admit(c, ctx), KEEP)
        self.assertLessEqual(len(c.text), 200)
        self.assertIsNotNone(c.excerpt)
        ctx = self.ctx()
        self.accept(ctx, 800)
        c = self.cand(text)
        self.assertEqual(stages.Budget(max_chars=1000, excerpt_room=201).admit(c, ctx), DEFER)

    def test_the_query_is_the_requests_query(self):
        text = long_text(3000, "Quokkas hide in the cellar.")
        ctx = self.ctx(query="where do quokkas hide")
        c = self.cand(text)
        stages.Budget().admit(c, ctx)
        self.assertIn("Quokkas hide", c.text)

    def test_the_total_never_exceeds_the_budget(self):
        rng = random.Random(4711)
        for trial in range(300):
            max_chars = rng.choice((150, 400, 1000, 1500))
            stage = stages.Budget(max_chars=max_chars, excerpt_chars=rng.choice((100, 300, 600)),
                                  excerpt_room=rng.choice((50, 200)))
            ctx = self.ctx(query="sentence 017")
            for n in range(rng.randint(1, 8)):
                length = rng.choice((10, 80, 300, 900, 1600, 3000, 9000))
                c = self.cand(long_text(length), ref="c%d" % n)
                before = c.text
                if stage.admit(c, ctx) == KEEP:
                    if c.excerpt is None:
                        self.assertEqual(c.text, before)
                    else:
                        self.assertGreater(len(before), max_chars)
                    ctx.accepted.append(c)
                else:
                    self.assertEqual((c.text, c.excerpt), (before, None))
                self.assertLessEqual(sum(len(k.text) for k in ctx.accepted), max_chars, trial)

    def test_without_excerpt_the_verdicts_are_the_old_ones(self):
        rng = random.Random(99)
        for _ in range(200):
            max_chars = rng.choice((10, 100, 1500))
            stage = stages.Budget(max_chars=max_chars, excerpt=False)
            ctx = self.ctx()
            used = 0
            for n in range(rng.randint(1, 8)):
                length = rng.choice((1, 20, 90, 400, 1600, 5000))
                c = self.cand("w" * length, ref="c%d" % n)
                old = DEFER if length > max_chars - used else KEEP
                self.assertEqual(stage.admit(c, ctx), old)
                self.assertEqual((c.text, c.excerpt), ("w" * length, None))
                if old == KEEP:
                    ctx.accepted.append(c)
                    used += length

    def test_option_validation(self):
        for options in ({"excerpt": "yes"}, {"excerpt": 1}, {"excerpt": None},
                        {"excerpt_chars": 99}, {"excerpt_chars": True}, {"excerpt_chars": "600"},
                        {"excerpt_chars": 600.5}, {"excerpt_chars": None},
                        {"excerpt_room": 49}, {"excerpt_room": False}, {"excerpt_room": "200"},
                        {"excerpt_room": 50.0}, {"excerpt_room": None}):
            with self.subTest(options=options):
                with self.assertRaises(ConfigError) as caught:
                    stages.Budget(**options)
                self.assertIn("budget", str(caught.exception))
                with self.assertRaises(ConfigError):
                    registry.create("recall_stage", dict(options, type="budget"))
        stage = stages.Budget(excerpt=False, excerpt_chars=100, excerpt_room=50)
        self.assertEqual((stage.excerpt, stage.excerpt_chars, stage.excerpt_room), (False, 100, 50))
        self.assertEqual(stages.Budget(excerpt_chars=5000).excerpt_chars, 5000)

    def test_a_weak_match_is_left_out_not_excerpted(self):
        # A long text holds some of the words of almost any question, so the line every memory has to pass is
        # too low for it: an excerpt is only cut for a candidate at or above the store's excerpt line.
        text = long_text(3000, "The marker word lives here.")
        store = ExcerptLineStore()
        weak = self.cand(text, score=0.49, store=store)
        self.assertEqual(stages.Budget().admit(weak, self.ctx(query="marker word")), DEFER)
        self.assertEqual((weak.text, weak.excerpt), (text, None))
        strong = self.cand(text, score=0.5, store=store)
        self.assertEqual(stages.Budget().admit(strong, self.ctx(query="marker word")), KEEP)
        self.assertIsNotNone(strong.excerpt)

    def test_the_excerpt_line_does_not_touch_a_memory_that_fits(self):
        short = self.cand("y" * 300, score=0.01, store=ExcerptLineStore())
        self.assertEqual(stages.Budget().admit(short, self.ctx()), KEEP)
        self.assertEqual((short.text, short.excerpt), ("y" * 300, None))

    def test_where_the_excerpt_line_comes_from(self):
        text = long_text(3000)

        def verdict(score, store, **options):
            return stages.Budget(**options).admit(self.cand(text, score=score, store=store), self.ctx())

        # the store's own excerpt line
        self.assertEqual((verdict(0.49, ExcerptLineStore()), verdict(0.5, ExcerptLineStore())), (DEFER, KEEP))
        # a store without one: the line of its "precise" profile
        self.assertEqual((verdict(0.69, PreciseOnlyStore()), verdict(0.7, PreciseOnlyStore())), (DEFER, KEEP))
        # a store that declares nothing (or no store): 0.5
        self.assertEqual((verdict(0.49, None), verdict(0.5, None)), (DEFER, KEEP))
        self.assertEqual((verdict(0.49, object()), verdict(0.5, object())), (DEFER, KEEP))
        # the option wins over whatever the store declares
        self.assertEqual(verdict(0.2, ExcerptLineStore(), excerpt_min_score=0.2), KEEP)
        self.assertEqual(verdict(0.6, ExcerptLineStore(), excerpt_min_score=0.61), DEFER)
        self.assertEqual(verdict(0.0, ExcerptLineStore(), excerpt_min_score=0), KEEP)
        self.assertIsNone(stages.Budget().excerpt_min_score)

    def test_the_keyword_stores_declare_their_excerpt_line(self):
        from feiyu_memgate.backends.sqlite import SQLiteBackend
        self.assertEqual(InMemoryBackend.excerpt_min_score, 0.5)
        self.assertEqual(SQLiteBackend.excerpt_min_score, 0.5)

    def test_the_excerpt_line_option_is_checked(self):
        for value in (-0.1, 1.1, "0.5", True, float("nan")):
            with self.subTest(value=value):
                with self.assertRaises(ConfigError) as caught:
                    stages.Budget(excerpt_min_score=value)
                self.assertIn("budget", str(caught.exception))
        self.assertEqual(stages.Budget(excerpt_min_score=1).excerpt_min_score, 1)

    def test_a_candidate_item_carries_the_excerpt(self):
        c = Candidate(score=0.5, source="s", store=None, ref="r", text="piece")
        self.assertEqual(sorted(c.as_item()), ["id", "score", "source", "text"])
        c.excerpt = {"start": 3, "end": 8, "of": 20}
        self.assertEqual(c.as_item()["excerpt"], {"start": 3, "end": 8, "of": 20})


def stage_admit(candidate, ctx):
    return stages.Budget(max_chars=1000).admit(candidate, ctx)


# ---------------------------------------------------------------------------------------- the whole way

SENTENCE = "The zeppelin hangar key hangs behind the blue clock."
SHORT = ["Mina likes oolong tea in the morning", "The cat is named Mochi", "Rent is due on the first of the month"]


def whole_memory(noise=""):
    parts = ["Filler line %03d says nothing special at all." % i for i in range(60)]
    parts[45] = SENTENCE
    parts[2] = noise or parts[2]
    return " ".join(parts)


def build(stage_list=None, redactor=None, whole=None):
    store = InMemoryBackend()
    whole = whole if whole is not None else whole_memory()
    long_ref = store.put(whole)
    for text in SHORT:
        store.put(text)
    stage_list = stage_list or [registry.create("recall_stage", {"type": "min_score", "value": 0.05}), "redact",
                                "dedupe", "budget"]
    stage_list = [registry.create("recall_stage", s) if not hasattr(s, "admit") and not hasattr(s, "prepare")
                  else s for s in stage_list]
    redactors = {"private": redactor} if redactor else None
    gateway = Gateway({"m": store}, {"owner": ClientPolicy("owner", recall=("m",), explain=True)}, {"owner": TOKEN},
                      stages=stage_list, redactors=redactors, log=lambda line: None)
    return gateway, long_ref, whole


class GatewayCase(unittest.TestCase):
    QUERY = "zeppelin hangar key behind the blue clock"

    def make(self, **kw):
        gateway, ref, whole = build(**kw)
        self.addCleanup(gateway.close)
        return gateway, ref, whole

    def check_item(self, item, whole, ref=None):
        self.assertIn("excerpt", item)
        e = item["excerpt"]
        self.assertEqual(sorted(e), ["end", "of", "start"])
        self.assertEqual(item["text"], whole[e["start"]:e["end"]])
        self.assertEqual(e["of"], len(whole))
        self.assertIn(SENTENCE, item["text"])
        self.assertLessEqual(len(item["text"]), 600)
        if ref is not None:
            self.assertEqual(item["id"], ref)

    def split(self, results, ref):
        long = [r for r in results if r["id"] == ref]
        short = [r for r in results if r["id"] != ref]
        return long, short


class GatewayExcerptTests(GatewayCase):
    def test_the_long_memory_comes_as_an_excerpt_and_short_ones_whole(self):
        gateway, ref, whole = self.make()
        self.assertGreater(len(whole), 2500)
        reply = gateway.recall("owner", {"query": self.QUERY + " Mina tea Mochi rent"})
        self.assertEqual(reply.status, 200)
        long, short = self.split(reply.body["results"], ref)
        self.assertEqual(len(long), 1)
        self.check_item(long[0], whole, ref)
        self.assertTrue(short)
        for item in short:
            self.assertNotIn("excerpt", item)
            self.assertIn(item["text"], SHORT)
        self.assertEqual(reply.body["more"], 0)
        self.assertLessEqual(sum(len(r["text"]) for r in reply.body["results"]), 1500)

    def test_over_http(self):
        gateway, ref, whole = self.make()
        server = gateway_server.make_server(gateway, "127.0.0.1", 0)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()

        def stop():
            server.shutdown()
            server.server_close()
            thread.join(5)

        self.addCleanup(stop)
        url = "http://127.0.0.1:%d/v1/recall" % server.server_address[1]
        request = urllib.request.Request(
            url, data=json.dumps({"query": self.QUERY + " Mina tea Mochi rent"}).encode(),
            headers={"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=5) as answer:
            body = json.loads(answer.read())
        long, short = self.split(body["results"], ref)
        self.check_item(long[0], whole, ref)
        self.assertTrue(short and all("excerpt" not in r for r in short))

        logging.getLogger("feiyu_memgate.client").addHandler(logging.NullHandler())
        client = MemoryClient("http://127.0.0.1:%d" % server.server_address[1], TOKEN)
        detail = client.recall_detail(self.QUERY)
        self.check_item([r for r in detail["results"] if r["id"] == ref][0], whole)
        listed = client.recall(self.QUERY)
        self.check_item([r for r in listed if r["id"] == ref][0], whole)
        explained = client.explain(self.QUERY)
        self.check_item([r for r in explained["results"] if r["id"] == ref][0], whole)

    def test_the_embedded_client(self):
        gateway, ref, whole = self.make()
        with LocalClient(gateway, client="owner", start=False) as client:
            detail = client.recall_detail(self.QUERY)
            self.check_item([r for r in detail["results"] if r["id"] == ref][0], whole)
            self.assertEqual(detail, client.recall_detail(self.QUERY))
            self.check_item([r for r in client.recall(self.QUERY) if r["id"] == ref][0], whole)
            explained = client.explain(self.QUERY)
            self.check_item([r for r in explained["results"] if r["id"] == ref][0], whole)

    def test_an_explained_recall_shows_the_same_excerpt_object(self):
        gateway, ref, whole = self.make()
        reply = gateway.explain("owner", {"query": self.QUERY + " Mina tea"})
        self.assertEqual(reply.status, 200)
        item = [r for r in reply.body["results"] if r["id"] == ref][0]
        self.check_item(item, whole, ref)
        rows = {c["id"]: c for c in reply.body["candidates"]}
        row = rows[ref]
        self.assertEqual((row["outcome"], row["excerpt"]), ("delivered", item["excerpt"]))
        self.assertTrue(item["text"].startswith(row["text"][:50]))
        # the row's own text is the explain cut (300), which is something else
        self.assertTrue(row.get("cut"))
        for other_id, other in rows.items():
            if other_id != ref:
                self.assertNotIn("excerpt", other)
        recalled = gateway.recall("owner", {"query": self.QUERY + " Mina tea"}).body
        for key in ("results", "more", "failed", "busy"):
            self.assertEqual(reply.body[key], recalled[key], key)

    def test_offsets_refer_to_the_redacted_text(self):
        def redactor(text):
            return text.replace("ZZ-SECRET-ZZ", "[X]")

        noise = " ".join(["ZZ-SECRET-ZZ"] * 40)
        whole = whole_memory(noise)
        gateway, ref, raw = self.make(redactor=redactor, whole=whole)
        redacted = redactor(raw).strip()
        self.assertLess(len(redacted), len(raw) - 300)
        reply = gateway.recall("owner", {"query": self.QUERY})
        item = [r for r in reply.body["results"] if r["id"] == ref][0]
        self.check_item(item, redacted, ref)
        self.assertNotIn("ZZ-SECRET-ZZ", item["text"])

    def test_with_excerpt_off_the_long_memory_is_not_delivered_and_is_counted(self):
        stage_list = [registry.create("recall_stage", {"type": "min_score", "value": 0.05}), "redact", "dedupe",
                      {"type": "budget", "excerpt": False}]
        gateway, ref, whole = self.make(stage_list=stage_list)
        reply = gateway.recall("owner", {"query": self.QUERY + " Mina tea Mochi rent"})
        self.assertEqual(reply.status, 200)
        ids = [r["id"] for r in reply.body["results"]]
        self.assertNotIn(ref, ids)
        self.assertTrue(ids)
        self.assertEqual(reply.body["more"], 1)
        self.assertTrue(all("excerpt" not in r for r in reply.body["results"]))

    def test_the_configuration_switches_it_off(self):
        cfg = {"stores": {"m": {"type": "inmemory"}},
               "clients": {"c": {"token_env": "T", "recall": ["m"]}},
               "recall": {"stages": [{"type": "min_score", "value": 0.05}, "redact", "dedupe",
                                     {"type": "budget", "excerpt": False, "max_chars": 800}]}}
        gateway = config.build_gateway(copy.deepcopy(cfg), env={"T": TOKEN}, log=lambda line: None)
        self.addCleanup(gateway.close)
        budget = gateway.stages[-1]
        self.assertEqual((budget.excerpt, budget.max_chars), (False, 800))
        bad = copy.deepcopy(cfg)
        bad["recall"]["stages"][-1]["excerpt_chars"] = 10
        with self.assertRaises(ConfigError):
            config.build_gateway(bad, env={"T": TOKEN}, log=lambda line: None)


if __name__ == "__main__":
    unittest.main()
