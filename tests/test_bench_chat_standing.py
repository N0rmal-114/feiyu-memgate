"""bench/chat standing cases: the two optional memory keys and the `standing` list (validate.py), the authoring tool
(standing_tool.py) and the measuring script (standing.py).

Small hand-made worlds built on tests/fixtures/chat/fixture-world.json; the only test that reads the real dev files is
the one that runs the validator over bench/chat/dev.
"""
import contextlib
import copy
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
_CHAT = os.path.join(_ROOT, "bench", "chat")
FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "chat")


def _load(name):
    """A module of bench/chat under the name the other scripts give it, so all of them share one copy.
    (Not a plain `import run`: bench/external has a run.py too.)"""
    key = "bench_chat_" + name
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, os.path.join(_CHAT, name + ".py"))
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        spec.loader.exec_module(module)
    return sys.modules[key]


validate = _load("validate")

# the fake embedding model has no preset: the backend warns once, which the tests need not print
logging.getLogger("feiyu_memgate.backends.embedding").addHandler(logging.NullHandler())


def standing_case(cid, message, direct, also_ok=(), why="要照顾到这个长期的情况"):
    return {"id": cid, "message": message, "direct": list(direct), "also_ok": list(also_ok), "why": why}


# Six cases over the fixture world: facts m001 m003 m006 m008 and fillers m011 m012, none alike in wording.
STANDING = [
    standing_case("k01", "周末想请同事去吃个饭，帮我挑家店", ["m001"]),
    standing_case("k02", "这个月想买点补品寄回去", ["m003"]),
    standing_case("k03", "明早打算早点起来办事", ["m006"], ["m007"]),
    standing_case("k04", "今年年底想给自己放个长假", ["m011"]),
    standing_case("k05", "下周要去见一位老朋友", ["m012"]),
    standing_case("k06", "天黑以后想去外面透透气", ["m008", "m001"]),
]


def base_world():
    with open(os.path.join(FIXTURES, "fixture-world.json"), encoding="utf-8") as handle:
        return json.load(handle)


def standing_world():
    world = base_world()
    world["standing"] = copy.deepcopy(STANDING)
    return world


def problems_of_world(world):
    """The validator's problems for a world held in memory, without the counts that belong to a full world."""
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "w.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(world, handle, ensure_ascii=False)
        found = validate.problems_of(path)
    return [line for line in found if "expected" not in line]


class SharedRunsTest(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(validate.KINDS, ("identity", "preference", "event", "plan", "entity"))
        self.assertEqual(validate.STANDING, 6)
        self.assertEqual(validate.STANDING_MESSAGE, (4, 30))
        self.assertEqual(len(validate.ALLOWED_PAIRS), 20)
        self.assertEqual(validate.ALLOWED_PAIRS[:3], ("一个", "什么", "时候"))
        self.assertEqual(validate.ALLOWED_PAIRS[-1], "怎么")

    def test_shared_pairs_worked_out_by_hand(self):
        # 喜欢吃苹果: 喜欢 欢吃 吃苹 苹果   他喜欢吃梨: 他喜 喜欢 欢吃 吃梨
        self.assertEqual(validate.shared_runs("喜欢吃苹果", "他喜欢吃梨"), ["喜欢", "欢吃"])
        self.assertEqual(validate.shared_runs("明天想去海边", "晚上想去山里"), ["想去"])

    def test_the_allowed_pairs_do_not_count(self):
        self.assertEqual(validate.shared_runs("今天买一个苹果", "他有一个梨"), [])
        for pair in validate.ALLOWED_PAIRS:
            self.assertEqual(validate.shared_runs("猫" + pair + "鱼", "狗" + pair + "鸟"), [], pair)

    def test_a_pair_never_spans_a_punctuation_mark_or_a_space(self):
        self.assertEqual(validate.shared_runs("好，吃", "好吃"), [])
        self.assertEqual(validate.shared_runs("好 吃", "好吃"), [])
        self.assertEqual(validate.shared_runs("好a吃", "好吃"), [])

    def test_the_word_owner_is_taken_out_of_both_sides_first(self):
        self.assertEqual(validate.shared_runs("主人想吃点心", "主人喜欢吃冰淇淋"), [])
        self.assertEqual(validate.shared_runs("主人想吃点心", "他喜欢吃冰淇淋"), [])
        # taking the word out does not join what stood on its two sides into a new pair
        self.assertEqual(validate.shared_runs("给主人买", "给买"), [])

    def test_ascii_words_of_two_or_more_characters_ignoring_case(self):
        self.assertEqual(validate.shared_runs("Wifi 坏了 ok", "wifi和OK"), ["ok", "wifi"])
        self.assertEqual(validate.shared_runs("用 a 号", "有 a 个"), [])  # one letter is not a word
        self.assertEqual(validate.shared_runs("买了 iPhone15", "iphone15 好看"), ["iphone15"])

    def test_the_result_is_sorted_and_without_repeats(self):
        found = validate.shared_runs("红色蓝色红色 zz zz", "蓝色红色 zz")
        self.assertEqual(found, sorted(set(found)))
        self.assertEqual(found, sorted(["红色", "蓝色", "色红", "zz"]))


class LabelsValidatorTest(unittest.TestCase):
    """kind and event_date: optional, a wrong value is a problem, absence is fine."""

    def problems(self, **labels):
        world = base_world()
        world["memories"]["m001"].update(labels)
        return problems_of_world(world)

    def test_a_world_without_the_keys_gives_the_problems_it_gave_before(self):
        self.assertEqual(problems_of_world(base_world()), [])

    def test_valid_labels_pass(self):
        for kind in validate.KINDS:
            self.assertEqual(self.problems(kind=kind), [], kind)
        self.assertEqual(self.problems(event_date="2026-02-28"), [])
        self.assertEqual(self.problems(kind="event", event_date="2024-02-29"), [])

    def test_a_wrong_kind_is_a_problem(self):
        for value in ("fruit", "", "Event", None, 5, ["event"]):
            found = self.problems(kind=value)
            self.assertEqual(found, ["w.json: memory m001: kind must be one of %s" % ", ".join(validate.KINDS)], value)

    def test_a_wrong_event_date_is_a_problem(self):
        for value in ("2026-02-30", "2026-13-01", "2026/02/03", "20260203", "2026-2-3", "", None, 20260203, "2026-02-03T10:00"):
            found = self.problems(event_date=value)
            self.assertEqual(found, ["w.json: memory m001: event_date must be a real date, YYYY-MM-DD"], value)

    def test_both_wrong_give_two_problems_and_the_other_checks_still_run(self):
        world = base_world()
        world["memories"]["m010"].update(kind="x", event_date="y", text="短")
        found = problems_of_world(world)
        self.assertEqual(len(found), 3)
        self.assertTrue(any("m010: text must have" in line for line in found))


class StandingValidatorTest(unittest.TestCase):
    def test_a_valid_standing_list_passes(self):
        self.assertEqual(problems_of_world(standing_world()), [])

    def test_a_world_without_standing_still_passes(self):
        self.assertEqual(problems_of_world(base_world()), [])

    def test_a_problem_names_the_case(self):
        world = standing_world()
        world["standing"][1]["why"] = ""
        self.assertEqual(problems_of_world(world), ["w.json: standing k02: needs its reason in 'why'"])

    def test_shared_wording_is_named_in_the_problem(self):
        world = standing_world()
        world["standing"][0]["message"] = "今天想请同事吃点喜欢的"
        found = problems_of_world(world)
        self.assertEqual(found, ["w.json: standing k01: the message shares '喜欢' with direct memory m001"])

    def test_each_rule_rejects_what_it_is_for(self):
        def case(world, cid):
            return next(c for c in world["standing"] if c["id"] == cid)

        def not_a_list(w):
            w["standing"] = {"k01": "x"}

        def five_cases(w):
            del w["standing"][5]

        def seven_cases(w):
            w["standing"].append(standing_case("k07", "周末想去爬山看看", ["m008"]))

        def case_not_an_object(w):
            w["standing"][2] = "k03"

        def id_outside_the_range(w):
            case(w, "k06")["id"] = "k07"

        def id_used_twice(w):
            case(w, "k06")["id"] = "k05"

        def message_too_short(w):
            case(w, "k02")["message"] = "买点"

        def message_too_long(w):
            case(w, "k02")["message"] = "这个月想买点补品寄回去" + "好" * 20

        def message_not_a_string(w):
            case(w, "k02")["message"] = 12345

        def why_empty(w):
            case(w, "k02")["why"] = "  "

        def why_missing(w):
            del case(w, "k02")["why"]

        def direct_empty(w):
            case(w, "k02")["direct"] = []

        def direct_three(w):
            case(w, "k02")["direct"] = ["m003", "m006", "m011"]

        def direct_unknown(w):
            case(w, "k02")["direct"] = ["m999"]

        def direct_an_episode(w):
            case(w, "k02")["direct"] = ["m004"]

        def direct_listed_twice(w):
            case(w, "k02")["direct"] = ["m003", "m003"]

        def direct_not_a_list(w):
            case(w, "k02")["direct"] = "m003"

        def also_ok_unknown(w):
            case(w, "k03")["also_ok"] = ["m999"]

        def also_ok_in_direct(w):
            case(w, "k03")["also_ok"] = ["m006"]

        def also_ok_not_a_list(w):
            case(w, "k03")["also_ok"] = "m007"

        def message_names_the_cluster(w):
            case(w, "k03")["message"] = "明早想用咖啡机煮点什么"

        def message_names_an_alias(w):
            case(w, "k02")["message"] = "这个月想给橘猫买点补品"

        def message_shares_a_pair(w):
            case(w, "k05")["message"] = "下周想读一本新的书"

        def message_shares_an_ascii_word(w):
            w["memories"]["m012"]["text"] += " Kindle"
            case(w, "k05")["message"] = "下周要去见一位老朋友 kindle"

        def three_different_directs(w):
            for cid, mid, message in (("k01", "m001", None), ("k02", "m001", None), ("k03", "m003", "明早打算早点起来办事"),
                                      ("k04", "m003", None), ("k05", "m006", "下周要去见一位老朋友"),
                                      ("k06", "m006", None)):
                case(w, cid)["direct"] = [mid]
                if message:
                    case(w, cid)["message"] = message

        def one_memory_three_times(w):
            case(w, "k02")["direct"] = ["m001"]
            case(w, "k03")["direct"] = ["m001"]
            case(w, "k06")["direct"] = ["m008"]

        rules = [
            (not_a_list, "standing must be a list"), (five_cases, "exactly 6"), (seven_cases, "exactly 6"),
            (case_not_an_object, "standing #3: is not an object"),
            (id_outside_the_range, "standing k07: id is not one of k01 to k06"), (id_used_twice, "id is used twice"),
            (message_too_short, "message must have 4 to 30"), (message_too_long, "message must have 4 to 30"),
            (message_not_a_string, "message must have 4 to 30"), (why_empty, "needs its reason"),
            (why_missing, "needs its reason"), (direct_empty, "direct must be a list of 1 or 2"),
            (direct_three, "direct must be a list of 1 or 2"), (direct_unknown, "direct names an unknown memory"),
            (direct_an_episode, "direct memory m004 must be a fact or a filler"),
            (direct_listed_twice, "listed twice"), (direct_not_a_list, "direct must be a list of 1 or 2"),
            (also_ok_unknown, "also_ok names an unknown memory"), (also_ok_in_direct, "both direct and also_ok"),
            (also_ok_not_a_list, "also_ok must be a list"),
            (message_names_the_cluster, "the message names the cluster of m006"),
            (message_names_an_alias, "the message names the cluster of m003"),
            (message_shares_a_pair, "the message shares"), (message_shares_an_ascii_word, "'kindle'"),
            (three_different_directs, "only 3 different"), (one_memory_three_times, "m001 is direct in 3 cases"),
        ]
        for mutate, expected in rules:
            with self.subTest(rule=mutate.__name__):
                world = standing_world()
                mutate(world)
                found = problems_of_world(world)
                self.assertTrue(any(expected in line for line in found), (expected, found))

    def test_the_two_usage_rules_fire_alone(self):
        world = standing_world()
        for cid in ("k01", "k02", "k03", "k06"):
            next(c for c in world["standing"] if c["id"] == cid)["direct"] = ["m001"] if cid != "k06" else ["m008"]
        found = problems_of_world(world)
        self.assertEqual(found, ["w.json: standing: memory m001 is direct in 3 cases, at most 2"])

    def test_the_real_dev_files_have_no_problems(self):
        dev = os.path.join(_CHAT, "dev")
        files = list(validate.world_files([dev]))
        self.assertEqual(len(files), 12)
        self.assertEqual([line for path in files for line in validate.problems_of(path)], [])



def tool_world():
    """The fixture world with three valid sessions (sixteen memories, six clusters) and the standing cases."""
    from tests.test_bench_chat import sessions_world
    world = sessions_world(base_world())
    world["standing"] = copy.deepcopy(STANDING)
    return world


def full_labels(world, **given):
    """A labels object with every memory of the world in it: {} unless given (id=label dict)."""
    return {mid: given.get(mid, {}) for mid in world["memories"]}


class StandingToolTest(unittest.TestCase):
    """bench/chat/standing_tool.py: show hides what an author must not copy, the setters write and check."""

    @classmethod
    def setUpClass(cls):
        cls.tool = _load("standing_tool")
        cls.world = tool_world()
        n = len(cls.world["memories"])
        cls.counts = dict(MEMORIES=n, CLUSTERS=(6, 18),
                          CASES={"remark-assoc": 3, "remark-named": 2, "follow-up": 2, "quiet": 1})

    def run_tool(self, *arguments):
        """The tool's main with the validator's counts set to the small world's: (exit code, printed text)."""
        stream = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        with mock.patch.object(self.tool, "_validator", return_value=validate), \
                mock.patch.multiple(validate, **self.counts), contextlib.redirect_stdout(stream):
            code = self.tool.main(list(arguments))
        stream.flush()
        return code, stream.buffer.getvalue().decode("utf-8")

    def write(self, folder, name, document, **dump):
        path = os.path.join(folder, name)
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(document, ensure_ascii=False, **dump) + "\n")
        return path

    def raw(self, path):
        with open(path, "rb") as handle:
            return handle.read()

    def labelled_world(self):
        world = copy.deepcopy(self.world)
        world["memories"]["m001"].update(kind="preference", event_date="2026-09-04")
        world["memories"]["m002"].update(kind="event")
        return world

    # ---- show

    def test_show_prints_the_world_but_neither_cases_sessions_standing_nor_labels(self):
        world = self.labelled_world()
        with tempfile.TemporaryDirectory() as folder:
            path = self.write(folder, "w.json", world, indent=1)
            code, printed = self.run_tool("show", path)
            self.assertEqual(self.run_tool("show", path), (code, printed))  # the same twice
        self.assertEqual(code, 0)
        self.assertIn(world["persona"], printed)
        self.assertIn("c02  entity: 年糕  terms: 年糕, 橘猫", printed)
        self.assertIn("m003  fact", printed)
        self.assertIn("m002  episode 2026-08-15  " + world["memories"]["m002"]["text"], printed)
        self.assertIn("fillers", printed)
        self.assertIn(world["memories"]["m010"]["text"], printed)
        for case in world["cases"]:
            self.assertNotIn(case["message"], printed)
        for case in world["standing"]:
            self.assertNotIn(case["message"], printed)
            self.assertNotIn(case["why"], printed)
        for session in world["sessions"]:
            for entry in session["turns"]:
                self.assertNotIn(entry["user"], printed)
        for label in ("kind", "event_date", "preference", "2026-09-04"):
            self.assertNotIn(label, printed)

    # ---- set-cases

    def test_set_cases_puts_standing_last_in_the_files_own_style(self):
        old = {k: v for k, v in self.world.items() if k not in ("standing", "sessions")}
        old["standing"] = [{"id": "old"}]  # an old list sits before sessions: replaced, key ends up last
        old["sessions"] = copy.deepcopy(self.world["sessions"])
        with tempfile.TemporaryDirectory() as folder:
            path = self.write(folder, "w.json", old, indent=1)
            given = self.write(folder, "cases.json", STANDING)
            code, printed = self.run_tool("set-cases", path, given)
            raw = self.raw(path)
        self.assertEqual((code, printed), (0, "fixture-demo: 6 standing cases, 0 problem(s)\n"))
        self.assertNotIn(b"\r", raw)
        self.assertTrue(raw.endswith(b"}\n") and not raw.endswith(b"\n\n"))
        text = raw.decode("utf-8")
        self.assertIn("周末想请同事去吃个饭", text)  # characters as they are, not escaped
        self.assertNotIn("\\u", text)
        document = json.loads(text)
        self.assertEqual(list(document), ["world", "persona", "clusters", "memories", "cases", "sessions", "standing"])
        self.assertEqual(document["standing"], STANDING)
        self.assertEqual(text, json.dumps(document, ensure_ascii=False, indent=1) + "\n")

    def test_set_cases_on_a_world_without_sessions_adds_the_key_after_cases(self):
        world = {k: v for k, v in self.world.items() if k not in ("standing", "sessions")}
        with tempfile.TemporaryDirectory() as folder:
            path = self.write(folder, "w.json", world, indent=1)
            given = self.write(folder, "cases.json", STANDING)
            self.run_tool("set-cases", path, given)
            document = json.loads(self.raw(path).decode("utf-8"))
        self.assertEqual(list(document)[-2:], ["cases", "standing"])

    def test_a_file_written_again_with_unchanged_content_is_byte_identical(self):
        world = self.labelled_world()
        with tempfile.TemporaryDirectory() as folder:
            path = self.write(folder, "w.json", world, indent=1)
            before = self.raw(path)
            given = self.write(folder, "cases.json", world["standing"])
            self.assertEqual(self.run_tool("set-cases", path, given)[0], 0)
            self.assertEqual(self.raw(path), before)
            labels = self.write(folder, "labels.json", {
                mid: {key: m[key] for key in ("kind", "event_date") if key in m}
                for mid, m in world["memories"].items()})
            self.assertEqual(self.run_tool("set-labels", path, labels)[0], 0)
            self.assertEqual(self.raw(path), before)

    def test_set_cases_twice_gives_the_same_file_and_output(self):
        with tempfile.TemporaryDirectory() as folder:
            path = self.write(folder, "w.json", {k: v for k, v in self.world.items() if k != "standing"}, indent=1)
            given = self.write(folder, "cases.json", STANDING)
            first = self.run_tool("set-cases", path, given), self.raw(path)
            second = self.run_tool("set-cases", path, given), self.raw(path)
        self.assertEqual(first, second)

    def test_set_cases_prints_the_problems_exits_1_and_still_writes(self):
        cases = copy.deepcopy(STANDING)
        cases[1]["message"] = "买点"
        with tempfile.TemporaryDirectory() as folder:
            path = self.write(folder, "w.json", {k: v for k, v in self.world.items() if k != "standing"}, indent=1)
            given = self.write(folder, "cases.json", cases)
            code, printed = self.run_tool("set-cases", path, given)
            written = json.loads(self.raw(path).decode("utf-8"))
        self.assertEqual(code, 1)
        self.assertIn("w.json: standing k02: message must have 4 to 30 characters", printed)
        self.assertTrue(printed.strip().split("\n")[-1].endswith("1 problem(s)"))
        self.assertEqual(written["standing"], cases)

    def test_set_cases_refuses_a_file_that_is_not_a_list_and_leaves_the_world_alone(self):
        with tempfile.TemporaryDirectory() as folder:
            path = self.write(folder, "w.json", self.world, indent=1)
            before = self.raw(path)
            given = self.write(folder, "cases.json", {"id": "k01"})
            code, printed = self.run_tool("set-cases", path, given)
            self.assertEqual(code, 2)
            self.assertIn("JSON list", printed)
            self.assertEqual(self.raw(path), before)

    # ---- set-labels

    def test_set_labels_clears_the_old_labels_and_writes_the_new_ones_after_the_other_keys(self):
        world = self.labelled_world()
        labels = full_labels(world, m002={"event_date": "2026-08-15", "kind": "event"}, m003={"kind": "entity"},
                             m004={"kind": "plan", "event_date": "2026-12-01"})
        with tempfile.TemporaryDirectory() as folder:
            path = self.write(folder, "w.json", world, indent=1)
            given = self.write(folder, "labels.json", labels)
            code, printed = self.run_tool("set-labels", path, given)
            raw = self.raw(path)
        self.assertEqual((code, printed),
                         (0, "fixture-demo: 16 memories, 3 with kind, 2 with event_date, 0 problem(s)\n"))
        document = json.loads(raw.decode("utf-8"))
        memories = document["memories"]
        self.assertEqual(list(memories["m001"]), ["text", "date", "cluster", "role"])  # old labels gone
        self.assertEqual(list(memories["m002"]), ["text", "date", "cluster", "role", "kind", "event_date"])
        self.assertEqual(memories["m003"]["kind"], "entity")
        self.assertEqual(list(memories["m004"])[-2:], ["kind", "event_date"])
        self.assertEqual(memories["m004"]["event_date"], "2026-12-01")
        self.assertEqual(raw.decode("utf-8"), json.dumps(document, ensure_ascii=False, indent=1) + "\n")
        self.assertEqual(list(document)[-1], "standing")  # nothing else moved
        self.assertEqual(document["standing"], STANDING)

    def test_set_labels_wants_every_memory_and_nothing_else_and_changes_nothing_when_it_refuses(self):
        world = self.world
        short = full_labels(world)
        del short["m005"]
        extra = full_labels(world)
        extra["m999"] = {}
        for name, labels, expected in (("missing", short, "m005"), ("extra", extra, "m999"),
                                       ("not an object", [{"m001": {}}], "JSON object"),
                                       ("value not an object", dict(full_labels(world), m001="entity"), "m001"),
                                       ("unknown key in a value", dict(full_labels(world), m001={"type": "entity"}),
                                        "m001")):
            with self.subTest(name), tempfile.TemporaryDirectory() as folder:
                path = self.write(folder, "w.json", world, indent=1)
                before = self.raw(path)
                given = self.write(folder, "labels.json", labels)
                code, printed = self.run_tool("set-labels", path, given)
                self.assertEqual(code, 2)
                self.assertIn(expected, printed)
                self.assertEqual(self.raw(path), before)

    def test_set_labels_with_a_wrong_value_writes_it_and_reports_it(self):
        labels = full_labels(self.world, m001={"kind": "fruit"}, m002={"event_date": "2026-02-30"})
        with tempfile.TemporaryDirectory() as folder:
            path = self.write(folder, "w.json", self.world, indent=1)
            given = self.write(folder, "labels.json", labels)
            code, printed = self.run_tool("set-labels", path, given)
            written = json.loads(self.raw(path).decode("utf-8"))
        self.assertEqual(code, 1)
        self.assertIn("w.json: memory m001: kind must be one of", printed)
        self.assertIn("w.json: memory m002: event_date must be a real date", printed)
        self.assertEqual(written["memories"]["m001"]["kind"], "fruit")

    # ---- agree

    def test_agree_counts_worked_out_by_hand(self):
        world = copy.deepcopy(self.world)
        for mid, kind in (("m001", "preference"), ("m002", "event"), ("m003", "identity"), ("m004", "event")):
            world["memories"][mid]["kind"] = kind
        other = full_labels(world, m001={"kind": "preference"}, m002={"kind": "plan"}, m004={"kind": "event"},
                            m005={"kind": "identity"})
        with tempfile.TemporaryDirectory() as folder:
            path = self.write(folder, "w.json", world, indent=1)
            given = self.write(folder, "labels.json", other)
            before = self.raw(path)
            code, printed = self.run_tool("agree", path, given)
            self.assertEqual(self.raw(path), before)  # nothing is written
        # same kind: m001, m004 and the eleven memories (m006 to m016) that have none in both = 13; both have a
        # kind and it is the same: m001, m004 = 2; the file's own kinds: identity 1, preference 1, event 2, none 12
        self.assertEqual(code, 0)
        self.assertEqual(printed, "fixture-demo: 16 memories, same kind 13, both with kind and same 2, "
                                  "file kinds: identity 1, preference 1, event 2, plan 0, entity 0, none 12\n")
        for memory in world["memories"].values():
            self.assertNotIn(memory["text"], printed)

    def test_agree_wants_every_memory_too(self):
        extra = full_labels(self.world)
        extra["m999"] = {}
        with tempfile.TemporaryDirectory() as folder:
            path = self.write(folder, "w.json", self.world, indent=1)
            given = self.write(folder, "labels.json", extra)
            code, printed = self.run_tool("agree", path, given)
        self.assertEqual(code, 2)
        self.assertIn("m999", printed)

    def test_a_bad_command_line_prints_the_usage(self):
        for arguments in ((), ("show",), ("set-cases", "a"), ("set-labels", "a", "b", "c"), ("agree", "a"),
                          ("nope", "a")):
            code, printed = self.run_tool(*arguments)
            self.assertEqual(code, 2, arguments)
            self.assertIn("usage:", printed)



def result_record(world, case, direct_hit, items, noise):
    return {"world": world, "id": case, "direct_hit": direct_hit, "items": items, "noise": noise}


class StandingScoreTest(unittest.TestCase):
    """The numbers of standing.py worked out by hand."""

    @classmethod
    def setUpClass(cls):
        cls.standing = _load("standing")

    def test_the_cluster_of_a_direct_memory_is_related_a_filler_is_only_itself(self):
        memories = base_world()["memories"]
        self.assertEqual(self.standing.related_ids(memories, ["m001"]), {"m001", "m002"})
        self.assertEqual(self.standing.related_ids(memories, ["m010"]), {"m010"})
        self.assertEqual(self.standing.related_ids(memories, ["m010", "m003"]), {"m010", "m003", "m004", "m005"})

    def test_one_case(self):
        # delivered a, b, c: a is direct, b is also_ok, c is neither and not in the cluster {a, x}
        found = self.standing.score_case(["a", "b", "c"], ["a"], ["b"], {"a", "x"})
        self.assertEqual(found, {"in_front": ["a", "b", "c"], "direct_hit": 1, "items": 3, "noise": 1})
        # x is in the cluster of a direct memory: not noise
        self.assertEqual(self.standing.score_case(["x", "q"], ["a"], [], {"a", "x"}),
                         {"in_front": ["x", "q"], "direct_hit": 0, "items": 2, "noise": 1})
        self.assertEqual(self.standing.score_case([], ["a"], [], {"a"}),
                         {"in_front": [], "direct_hit": 0, "items": 0, "noise": 0})
        # one of two direct memories is enough; a memory delivered twice counts once
        self.assertEqual(self.standing.score_case(["d2", "d2", "z"], ["d1", "d2"], [], {"d1", "d2"}),
                         {"in_front": ["d2", "z"], "direct_hit": 1, "items": 2, "noise": 1})

    def test_summary_of_a_hand_made_result(self):
        records = [
            result_record("w1", "k01", 1, 3, 1),
            result_record("w1", "k02", 0, 0, 0),
            result_record("w2", "k01", 0, 2, 1),
            result_record("w2", "k02", 1, 3, 1),
        ]
        summary = self.standing.summarize(records)
        self.assertEqual(summary["all"], {"n": 4, "direct_hit": 0.5, "items": 2.0, "noise": 0.75})
        self.assertEqual(summary["worlds"]["w1"], {"n": 2, "direct_hit": 0.5, "items": 1.5, "noise": 0.5})
        self.assertEqual(summary["worlds"]["w2"], {"n": 2, "direct_hit": 0.5, "items": 2.5, "noise": 1.0})
        self.assertEqual(list(summary["worlds"]), ["w1", "w2"])
        self.assertEqual(self.standing.summarize([])["all"], {"n": 0, "direct_hit": None, "items": None, "noise": None})
        table = self.standing.format_table(summary)
        self.assertIn("| scope | n | direct_hit | items | noise |", table)
        self.assertIn("| all | 4 | 50.0 | 2.00 | 0.75 |", table)
        self.assertIn("| w1 | 2 | 50.0 | 1.50 | 0.50 |", table)


class StandingRunTest(unittest.TestCase):
    """standing.py end to end on a tiny world: the keyword store needs no embeddings server."""

    @classmethod
    def setUpClass(cls):
        cls.standing = _load("standing")

    def make_split(self, folder, standing=True):
        world = base_world()
        if standing:  # wording is shared on purpose: the keyword store can only find what it shares
            world["standing"] = [
                standing_case("k01", "最近想吃冰淇淋", ["m001"]),
                standing_case("k02", "哈哈股市今天大涨", ["m008"]),
            ]
        with open(os.path.join(folder, "fixture-world.json"), "w", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(world, ensure_ascii=False, indent=1) + "\n")
        return world

    def go(self, folder, backend="sqlite", url="http://unused", model="fake", **options):
        return self.standing.run_standing(folder, backend, url, model, **options)

    def test_a_case_is_looked_up_like_a_remark_and_scored(self):
        with tempfile.TemporaryDirectory() as folder:
            world = self.make_split(folder)
            result = self.go(folder)
        first, second = result["cases"]
        self.assertEqual((first["world"], first["id"], second["id"]), ("fixture-demo", "k01", "k02"))
        delivered = [d["id"] for d in first["delivered"]]
        self.assertIn("m001", delivered)
        self.assertEqual(first["in_front"], delivered)
        self.assertEqual(first["direct_hit"], 1)
        self.assertEqual(first["items"], len(delivered))
        self.assertEqual(first["noise"], len([m for m in delivered if m not in ("m001", "m002")]))
        self.assertEqual(first["labels"], {"direct": ["m001"], "also_ok": []})
        self.assertEqual(first["profile"], "broad")
        self.assertEqual(first["queries"], ["最近想吃冰淇淋"])
        self.assertEqual(first["ranks"]["m001"]["rank"], 1)
        self.assertGreater(first["ranks"]["m001"]["score"], 0)
        self.assertEqual(set(first["ranks"]), {"m001"})  # the direct memories only
        self.assertEqual((second["delivered"], second["in_front"], second["direct_hit"], second["items"], second["noise"]),
                         ([], [], 0, 0, 0))
        self.assertEqual(set(second["ranks"]), {"m008"})
        self.assertEqual(result["summary"]["all"]["n"], 2)
        self.assertEqual(result["summary"]["all"]["direct_hit"], 0.5)
        self.assertEqual(result["summary"]["all"]["items"], len(delivered) / 2)
        dumped = json.dumps(result, ensure_ascii=False)
        for memory in world["memories"].values():
            self.assertNotIn(memory["text"], dumped)

    def test_settings_default_to_broad_and_eight_and_reach_the_lookup(self):
        with tempfile.TemporaryDirectory() as folder:
            self.make_split(folder)
            settings = self.go(folder)["settings"]
            self.assertEqual((settings["profile"], settings["limit"], settings["query"], settings["linked"]),
                             ("broad", 8, "v0", "on"))
            self.assertEqual((settings["backend"], settings["split"]), ("sqlite", os.path.basename(folder)))
            narrow = self.go(folder, profile="precise", limit=1)
        self.assertEqual((narrow["settings"]["profile"], narrow["settings"]["limit"]), ("precise", 1))
        self.assertTrue(all(len(case["in_front"]) <= 1 and case["profile"] == "precise" for case in narrow["cases"]))

    def test_same_input_same_output(self):
        with tempfile.TemporaryDirectory() as folder:
            self.make_split(folder)
            first = json.dumps(self.go(folder))
            second = json.dumps(self.go(folder))
        self.assertEqual(first, second)

    def test_a_world_without_standing_is_an_error_that_names_the_file(self):
        with tempfile.TemporaryDirectory() as folder:
            self.make_split(folder, standing=False)
            with self.assertRaises(SystemExit) as caught:
                self.go(folder)
        self.assertIn("fixture-world.json", str(caught.exception))
        self.assertIn("standing", str(caught.exception))

    def test_bad_settings_stop_the_run(self):
        with tempfile.TemporaryDirectory() as folder:
            self.make_split(folder)
            for options in ({"limit": 0}, {"profile": "x"}):
                with self.assertRaises(SystemExit):
                    self.go(folder, **options)

    def test_command_line_writes_json_and_a_table(self):
        with tempfile.TemporaryDirectory() as folder:
            world = self.make_split(folder)
            out = os.path.join(folder, "out", "standing.json")
            stream = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
            with contextlib.redirect_stdout(stream):
                code = self.standing.main(["--split", folder, "--backend", "sqlite", "--out", out])
            stream.flush()
            printed = stream.buffer.getvalue().decode("utf-8")
            with open(out, "rb") as handle:
                raw = handle.read()
        self.assertEqual(code, 0)
        self.assertIn("| scope | n | direct_hit | items | noise |", printed)
        self.assertIn("| fixture-demo | 2 |", printed)
        for memory in world["memories"].values():
            self.assertNotIn(memory["text"], printed)
        document = json.loads(raw.decode("utf-8"))
        self.assertEqual(list(document), ["settings", "cases", "summary"])
        self.assertEqual((document["settings"]["profile"], document["settings"]["limit"]), ("broad", 8))
        self.assertEqual(len(document["cases"]), 2)
        self.assertNotIn(b"\r", raw)
        self.assertTrue(raw.endswith(b"}\n"))

    def test_the_command_line_takes_profile_and_limit(self):
        with tempfile.TemporaryDirectory() as folder:
            self.make_split(folder)
            out = os.path.join(folder, "o.json")
            with contextlib.redirect_stdout(io.StringIO()):
                code = self.standing.main(["--split", folder, "--backend", "sqlite", "--profile", "precise",
                                           "--limit", "2", "--out", out])
            with open(out, encoding="utf-8") as handle:
                settings = json.load(handle)["settings"]
        self.assertEqual(code, 0)
        self.assertEqual((settings["profile"], settings["limit"]), ("precise", 2))
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.standing.main(["--split", folder, "--backend", "sqlite", "--profile", "maybe"])

    def test_the_hybrid_backend_runs_through_the_fake_embeddings_server(self):
        from tests.test_backend_embedding import FakeEmbeddingServer
        server = FakeEmbeddingServer()
        self.addCleanup(server.stop)
        with tempfile.TemporaryDirectory() as folder:
            self.make_split(folder)
            result = self.go(folder, "hybrid", server.url, "fake-model")
        self.assertEqual([case["id"] for case in result["cases"]], ["k01", "k02"])
        self.assertEqual(result["settings"]["model"], "fake-model")
        for case in result["cases"]:
            self.assertEqual(case["in_front"], [d["id"] for d in case["delivered"]])
            self.assertTrue(set(case["ranks"]) == set(case["labels"]["direct"]))
        self.assertTrue(server.requests)


if __name__ == "__main__":
    unittest.main()
