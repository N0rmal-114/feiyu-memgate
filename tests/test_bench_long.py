"""bench/long: the world validator (validate.py), the authoring tool (long_tool.py) and the runner (run.py).

The real sizes of a world (60 memories, 18 to 22 of them long, 30 cases) would make every fixture huge, so the
tests build tiny worlds and give the validator and the tool a smaller `SIZES` (the dict the real constants fill);
one test pins the real constants. The runner uses the keyword store: no network.
"""
import importlib.util
import io
import json
import logging
import os
import sys
import tempfile
import unittest
from unittest import mock

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
_LONG = os.path.join(_ROOT, "bench", "long")


def _load(name):
    """A module of bench/long under the name the other scripts of the folder give it (one copy for all)."""
    key = "bench_long_" + name
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, os.path.join(_LONG, name + ".py"))
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        spec.loader.exec_module(module)
    return sys.modules[key]


validate = _load("validate")
tool = _load("long_tool")
run = _load("run")

logging.getLogger("feiyu_memgate.backends.embedding").addHandler(logging.NullHandler())

TINY = {
    "memories": 8, "short": (12, 60), "long_len": (62, 100), "long_count": (3, 3), "big": (70, 1), "huge": (90, 1),
    "cases": {"lexical": 2, "paraphrase": 2, "quiet": 1}, "first_long": 2, "distinct": 3, "max_use": 2,
    "unused_long": 1, "mixed_memories": 2, "mixed_queries": 1,
}


def pad(text, length):
    """`text` followed by neutral filler up to exactly `length` characters."""
    filler = " Nothing else happened that day."
    out = text
    while len(out) < length:
        out += filler
    return out[:length]


def tiny_world():
    memories = {
        "m001": "The old ferry crosses the river at dawn every single day.",
        "m002": "Marta keeps a green notebook for recipes and small repairs.",
        "m003": "Dmitri planted tomatoes behind the garage last spring.",
        "m004": "Her sister Olga teaches chemistry at the local college.",
        "m005": "The bakery on Elm Street closes early on Sundays.",
        "m006": pad("Hamid takes the ferry over the river each dawn.", 65),
        "m007": pad("Beatrix grows pumpkins near the orchard wall.", 75),
        "m008": pad("Quentin repairs violins in a cellar workshop downtown.", 95),
    }
    return {
        "world": "tiny", "language": "en", "persona": "A retired ferry captain who bakes.",
        "memories": {mid: {"text": text, "date": "2026-03-%02d" % index}
                     for index, (mid, text) in enumerate(memories.items(), 1)},
        "cases": [
            case("q01", "lexical", "Which river does the ferry cross?", [("m006", "takes the ferry over the river")]),
            case("q02", "lexical", "Who owns the green notebook?", [("m002", "green notebook for recipes")]),
            case("q03", "paraphrase", "What vegetables does she cultivate outdoors?",
                 [("m007", "grows pumpkins near the orchard wall")]),
            case("q04", "paraphrase", "Which relative works in education?", [("m004", "teaches chemistry at the local college")]),
            {"id": "q05", "type": "quiet", "query": "Is it going to rain tomorrow?", "evidence": [], "also_ok": [], "why": ""},
        ],
    }


def case(cid, kind, query, evidence, also_ok=(), why="because"):
    return {"id": cid, "type": kind, "query": query, "evidence": [{"id": i, "quote": q} for i, q in evidence],
            "also_ok": list(also_ok), "why": why}


def problems(world, name="tiny.json", sizes=None):
    return validate.world_problems(world, name, sizes or TINY)


def only(lines, word):
    return [line for line in lines if word in line]


class ConstantsTest(unittest.TestCase):
    def test_the_real_sizes(self):
        self.assertEqual(validate.LANGUAGES, ("en", "zh", "mixed"))
        self.assertEqual(validate.MEMORIES, 60)
        self.assertEqual(validate.SHORT, (12, 200))
        self.assertEqual(validate.LONG_LENGTH, (500, 3800))
        self.assertEqual(validate.LONG, (18, 22))
        self.assertEqual(validate.CASES, {"lexical": 10, "paraphrase": 14, "quiet": 6})
        self.assertEqual(validate.SIZES["big"], (1500, 5))
        self.assertEqual(validate.SIZES["huge"], (3000, 2))
        self.assertEqual(validate.SIZES["first_long"], 12)
        self.assertEqual(validate.SIZES["distinct"], 16)
        self.assertEqual(validate.SIZES["max_use"], 2)
        self.assertEqual(validate.SIZES["unused_long"], 8)
        self.assertEqual(validate.SIZES["mixed_memories"], 15)
        self.assertEqual(validate.SIZES["mixed_queries"], 8)
        self.assertGreaterEqual(len(validate.STOPWORDS), 120)
        for word in ("that", "this", "with", "have", "from", "your", "about", "what", "when", "where", "which"):
            self.assertIn(word, validate.STOPWORDS)

    def test_allowed_pairs_are_the_chat_validators(self):
        chat = _load_chat_validate()
        self.assertEqual(validate.ALLOWED_PAIRS, chat.ALLOWED_PAIRS)


def _load_chat_validate():
    return sys.modules["bench_chat_validate"]


class ContentTermsTest(unittest.TestCase):
    def test_latin_words(self):
        self.assertEqual(validate.content_terms("What does the Ferry cross, and when?"), {"ferry", "cross"})
        self.assertEqual(validate.content_terms("it is a big cat"), set())  # under four letters or stopwords
        self.assertEqual(validate.content_terms("TOMATOES tomatoes"), {"tomatoes"})

    def test_han_pairs(self):
        self.assertEqual(validate.content_terms("喜欢吃苹果"), {"喜欢", "欢吃", "吃苹", "苹果"})
        self.assertEqual(validate.content_terms("一个什么"), {"个什"})  # 一个 and 什么 are allowed, 个什 is not
        self.assertEqual(validate.content_terms("猫 dog 狗"), set())  # not adjacent, dog too short

    def test_mixed(self):
        self.assertEqual(validate.content_terms("我的 Kubernetes 集群"), {"我的", "集群", "kubernetes"})


class ValidWorldTest(unittest.TestCase):
    def test_valid_world_passes(self):
        self.assertEqual(problems(tiny_world()), [])

    def test_lines_name_the_file_and_the_item(self):
        world = tiny_world()
        world["memories"]["m002"]["date"] = "2026-13-01"
        world["cases"][0]["query"] = "x"
        lines = problems(world, "dev-en-01.json")
        self.assertTrue(all(line.startswith("dev-en-01.json: ") for line in lines))
        self.assertTrue(only(lines, "memory m002"))
        self.assertTrue(only(lines, "case q01"))


class MemoryRulesTest(unittest.TestCase):
    def test_wrong_count(self):
        world = tiny_world()
        del world["memories"]["m005"]
        self.assertTrue(only(problems(world), "7 memories"))

    def test_ids(self):
        world = tiny_world()
        world["memories"]["m010"] = world["memories"].pop("m005")
        self.assertTrue(only(problems(world), "ids must be"))

    def test_length_class(self):
        world = tiny_world()
        world["memories"]["m003"]["text"] = "Too short"  # 9
        world["memories"]["m004"]["text"] = "x" * 20 + " and then " + "y" * 31  # 61: between the classes
        lines = problems(world)
        self.assertTrue(only(lines, "memory m003"))
        self.assertTrue(only(lines, "memory m004"))
        self.assertFalse(only(lines, "memory m005"))

    def test_long_count(self):
        world = tiny_world()
        world["memories"]["m008"]["text"] = "Quentin repairs violins in a cellar workshop downtown."
        self.assertTrue(only(problems(world), "2 long memories"))

    def test_big_and_huge(self):
        world = tiny_world()
        world["memories"]["m008"]["text"] = pad("Quentin repairs violins in a cellar workshop downtown.", 65)
        lines = problems(world)
        self.assertTrue(only(lines, "over 90 characters"))  # huge: one of 90+ needed
        self.assertTrue(only(lines, "over 70 characters") == [])  # m007 has 75

    def test_duplicate_text(self):
        world = tiny_world()
        world["memories"]["m002"]["text"] = world["memories"]["m001"]["text"]
        self.assertTrue(only(problems(world), "repeats the text of m001"))

    def test_date(self):
        world = tiny_world()
        world["memories"]["m001"]["date"] = "2026-02-30"
        world["memories"]["m002"]["date"] = "26-02-03"
        lines = problems(world)
        self.assertTrue(only(lines, "memory m001"))
        self.assertTrue(only(lines, "memory m002"))

    def test_text_may_contain_line_breaks(self):
        world = tiny_world()
        world["memories"]["m001"]["text"] = "The old ferry crosses\nthe river at dawn every single day."
        self.assertEqual(problems(world), [])

    def test_missing_keys(self):
        world = tiny_world()
        del world["persona"]
        self.assertTrue(only(problems(world), "missing 'persona'"))
        world = tiny_world()
        world["language"] = "fr"
        self.assertTrue(only(problems(world), "language"))
        self.assertTrue(only(problems(tiny_world(), "other.json"), "file name"))


class LanguageRulesTest(unittest.TestCase):
    def test_en_rejects_han_in_a_memory_and_in_a_query(self):
        world = tiny_world()
        world["memories"]["m001"]["text"] += " 渡口"
        world["cases"][0]["query"] = "Which 河 does the ferry cross?"
        lines = problems(world)
        self.assertTrue(only(lines, "memory m001"))
        self.assertTrue(only(lines, "case q01"))

    def test_zh_needs_half_han_everywhere(self):
        world = tiny_world()
        world["language"] = "zh"
        lines = problems(world)
        self.assertTrue(only(lines, "memory m001"))
        self.assertTrue(only(lines, "case q05"))

    def test_zh_valid(self):
        world = zh_world()
        self.assertEqual(problems(world), [])

    def test_mixed_needs_mixed_memories_and_both_query_languages(self):
        world = zh_world()
        world["language"] = "mixed"
        lines = problems(world)
        self.assertTrue(only(lines, "mixed"))  # no memory holds both scripts, no English query
        world = mixed_world()
        self.assertEqual(problems(world), [])
        world["cases"][2]["query"] = "她在户外培育什么蔬菜"  # now no English query
        self.assertTrue(only(problems(world), "English"))


def zpad(text, length):
    out = text
    while len(out) < length:
        out += "那天没有别的事情发生。"
    return out[:length]


def zh_world():
    memories = {
        "m001": "渡轮每天清晨都会从老码头出发，穿过整条江。",
        "m002": "玛塔有一本绿色的笔记本，专门记菜谱和小修小补。",
        "m003": "德米特里去年春天在车库后面种了西红柿。",
        "m004": "她的姐姐奥尔加在本地的学院里教化学课程。",
        "m005": "榆树街上的面包店周日会提前关门休息。",
        "m006": zpad("哈米德每天清晨坐渡轮过江去上班。", 65),
        "m007": zpad("贝亚特丽克丝在果园的围墙旁边种南瓜。", 75),
        "m008": zpad("昆廷在市中心的地下室里修理小提琴。", 95),
    }
    cases = [
        case("q01", "lexical", "渡轮穿过哪一条江", [("m006", "坐渡轮过江去上班")]),
        case("q02", "lexical", "谁有绿色笔记本", [("m002", "绿色的笔记本，专门记菜谱")]),
        case("q03", "paraphrase", "她在户外培育什么蔬菜", [("m007", "在果园的围墙旁边种南瓜")]),
        case("q04", "paraphrase", "哪位亲戚从事教育", [("m004", "在本地的学院里教化学课程")]),
        {"id": "q05", "type": "quiet", "query": "明天会不会下雨呢", "evidence": [], "also_ok": [], "why": ""},
    ]
    return {"world": "tiny", "language": "zh", "persona": "一位退休的渡轮船长。",
            "memories": {mid: {"text": t, "date": "2026-03-%02d" % i} for i, (mid, t) in enumerate(memories.items(), 1)},
            "cases": cases}


def mixed_world():
    world = zh_world()
    world["language"] = "mixed"
    world["memories"]["m001"]["text"] += " (ferry, twice daily)"
    world["memories"]["m002"]["text"] += " (notebook, daily use)"
    world["cases"][2]["query"] = "What vegetables does she cultivate outdoors?"
    return world


class CaseRulesTest(unittest.TestCase):
    def test_type_counts_and_ids(self):
        world = tiny_world()
        world["cases"][1]["type"] = "paraphrase"
        self.assertTrue(only(problems(world), "lexical"))
        world = tiny_world()
        world["cases"][1]["id"] = "q01"
        self.assertTrue(only(problems(world), "q01"))
        world = tiny_world()
        world["cases"][1]["type"] = "weird"
        self.assertTrue(only(problems(world), "case q02"))

    def test_query_length_and_why(self):
        world = tiny_world()
        world["cases"][0]["query"] = "ab"
        world["cases"][1]["query"] = "q " * 101
        world["cases"][2]["why"] = ""
        lines = problems(world)
        self.assertTrue(only(lines, "case q01"))
        self.assertTrue(only(lines, "case q02"))
        self.assertTrue(only(lines, "case q03"))

    def test_quiet_has_no_evidence(self):
        world = tiny_world()
        world["cases"][4]["evidence"] = [{"id": "m001", "quote": "The old ferry crosses"}]
        self.assertTrue(only(problems(world), "case q05"))

    def test_evidence_shape(self):
        world = tiny_world()
        world["cases"][1]["evidence"] = []
        self.assertTrue(only(problems(world), "case q02"))
        world = tiny_world()
        world["cases"][1]["evidence"] = [{"id": "m002", "quote": "green notebook for recipes"}] * 3
        self.assertTrue(only(problems(world), "case q02"))

    def test_quote_must_be_exact_and_sized(self):
        world = tiny_world()
        world["cases"][1]["evidence"][0]["quote"] = "green Notebook for recipes"
        self.assertTrue(only(problems(world), "case q02"))
        world = tiny_world()
        world["cases"][1]["evidence"][0]["quote"] = "green"
        self.assertTrue(only(problems(world), "case q02"))
        world = tiny_world()
        world["cases"][1]["evidence"][0]["id"] = "m099"
        self.assertTrue(only(problems(world), "case q02"))

    def test_also_ok(self):
        world = tiny_world()
        world["cases"][1]["also_ok"] = ["m099"]
        world["cases"][0]["also_ok"] = ["m006"]
        lines = problems(world)
        self.assertTrue(only(lines, "case q02"))
        self.assertTrue(only(lines, "case q01"))


class SpreadRulesTest(unittest.TestCase):
    def test_first_evidence_in_long_memories(self):
        world = tiny_world()
        world["cases"][0]["evidence"] = [{"id": "m001", "quote": "The old ferry crosses the river"}]
        self.assertTrue(only(problems(world), "first evidence"))

    def test_distinct_memories(self):
        world = tiny_world()
        world["cases"][3]["evidence"] = [{"id": "m007", "quote": "grows pumpkins near the orchard wall"}]
        world["cases"][3]["query"] = "Which relative works in education?"
        world["cases"][1]["evidence"] = [{"id": "m006", "quote": "takes the ferry over the river"}]
        world["cases"][1]["query"] = "Who owns the green notebook?"
        lines = problems(world)
        self.assertTrue(only(lines, "different memories"))

    def test_one_memory_in_at_most_two_cases(self):
        world = tiny_world()
        world["cases"][0]["type"] = "lexical"
        world["cases"][3] = case("q04", "paraphrase", "Which relative works in education?",
                                 [("m006", "takes the ferry over the river")])
        world["cases"][1] = case("q02", "lexical", "Who is taking the ferry today?", [("m006", "takes the ferry over the river")])
        self.assertTrue(only(problems(world), "memory m006 is evidence in 3 cases"))

    def test_long_memories_left_alone(self):
        world = tiny_world()
        world["cases"][1] = case("q02", "lexical", "Who is violin repairing?", [("m008", "repairs violins in a cellar")])
        self.assertTrue(only(problems(world), "long memories are evidence for no case"))


class TermRulesTest(unittest.TestCase):
    def test_lexical_needs_a_shared_term_with_the_first_quote(self):
        world = tiny_world()
        world["cases"][0]["query"] = "Where did the boat sail?"
        self.assertTrue(only(problems(world), "case q01"))

    def test_lexical_uses_the_first_quote_only(self):
        world = tiny_world()
        world["cases"][1] = case("q02", "lexical", "Who owns the green notebook?",
                                 [("m003", "planted tomatoes behind the garage"), ("m002", "green notebook for recipes")])
        self.assertTrue(only(problems(world), "case q02"))

    def test_paraphrase_may_share_nothing_with_any_quote(self):
        world = tiny_world()
        world["cases"][2]["query"] = "Who grows pumpkins outdoors?"
        self.assertTrue(only(problems(world), "case q03"))
        world = tiny_world()
        world["cases"][2]["evidence"].append({"id": "m001", "quote": "ferry crosses the river"})
        world["cases"][2]["query"] = "What vegetables does she cultivate over the river?"
        self.assertTrue(only(problems(world), "case q03"))

    def test_stopwords_do_not_count(self):
        world = tiny_world()
        world["cases"][2]["query"] = "What would they have about this one?"
        self.assertEqual(only(problems(world), "case q03"), [])


class FileTest(unittest.TestCase):
    def test_problems_of_reads_a_file_and_main_exit_code(self):
        with tempfile.TemporaryDirectory() as folder:
            good = os.path.join(folder, "tiny.json")
            write(good, tiny_world())
            with mock.patch.dict(validate.SIZES, TINY):
                self.assertEqual(validate.problems_of(good), [])
                out = io.BytesIO()
                with mock.patch.object(sys, "stdout", io.TextIOWrapper(out, encoding="utf-8")):
                    self.assertEqual(validate.main([folder]), 0)
                broken = tiny_world()
                broken["memories"]["m001"]["date"] = "nope"
                write(good, broken)
                out = io.BytesIO()
                stream = io.TextIOWrapper(out, encoding="utf-8")
                with mock.patch.object(sys, "stdout", stream):
                    self.assertEqual(validate.main([good]), 1)
                stream.flush()
                self.assertIn("tiny.json: memory m001", out.getvalue().decode("utf-8"))

    def test_unreadable_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "bad.json")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("{not json")
            self.assertTrue(validate.problems_of(path)[0].startswith("bad.json: cannot read"))


def write(path, world):
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(world, ensure_ascii=False, indent=1) + "\n")


# ------------------------------------------------------------------ the tool

def run_tool(*argv):
    buffer = io.BytesIO()
    stream = io.TextIOWrapper(buffer, encoding="utf-8")
    with mock.patch.object(sys, "stdout", stream):
        code = tool.main(list(argv))
    stream.flush()
    return code, buffer.getvalue().decode("utf-8")


class ToolTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = os.path.join(self.folder.name, "w.json")
        patcher = mock.patch.dict(validate.SIZES, TINY)
        patcher.start()
        self.addCleanup(patcher.stop)

    def world(self):
        with open(self.path, encoding="utf-8") as handle:
            return json.load(handle)

    def raw(self):
        with open(self.path, "rb") as handle:
            return handle.read()

    def part(self, entries, name="part.json"):
        path = os.path.join(self.folder.name, name)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(entries, handle, ensure_ascii=False)
        return path

    def init(self):
        return run_tool("init", self.path, "--world", "w", "--language", "en", "--persona", "A baker.")

    def test_init_creates_an_empty_world(self):
        code, _ = self.init()
        self.assertEqual(code, 0)
        self.assertEqual(self.world(), {"world": "w", "language": "en", "persona": "A baker.", "memories": {}, "cases": []})
        self.assertEqual(self.init()[0], 0)  # an empty file may be overwritten

    def test_init_refuses_to_overwrite_memories(self):
        self.init()
        run_tool("add-memories", self.path, self.part([{"text": "The bakery opens at six.", "date": "2026-01-02"}]))
        before = self.raw()
        code, out = self.init()
        self.assertEqual(code, 1)
        self.assertEqual(self.raw(), before)
        self.assertIn("refus", out)

    def test_add_memories_gives_ids_and_counts(self):
        self.init()
        code, out = run_tool("add-memories", self.path, self.part([
            {"text": "The bakery opens at six.", "date": "2026-01-02"},
            {"text": pad("A long note about the oven.", 70), "date": "2026-01-03"}]))
        self.assertEqual(code, 0)
        self.assertIn("m001", out)
        self.assertIn("m002", out)
        self.assertIn("short 1", out)
        self.assertIn("long 1", out)
        code, out = run_tool("add-memories", self.path, self.part(
            [{"text": "Rye bread sells out first.", "date": "2026-01-04"}], "p2.json"))
        self.assertIn("m003", out)
        self.assertEqual(list(self.world()["memories"]), ["m001", "m002", "m003"])

    def test_add_memories_refuses_a_text_that_is_neither_short_nor_long(self):
        self.init()
        before = self.raw()
        code, out = run_tool("add-memories", self.path, self.part(
            [{"text": "Fine short one here.", "date": "2026-01-02"}, {"text": "x" * 300, "date": "2026-01-03"}]))
        self.assertEqual(code, 1)
        self.assertEqual(self.raw(), before)  # nothing of the part was added
        self.assertIn("300", out)

    def test_add_memories_real_sizes_refuse_300_characters(self):
        real = {"memories": 60, "short": (12, 200), "long_len": (500, 3800)}
        with mock.patch.dict(validate.SIZES, real):
            self.init()
            code, out = run_tool("add-memories", self.path, self.part([{"text": "y" * 300, "date": "2026-01-03"}]))
            self.assertEqual(code, 1)
            self.assertEqual(self.world()["memories"], {})

    def test_add_memories_refuses_duplicates_bad_dates_and_overflow(self):
        self.init()
        entry = {"text": "The bakery opens at six.", "date": "2026-01-02"}
        run_tool("add-memories", self.path, self.part([entry]))
        self.assertEqual(run_tool("add-memories", self.path, self.part([entry], "d.json"))[0], 1)
        self.assertEqual(run_tool("add-memories", self.path, self.part(
            [{"text": "Another fine sentence.", "date": "2026-02-30"}], "e.json"))[0], 1)
        self.assertEqual(run_tool("add-memories", self.path, self.part(
            [{"text": "Same twice in one part.", "date": "2026-01-02"}] * 2, "f.json"))[0], 1)
        many = [{"text": "Memory number %02d is here." % i, "date": "2026-01-02"} for i in range(8)]
        code, out = run_tool("add-memories", self.path, self.part(many, "g.json"))  # 1 + 8 > 8
        self.assertEqual(code, 1)
        self.assertEqual(len(self.world()["memories"]), 1)

    def full_world(self):
        write(self.path, tiny_world())

    def test_drop_memories_leaves_gaps_and_protects_used_ones(self):
        self.full_world()
        code, out = run_tool("drop-memories", self.path, "m001")
        self.assertEqual(code, 0)
        self.assertEqual(list(self.world()["memories"])[:2], ["m002", "m003"])
        code, out = run_tool("drop-memories", self.path, "m002", "m003")  # m002 is evidence of q02
        self.assertEqual(code, 1)
        self.assertIn("m002", out)
        self.assertIn("q02", out)
        self.assertIn("m003", self.world()["memories"])  # nothing dropped by the refused call
        code, out = run_tool("drop-memories", self.path, "m099")
        self.assertEqual(code, 1)

    def test_drop_refuses_also_ok_use(self):
        world = tiny_world()
        world["cases"][1]["also_ok"] = ["m005"]
        write(self.path, world)
        self.assertEqual(run_tool("drop-memories", self.path, "m005")[0], 1)

    def test_add_after_drop_takes_the_free_id(self):
        self.full_world()
        run_tool("drop-memories", self.path, "m001")
        code, out = run_tool("add-memories", self.path, self.part([{"text": "A brand new sentence.", "date": "2026-04-01"}]))
        self.assertIn("m001", out)

    def test_renumber_closes_gaps_and_follows_cases(self):
        self.full_world()
        run_tool("drop-memories", self.path, "m001", "m003")
        code, _ = run_tool("renumber", self.path)
        self.assertEqual(code, 0)
        world = self.world()
        self.assertEqual(list(world["memories"]), ["m%03d" % i for i in range(1, 7)])
        self.assertEqual(world["memories"]["m001"]["text"], tiny_world()["memories"]["m002"]["text"])
        self.assertEqual(world["memories"]["m005"]["text"], tiny_world()["memories"]["m007"]["text"])
        evidence = {c["id"]: [e["id"] for e in c["evidence"]] for c in world["cases"]}
        self.assertEqual(evidence["q02"], ["m001"])  # was m002
        self.assertEqual(evidence["q01"], ["m004"])  # was m006
        self.assertEqual(evidence["q03"], ["m005"])  # was m007
        self.assertEqual(evidence["q04"], ["m002"])  # was m004
        self.assertEqual(run_tool("check", self.path)[0] in (0, 1), True)
        # quotes still sit in the memory they point at
        for item in world["cases"]:
            for entry in item["evidence"]:
                self.assertIn(entry["quote"], world["memories"][entry["id"]]["text"])

    def test_renumber_follows_also_ok(self):
        world = tiny_world()
        world["cases"][1]["also_ok"] = ["m005"]
        write(self.path, world)
        run_tool("drop-memories", self.path, "m001")
        run_tool("renumber", self.path)
        self.assertEqual(self.world()["cases"][1]["also_ok"], ["m004"])

    def test_set_cases_replaces(self):
        self.full_world()
        cases = tiny_world()["cases"][:2]
        path = os.path.join(self.folder.name, "cases.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(cases, handle)
        code, out = run_tool("set-cases", self.path, path)
        self.assertEqual(code, 0)
        self.assertEqual(self.world()["cases"], cases)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write('{"not": "a list"}')
        self.assertEqual(run_tool("set-cases", self.path, path)[0], 2)

    def test_show_cuts_texts_and_hides_cases(self):
        world = tiny_world()
        world["memories"]["m007"]["text"] = "L" * 400
        write(self.path, world)
        code, out = run_tool("show", self.path)
        self.assertEqual(code, 0)
        self.assertIn("A retired ferry captain who bakes.", out)
        self.assertIn("m007  400  2026-03-07  " + "L" * 160 + "…[+240]", out)
        self.assertNotIn("L" * 161, out)
        self.assertIn("m001  ", out)
        self.assertNotIn("Which river does the ferry cross?", out)
        self.assertNotIn("takes the ferry over the river", out.split("m006")[0])
        self.assertNotIn("green notebook for recipes   ", out)
        code, out = run_tool("show", self.path, "--cases")
        self.assertIn("Which river does the ferry cross?", out)
        self.assertIn("takes the ferry over the river", out)
        self.assertIn("q05", out)

    def test_show_full_one_memory(self):
        world = tiny_world()
        world["memories"]["m007"]["text"] = "L" * 400
        write(self.path, world)
        code, out = run_tool("show", self.path, "--full", "m007")
        self.assertEqual(code, 0)
        self.assertIn("L" * 400, out)
        self.assertEqual(run_tool("show", self.path, "--full", "m999")[0], 1)

    def test_show_prints_chinese_as_utf8(self):
        write(self.path, zh_world())
        code, out = run_tool("show", self.path)
        self.assertIn("渡轮每天清晨", out)

    def test_check_runs_the_validator(self):
        self.full_world()
        code, out = run_tool("check", self.path)
        self.assertEqual((code, out.strip()), (1, out.strip()))  # file is named w.json, the world "tiny"
        world = tiny_world()
        world["world"] = "w"
        write(self.path, world)
        code, out = run_tool("check", self.path)
        self.assertEqual(code, 0)
        world["memories"]["m001"]["date"] = "bad"
        write(self.path, world)
        code, out = run_tool("check", self.path)
        self.assertEqual(code, 1)
        self.assertIn("w.json: memory m001", out)

    def test_unchanged_world_writes_the_same_bytes(self):
        world = tiny_world()
        world["world"] = "w"
        write(self.path, world)
        before = self.raw()
        tool.write_world(self.path, tool.load(self.path))
        self.assertEqual(self.raw(), before)
        run_tool("renumber", self.path)
        self.assertEqual(self.raw(), before)  # nothing to close
        run_tool("set-cases", self.path, self.cases_file(world["cases"]))
        self.assertEqual(self.raw(), before)

    def cases_file(self, cases):
        path = os.path.join(self.folder.name, "c.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(cases, handle, ensure_ascii=False)
        return path

    def test_file_style(self):
        self.init()
        raw = self.raw()
        self.assertTrue(raw.endswith(b"\n"))
        self.assertNotIn(b"\r", raw)
        self.assertTrue(raw.startswith(b'{\n "world"'))

    def test_build_a_world_from_nothing(self):
        self.assertEqual(self.init()[0], 0)
        memories = tiny_world()["memories"]
        entries = [{"text": m["text"], "date": m["date"]} for m in memories.values()]
        self.assertEqual(run_tool("add-memories", self.path, self.part(entries[:4], "a.json"))[0], 0)
        self.assertEqual(run_tool("add-memories", self.path, self.part(entries[4:], "b.json"))[0], 0)
        self.assertEqual(run_tool("set-cases", self.path, self.cases_file(tiny_world()["cases"]))[0], 0)
        self.assertEqual(run_tool("renumber", self.path)[0], 0)
        code, out = run_tool("check", self.path)
        self.assertEqual((code, out.strip()), (0, out.strip()), out)


# ------------------------------------------------------------------ the runner

def write_split(folder, worlds):
    for world in worlds:
        write(os.path.join(folder, world["world"] + ".json"), world)


class BatchTest(unittest.TestCase):
    def rows(self, lengths):
        return [("m%03d" % i, {"text": "a" * n, "date": "2026-01-01"}) for i, n in enumerate(lengths, 1)]

    def test_five_long_memories_need_two_calls(self):
        batches = run.batches(self.rows([3700] * 5))
        self.assertGreater(len(batches), 1)
        self.assertEqual([len(b) for b in batches], [4, 1])
        for batch in batches:
            self.assertLessEqual(sum(len(m["text"]) for _, m in batch), 16000)

    def test_at_most_twenty_messages(self):
        batches = run.batches(self.rows([20] * 45))
        self.assertEqual([len(b) for b in batches], [20, 20, 5])

    def test_order_is_kept(self):
        rows = self.rows([3000, 3000, 3000, 3000, 3000, 3000])
        flat = [mid for batch in run.batches(rows) for mid, _ in batch]
        self.assertEqual(flat, [mid for mid, _ in rows])

    def test_session_writes_them_through_the_gateway(self):
        memories = {"m%03d" % i: {"text": ("Memory %d " % i) + "w%d " % i * 1200, "date": "2026-01-0%d" % i}
                    for i in range(1, 6)}
        memories = {mid: dict(m, text=m["text"][:3700]) for mid, m in memories.items()}
        world = {"world": "big", "language": "en", "persona": "p", "memories": memories, "cases": []}
        calls = []
        with tempfile.TemporaryDirectory() as directory:
            session = run.WorldSession(world, "sqlite", "", "", directory)
            original = run.LocalClient.remember_messages

            def counting(client, messages, *a, **k):
                calls.append((len(messages), sum(len(m["content"]) for m in messages)))
                return original(client, messages, *a, **k)

            with mock.patch.object(run.LocalClient, "remember_messages", counting):
                session.client("broad", 8)
            self.assertEqual(len(session.refs), 5)
            session.close()
        self.assertGreater(len(calls), 1)
        for count, total in calls:
            self.assertLessEqual(count, 20)
            self.assertLessEqual(total, 16000)


def settings(**over):
    return dict({"profile": "broad", "limit": 8}, **over)


class RunnerTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        write_split(self.folder.name, [tiny_world()])

    def go(self, **over):
        return run.run_split(self.folder.name, "sqlite", "", "", settings(**over), sizes=TINY)

    def record(self, result, cid):
        return next(r for r in result["cases"] if r["id"] == cid)

    def test_a_hand_checked_case(self):
        result = self.go()
        rec = self.record(result, "q02")  # "Who owns the green notebook?" -> m002 "green notebook for recipes"
        self.assertEqual(rec["world"], "tiny")
        self.assertEqual(rec["type"], "lexical")
        ids = [item["id"] for item in rec["delivered"]]
        self.assertEqual(ids[0], "m002")
        self.assertTrue(rec["delivered_hit"])
        self.assertTrue(rec["quote_delivered"])
        self.assertEqual(rec["items"], len(ids))
        self.assertEqual(rec["characters"], sum(item["characters"] for item in rec["delivered"]))
        self.assertEqual(rec["delivered"][0]["characters"], len(tiny_world()["memories"]["m002"]["text"]))
        self.assertEqual(rec["noise"], len([i for i in ids if i != "m002"]))
        self.assertEqual(rec["ranks"]["m002"]["rank"], 1)
        self.assertEqual((rec["hit1"], rec["hit5"], rec["hit10"]), (True, True, True))
        self.assertIsNotNone(rec["ranks"]["m002"]["score"])

    def test_paraphrase_misses_are_counted_as_misses(self):
        rec = self.record(self.go(), "q03")  # nothing shared with the memory
        self.assertFalse(rec["delivered_hit"])
        self.assertFalse(rec["quote_delivered"])
        self.assertFalse(rec["hit1"])
        self.assertTrue(rec["ranks"]["m007"]["rank"] is None or rec["ranks"]["m007"]["rank"] > 1)

    def test_quiet_case(self):
        rec = self.record(self.go(), "q05")
        self.assertEqual(rec["type"], "quiet")
        self.assertIsNone(rec["delivered_hit"])
        self.assertEqual(rec["ranks"], {})
        self.assertEqual(rec["noise"], rec["items"])

    def test_noise_leaves_out_also_ok(self):
        world = tiny_world()
        world["cases"][1]["also_ok"] = ["m003"]
        write_split(self.folder.name, [world])
        rec = self.record(self.go(), "q02")
        ids = [item["id"] for item in rec["delivered"]]
        self.assertEqual(rec["noise"], len([i for i in ids if i not in ("m002", "m003")]))

    def test_summary_splits(self):
        summary = self.go()["summary"]
        overall = summary["overall"]["non_quiet"]
        self.assertEqual(overall["n"], 4)
        self.assertEqual(summary["overall"]["quiet"]["n"], 1)
        self.assertEqual(set(summary["by_type"]), {"lexical", "paraphrase", "quiet"})
        self.assertEqual(summary["by_type"]["lexical"]["non_quiet"]["n"], 2)
        self.assertEqual(set(summary["by_language"]), {"en"})
        self.assertEqual(set(summary["by_first_evidence"]), {"long", "short"})
        self.assertEqual(summary["by_first_evidence"]["long"]["non_quiet"]["n"], 2)
        self.assertEqual(summary["by_first_evidence"]["short"]["non_quiet"]["n"], 2)

    def test_summary_numbers_from_records(self):
        def rec(kind, language, long, hit1, hit5, hit10, delivered, quote, items, chars, noise, excerpts=0):
            return {"world": "w", "id": "q", "type": kind, "language": language, "first_long": long, "hit1": hit1,
                    "hit5": hit5, "hit10": hit10, "delivered_hit": delivered, "quote_delivered": quote,
                    "items": items, "characters": chars, "noise": noise, "excerpts": excerpts}
        records = [
            rec("lexical", "en", True, True, True, True, True, True, 2, 100, 1, 1),
            rec("lexical", "en", False, False, True, True, True, False, 4, 300, 3, 0),
            rec("paraphrase", "zh", True, False, False, False, False, False, 0, 0, 0, 0),
            rec("paraphrase", "zh", False, False, False, True, False, False, 1, 50, 1, 1),
            rec("quiet", "en", None, None, None, None, None, None, 0, 0, 0, 0),
            rec("quiet", "zh", None, None, None, None, None, None, 2, 40, 2, 0),
        ]
        summary = run.summarize(records)
        non = summary["overall"]["non_quiet"]
        self.assertEqual(non["n"], 4)
        self.assertEqual(non["hit1"], 25.0)
        self.assertEqual(non["hit5"], 50.0)
        self.assertEqual(non["hit10"], 75.0)
        self.assertEqual(non["delivered_hit"], 50.0)
        self.assertEqual(non["quote_delivered"], 25.0)
        self.assertEqual(non["items"], 1.75)
        self.assertEqual(non["characters"], 112.5)
        self.assertEqual(non["noise"], 1.25)
        self.assertEqual(non["excerpts"], 0.5)
        self.assertEqual(summary["by_language"]["zh"]["non_quiet"]["excerpts"], 0.5)
        self.assertEqual(summary["overall"]["quiet"], {"n": 2, "quiet_rate": 50.0})
        self.assertEqual(summary["by_language"]["en"]["non_quiet"]["hit1"], 50.0)
        self.assertEqual(summary["by_language"]["zh"]["non_quiet"]["hit10"], 50.0)
        self.assertEqual(summary["by_language"]["zh"]["quiet"]["quiet_rate"], 0.0)
        self.assertEqual(summary["by_type"]["paraphrase"]["non_quiet"]["n"], 2)
        self.assertEqual(summary["by_first_evidence"]["long"]["non_quiet"]["delivered_hit"], 50.0)
        self.assertEqual(summary["by_first_evidence"]["short"]["non_quiet"]["quote_delivered"], 0.0)

    def test_every_record_counts_its_excerpts(self):
        result = self.go()
        self.assertTrue(all(rec["excerpts"] == 0 for rec in result["cases"]))  # the tiny memories are all short
        self.assertEqual(result["summary"]["overall"]["non_quiet"]["excerpts"], 0.0)
        header = run.format_table(result["summary"]).splitlines()[0]
        self.assertIn(" excerpts ", header)

    def test_a_delivered_excerpt_is_counted_and_still_found_by_its_quote(self):
        original = run.deliver

        def with_an_excerpt(session, client, query, label):
            items = original(session, client, query, label)
            if "notebook" in query.lower():
                items[0]["excerpt"] = True
            return items

        with mock.patch.object(run, "deliver", with_an_excerpt):
            result = self.go()
        rec = self.record(result, "q02")
        self.assertEqual(rec["excerpts"], 1)
        self.assertTrue(rec["quote_delivered"])  # still judged on the delivered text
        self.assertEqual(rec["delivered"][0]["id"], "m002")
        self.assertNotIn("excerpt", rec["delivered"][0])  # the record keeps only id, score and characters
        self.assertEqual(self.record(result, "q05")["excerpts"], 0)

    def test_same_input_same_output(self):
        outputs = []
        with tempfile.TemporaryDirectory() as elsewhere:
            for _ in range(2):
                result = self.go()
                path = os.path.join(elsewhere, "out%d.json" % len(outputs))
                run.write_json(path, run.result_document(result, self.folder.name, "sqlite", "", ""))
                with open(path, "rb") as handle:
                    outputs.append(handle.read())
        self.assertEqual(outputs[0], outputs[1])

    def test_no_memory_or_query_text_in_the_output(self):
        result = self.go()
        document = json.dumps(run.result_document(result, self.folder.name, "sqlite", "", ""), ensure_ascii=False)
        world = tiny_world()
        for memory in world["memories"].values():
            self.assertNotIn(memory["text"][:30], document)
        for item in world["cases"]:
            self.assertNotIn(item["query"], document)
            for entry in item["evidence"]:
                self.assertNotIn(entry["quote"], document)
        table = run.format_table(result["summary"])
        for item in world["cases"]:
            self.assertNotIn(item["query"], table)
        self.assertIn("hit1", table)

    def test_invalid_world_stops_the_run(self):
        world = tiny_world()
        world["memories"]["m001"]["date"] = "nope"
        write_split(self.folder.name, [world])
        with self.assertRaises(run.RunError) as caught:
            self.go()
        self.assertIn("tiny.json: memory m001", str(caught.exception))

    def test_main_writes_out_and_prints_a_table(self):
        elsewhere = tempfile.TemporaryDirectory()
        self.addCleanup(elsewhere.cleanup)
        out_path = os.path.join(elsewhere.name, "result.json")
        buffer = io.BytesIO()
        stream = io.TextIOWrapper(buffer, encoding="utf-8")
        with mock.patch.dict(validate.SIZES, TINY), mock.patch.object(sys, "stdout", stream):
            code = run.main(["--split", self.folder.name, "--backend", "sqlite", "--out", out_path])
        stream.flush()
        self.assertEqual(code, 0)
        self.assertIn("hit1", buffer.getvalue().decode("utf-8"))
        with open(out_path, encoding="utf-8") as handle:
            document = json.load(handle)
        self.assertEqual(set(document), {"settings", "cases", "summary"})
        self.assertEqual(document["settings"]["limit"], 8)
        self.assertEqual(document["settings"]["profile"], "broad")
        self.assertEqual(document["settings"]["backend"], "sqlite")

    def test_main_stops_on_problems_with_exit_1(self):
        world = tiny_world()
        world["memories"]["m001"]["date"] = "nope"
        write_split(self.folder.name, [world])
        buffer = io.BytesIO()
        stream = io.TextIOWrapper(buffer, encoding="utf-8")
        with mock.patch.dict(validate.SIZES, TINY), mock.patch.object(sys, "stdout", stream):
            code = run.main(["--split", self.folder.name, "--backend", "sqlite"])
        stream.flush()
        self.assertEqual(code, 1)
        self.assertIn("tiny.json: memory m001", buffer.getvalue().decode("utf-8"))


class DeliveredMapTest(unittest.TestCase):
    def test_whole_text_substring_and_unknown(self):
        memories = {"m001": {"text": "alpha beta gamma delta"}, "m002": {"text": "epsilon zeta eta theta"},
                    "m003": {"text": "alpha beta again"}}
        by_text = {m["text"]: mid for mid, m in memories.items()}
        self.assertEqual(run.map_text("alpha beta gamma delta", by_text, memories), "m001")
        self.assertEqual(run.map_text("zeta eta", by_text, memories), "m002")
        self.assertEqual(run.map_text("alpha beta", by_text, memories), "unknown")  # in two memories
        self.assertEqual(run.map_text("nothing like it", by_text, memories), "unknown")

    def test_an_excerpt_goes_to_the_one_memory_that_contains_it(self):
        memories = {"m001": {"text": "alpha beta"}, "m002": {"text": "alpha beta gamma delta"},
                    "m003": {"text": "epsilon zeta eta theta"}}
        by_text = {m["text"]: mid for mid, m in memories.items()}
        self.assertEqual(run.map_text("alpha beta", by_text, memories), "m001")  # a whole text, as before
        self.assertEqual(run.map_text("alpha beta", by_text, memories, excerpt=True), "unknown")  # in two
        self.assertEqual(run.map_text("gamma delta", by_text, memories, excerpt=True), "m002")
        self.assertEqual(run.map_text("zeta eta", by_text, memories, excerpt=True), "m003")
        self.assertEqual(run.map_text("", by_text, memories, excerpt=True), "unknown")

    def test_deliver_maps_an_excerpt_without_a_known_ref_by_containment(self):
        memories = {"m001": {"text": "alpha beta gamma delta"}, "m002": {"text": "epsilon zeta eta theta"}}

        class Session:
            refs = {}
            by_text = {m["text"]: mid for mid, m in memories.items()}
            warnings = mock.Mock(lines=[])

        Session.memories = memories

        class Client:
            def recall_detail(self, query):
                return {"results": [{"id": "x", "score": 0.5, "text": "zeta eta", "excerpt": {"start": 8, "end": 16, "of": 22}},
                                    {"id": "y", "score": 0.4, "text": "alpha beta gamma delta"}]}

        out = run.deliver(Session, Client(), "q", "label")
        self.assertEqual([(i["id"], i["characters"], i.get("excerpt")) for i in out],
                         [("m002", 8, True), ("m001", 22, False)])


if __name__ == "__main__":
    unittest.main()
