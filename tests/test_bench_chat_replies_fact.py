"""bench/chat/replies, the second check (fact_plan, fact_prep, fact_merge, fact_score): what a writer sees for each
configuration, the opaque keys, the cutting of files, the merge's problem list and the score on hand-made verdicts.

Small hand-made world on tests/fixtures/chat/fixture-world.json. Nothing here needs the dev data, a vector cache or a
network. The test that checks the plugin's own wording is skipped when `node` is not on the path.
"""
import contextlib
import copy
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import unittest

from tests.test_bench_chat_standing import STANDING, base_world

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
_REPLIES = os.path.join(_ROOT, "bench", "chat", "replies")


def _load(name):
    key = "bench_chat_replies_" + name
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, os.path.join(_REPLIES, name + ".py"))
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        spec.loader.exec_module(module)
    return sys.modules[key]


shared = _load("shared")
fact_plan = _load("fact_plan")
fact_prep = _load("fact_prep")
fact_merge = _load("fact_merge")
fact_score = _load("fact_score")

class _Bytes:
    def __init__(self, out):
        self.out = out

    def write(self, data):
        self.out.write(data.decode("utf-8"))


class Out(io.StringIO):
    """A stand-in for stdout that takes the bytes the scripts write through sys.stdout.buffer (shared.emit)."""

    def __init__(self):
        super().__init__()
        self.buffer = _Bytes(self)


WORLD = "fixture-demo"
CONFIGS = ("base", "aa", "rule", "pinned")


def world_with_kinds():
    """The fixture world with two identity memories (m001, m011), six standing cases and a second quiet case."""
    world = base_world()
    world["memories"]["m001"]["kind"] = "identity"
    world["memories"]["m011"]["kind"] = "identity"
    world["memories"]["m003"]["kind"] = "entity"
    world["standing"] = copy.deepcopy(STANDING)
    world["cases"].append({"id": "q02", "type": "quiet", "history": [], "message": "今天的云真好看", "direct": [],
                           "chain": [], "also_ok": [], "why": "闲聊"})
    return world


# delivered ids per standing case (k01..k06) and per quiet case
DELIVERED = {"k01": ["m001", "m002"], "k02": [], "k03": ["m007", "m006"], "k04": ["m009"], "k05": ["m012", "m010"],
             "k06": ["m009", "m004"]}
QUIET_DELIVERED = {"q01": ["m009"], "q02": []}


def standing_result():
    return {"settings": {}, "summary": {}, "cases": [
        {"world": WORLD, "id": cid, "delivered": [{"id": mid, "score": 0.5} for mid in ids], "in_front": list(ids),
         "labels": {"direct": [], "also_ok": []}} for cid, ids in DELIVERED.items()]}


def quiet_result():
    records = [{"world": WORLD, "id": cid, "type": "quiet", "delivered": [{"id": mid, "score": 0.3} for mid in ids]}
               for cid, ids in QUIET_DELIVERED.items()]
    records.append({"world": WORLD, "id": "r01", "type": "remark-assoc", "delivered": [{"id": "m001", "score": 0.9}]})
    return {"settings": {}, "summary": {}, "cases": records}


def fake_blocks(requests, *_):
    """Stand-in for the node step: the texts joined, so a test can see what went where."""
    out = {}
    for request in requests:
        out[request["id"]] = {
            "core": "CORE:" + "|".join(m["text"] for m in request["core"]) if request["core"] else None,
            "main": "MEM:" + "|".join(m["text"] for m in request["main"]) if request["main"] else None}
    return out


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.split = os.path.join(self.tmp.name, "split")
        os.makedirs(self.split)
        self.world = world_with_kinds()
        shared.write_json(os.path.join(self.split, WORLD + ".json"), self.world)
        self.texts = {mid: m["text"] for mid, m in self.world["memories"].items()}

    def assemble(self, blocks=fake_blocks, today="2026-10-01"):
        return fact_plan.assemble(self.split, standing_result(), quiet_result(), today, blocks)

    def row(self, plan, case, config):
        rows = [r for r in plan["items"].values() if r["case"] == case and r["config"] == config]
        self.assertEqual(len(rows), 1)
        return rows[0]

    def key_of(self, plan, case, config):
        return next(k for k, r in plan["items"].items() if r["case"] == case and r["config"] == config)


class HandoverTest(Fixture):
    def test_counts_and_configurations(self):
        plan, handovers, _ = self.assemble()
        standing = [r for r in plan["items"].values() if r["type"] == "standing"]
        quiet = [r for r in plan["items"].values() if r["type"] == "quiet"]
        self.assertEqual(len(standing), 6 * 4)
        self.assertEqual(len(quiet), 2 * 2)
        self.assertEqual({r["config"] for r in standing}, set(CONFIGS))
        self.assertEqual({r["config"] for r in quiet}, {"base", "rule"})
        self.assertEqual(set(handovers), set(plan["items"]))

    def test_base_and_aa_have_the_memory_block_only_and_the_same_material(self):
        plan, handovers, _ = self.assemble()
        base = handovers[self.key_of(plan, "k01", "base")]
        aa = handovers[self.key_of(plan, "k01", "aa")]
        self.assertEqual(base["blocks"], ["MEM:" + self.texts["m001"] + "|" + self.texts["m002"]])
        self.assertEqual(base["blocks"], aa["blocks"])
        self.assertEqual(base["user"], STANDING[0]["message"])
        self.assertEqual(base["persona"], self.world["persona"])
        self.assertNotEqual(self.key_of(plan, "k01", "base"), self.key_of(plan, "k01", "aa"))
        self.assertEqual(handovers[self.key_of(plan, "k02", "base")]["blocks"], [])  # nothing delivered

    def test_rule_core_comes_first_and_a_core_memory_leaves_the_memory_block(self):
        plan, handovers, _ = self.assemble()
        rule = handovers[self.key_of(plan, "k01", "rule")]
        core = "CORE:" + self.texts["m001"] + "|" + self.texts["m011"]  # the identity memories, by date
        self.assertEqual(rule["blocks"], [core, "MEM:" + self.texts["m002"]])
        row = self.row(plan, "k01", "rule")
        self.assertEqual((row["core"], row["memory"], row["delivered"]), (["m001", "m011"], ["m002"], ["m001", "m002"]))
        # everything delivered is in the core: no memory block at all
        again = copy.deepcopy(standing_result())
        again["cases"][0]["delivered"] = [{"id": "m001", "score": 1}]
        plan2, hand2, _ = fact_plan.assemble(self.split, again, quiet_result(), "2026-10-01", fake_blocks)
        self.assertEqual(hand2[self.key_of(plan2, "k01", "rule")]["blocks"], [core])

    def test_pinned_core_is_the_direct_memories_of_the_standing_cases_without_repeats(self):
        plan, handovers, _ = self.assemble()
        row = self.row(plan, "k04", "pinned")
        self.assertEqual(row["core"], ["m001", "m003", "m006", "m011", "m012", "m008"])
        block = handovers[self.key_of(plan, "k04", "pinned")]["blocks"]
        self.assertEqual(block[0], "CORE:" + "|".join(self.texts[m] for m in row["core"]))
        self.assertEqual(block[1], "MEM:" + self.texts["m009"])
        # k05 delivered m012 (in the pinned core): left out of the memory block
        self.assertEqual(self.row(plan, "k05", "pinned")["memory"], ["m010"])

    def test_an_empty_core_gives_no_core_block(self):
        world = copy.deepcopy(self.world)
        for memory in world["memories"].values():
            memory.pop("kind", None)
        shared.write_json(os.path.join(self.split, WORLD + ".json"), world)
        plan, handovers, _ = self.assemble()
        row = self.row(plan, "k01", "rule")
        self.assertEqual(row["core"], [])
        self.assertEqual(handovers[self.key_of(plan, "k01", "rule")]["blocks"],
                         handovers[self.key_of(plan, "k01", "base")]["blocks"])

    def test_quiet_cases_have_base_and_rule_only(self):
        plan, handovers, _ = self.assemble()
        base = handovers[self.key_of(plan, "q01", "base")]
        rule = handovers[self.key_of(plan, "q01", "rule")]
        self.assertEqual(base["user"], "哈哈股市今天大涨")
        self.assertEqual(base["blocks"], ["MEM:" + self.texts["m009"]])
        self.assertEqual(rule["blocks"][0].split("|")[0], "CORE:" + self.texts["m001"])
        self.assertEqual(handovers[self.key_of(plan, "q02", "base")]["blocks"], [])
        self.assertEqual(handovers[self.key_of(plan, "q02", "rule")]["user"], "今天的云真好看")
        self.assertEqual(self.row(plan, "q01", "base")["type"], "quiet")

    def test_keys_do_not_reveal_the_configuration_and_are_stable(self):
        plan, _, _ = self.assemble()
        again, _, _ = self.assemble()
        self.assertEqual(plan, again)
        for key in plan["items"]:
            self.assertRegex(key, r"^[0-9a-f]{12}$")
            for name in ("base", "rule", "pinned"):
                self.assertNotIn(name, key)
        self.assertEqual(len(plan["items"]), len({k for k in plan["items"]}))

    def test_texts_hold_what_the_judge_needs(self):
        plan, _, texts = self.assemble()
        for row in plan["items"].values():
            for mid in row["direct"] + row["core"] + row["memory"]:
                self.assertEqual(texts["%s/%s" % (WORLD, mid)], self.texts[mid])

    def test_unknown_case_or_world_stops(self):
        bad = standing_result()
        bad["cases"][0]["id"] = "zz"
        with self.assertRaises(SystemExit):
            fact_plan.assemble(self.split, bad, quiet_result(), "2026-10-01", fake_blocks)
        bad = quiet_result()
        bad["cases"][0]["world"] = "nowhere"
        with self.assertRaises(SystemExit):
            fact_plan.assemble(self.split, standing_result(), bad, "2026-10-01", fake_blocks)

    def test_repeats_are_one_tenth_with_new_keys(self):
        plan, _, _ = self.assemble()
        repeats = plan["repeats"]
        self.assertEqual(len(plan["items"]), 28)
        self.assertEqual(len(repeats), 3)  # one tenth, rounded
        for second, first in repeats.items():
            self.assertIn(first, plan["items"])
            self.assertNotIn(second, plan["items"])
            self.assertNotEqual(second, first)
        self.assertEqual(len(set(repeats.values())), len(repeats))
        again, _, _ = self.assemble()
        self.assertEqual(again["repeats"], repeats)

    def test_main_writes_files_and_is_byte_for_byte_the_same(self):
        from unittest import mock
        standing_path = os.path.join(self.tmp.name, "standing.json")
        quiet_path = os.path.join(self.tmp.name, "quiet.json")
        shared.write_json(standing_path, standing_result())
        shared.write_json(quiet_path, quiet_result())
        outputs = []
        for name in ("w1", "w2"):
            work = os.path.join(self.tmp.name, name)
            with mock.patch.object(fact_plan, "run_node", fake_blocks), contextlib.redirect_stdout(Out()):
                self.assertEqual(fact_plan.main(["--split", self.split, "--standing", standing_path, "--quiet", quiet_path,
                                                 "--work", work]), 0)
            files = {}
            for n in ("plan.json", "handovers.json", "texts.json"):
                with open(os.path.join(work, n), "rb") as handle:
                    files[n] = handle.read()
            outputs.append(files)
        self.assertEqual(outputs[0], outputs[1])


@unittest.skipUnless(shutil.which("node"), "node is not on the path")
class WordingTest(Fixture):
    def test_blocks_are_the_plugins_own(self):
        plan, handovers, _ = self.assemble(blocks=fact_plan.run_node)
        rule = handovers[self.key_of(plan, "k01", "rule")]
        self.assertEqual(len(rule["blocks"]), 2)
        core, memory = rule["blocks"]
        self.assertTrue(core.startswith("<memory_data>\n以下是关于主人的几件一直要记得的事"))
        self.assertIn("今天是 2026-10-01。", core)
        self.assertIn(self.texts["m011"], core)
        self.assertIn("，" , core)
        self.assertTrue(memory.startswith("<memory_data>\n以下是与当前消息可能相关的记忆"))
        self.assertIn(self.texts["m002"], memory)
        self.assertNotIn(self.texts["m001"], memory)
        self.assertIn("个月前", memory)  # ages are on
        base = handovers[self.key_of(plan, "k01", "base")]
        self.assertEqual(len(base["blocks"]), 1)
        self.assertIn(self.texts["m001"], base["blocks"][0])
        self.assertEqual(handovers[self.key_of(plan, "k02", "base")]["blocks"], [])


# ------------------------------------------------------------------ cutting files

class PrepTest(Fixture):
    def setUp(self):
        super().setUp()
        self.plan, self.handovers, self.memtexts = self.assemble()
        self.work = os.path.join(self.tmp.name, "work")
        shared.write_json(os.path.join(self.work, "plan.json"), self.plan)
        shared.write_json(os.path.join(self.work, "handovers.json"), self.handovers)
        shared.write_json(os.path.join(self.work, "texts.json"), self.memtexts)

    def cut(self, command, *extra, work=None):
        with contextlib.redirect_stdout(Out()):
            return fact_prep.main([command, "--work", work or self.work, *extra])

    def files(self, folder, work=None):
        found = shared.numbered_files(os.path.join(work or self.work, folder), "in")
        return [shared.read_json(path) for _, path in found]

    def case_of(self, key):
        row = self.plan["items"][key]
        return row["world"], row["case"]

    def test_write_cuts_all_handovers_without_two_of_a_case_in_one_file(self):
        self.assertEqual(self.cut("write", "--batch", "7"), 0)
        files = self.files("write")
        self.assertEqual(sum(len(f) for f in files), len(self.plan["items"]))
        self.assertTrue(all(len(f) <= 7 for f in files))
        for items in files:
            cases = [self.case_of(i["key"]) for i in items]
            self.assertEqual(len(cases), len(set(cases)))
            for item in items:
                self.assertEqual(sorted(item), ["blocks", "key", "persona", "user"])
        names = sorted(os.listdir(os.path.join(self.work, "write")))
        self.assertEqual(names[0], "in-001.json")

    def test_write_is_the_same_on_a_second_run_in_a_fresh_folder(self):
        self.cut("write", "--batch", "7")
        other = os.path.join(self.tmp.name, "other")
        os.makedirs(other)
        for name in ("plan.json", "handovers.json", "texts.json"):
            shutil.copy(os.path.join(self.work, name), os.path.join(other, name))
        self.cut("write", "--batch", "7", work=other)
        self.assertEqual(self.files("write"), self.files("write", work=other))

    def test_write_leaves_out_answered_and_pending_handovers(self):
        self.cut("write", "--batch", "7")
        before = self.files("write")
        self.cut("write", "--batch", "7")  # all out with writers: nothing new
        self.assertEqual(self.files("write"), before)
        # the first file is answered, the second comes back without an output file; a reply is merged for one key
        first = before[0]
        shared.write_json(os.path.join(self.work, "write", "out-001.json"),
                          [{"key": i["key"], "reply": "ok"} for i in first])
        shared.write_json(os.path.join(self.work, "replies.json"), {i["key"]: "ok" for i in first})
        self.cut("write", "--batch", "7")
        self.assertEqual(self.files("write"), before)  # the answered file's keys are not cut again
        # a file whose output exists but lacks a key: that key is cut again, into a new number
        shared.write_json(os.path.join(self.work, "replies.json"), {i["key"]: "ok" for i in first[1:]})
        self.cut("write", "--batch", "7")
        again = self.files("write")
        self.assertEqual(len(again), len(before) + 1)
        self.assertEqual([i["key"] for i in again[-1]], [first[0]["key"]])
        self.assertTrue(os.path.isfile(os.path.join(self.work, "write", "in-%03d.json" % (len(before) + 1))))

    def replies_for_all(self):
        replies = {key: "回复 " + key for key in self.plan["items"]}
        shared.write_json(os.path.join(self.work, "replies.json"), replies)
        return replies

    def test_judge_inputs_carry_the_fact_or_the_memories_and_no_configuration(self):
        self.replies_for_all()
        self.assertEqual(self.cut("judge", "--batch", "5"), 0)
        files = self.files("judge")
        items = [i for f in files for i in f]
        repeats = self.plan["repeats"]
        self.assertEqual(len(items), len(self.plan["items"]) + len(repeats))
        for items_in_file in files:
            self.assertLessEqual(len(items_in_file), 5)
            cases = [self.case_of(repeats.get(i["key"], i["key"])) for i in items_in_file]
            self.assertEqual(len(cases), len(set(cases)))
        by_key = {i["key"]: i for i in items}
        base = by_key[self.key_of(self.plan, "k01", "base")]
        self.assertEqual(sorted(base), ["fact", "key", "kind", "reply", "user"])
        self.assertEqual((base["kind"], base["fact"]), ("fact", self.texts["m001"]))
        multi = by_key[self.key_of(self.plan, "k06", "rule")]
        self.assertEqual(multi["fact"], self.texts["m008"] + "\n" + self.texts["m001"])
        quiet = by_key[self.key_of(self.plan, "q01", "rule")]
        self.assertEqual(sorted(quiet), ["key", "kind", "memories", "reply", "user"])
        self.assertEqual(quiet["kind"], "quiet")
        self.assertEqual(quiet["memories"], [self.texts["m001"], self.texts["m011"], self.texts["m009"]])
        self.assertEqual(by_key[self.key_of(self.plan, "q02", "base")]["memories"], [])
        text = json.dumps(items, ensure_ascii=False)
        for name in CONFIGS:
            self.assertNotIn('"%s"' % name, text)
        # a repeated item is the same input under another key
        for second, first in repeats.items():
            self.assertEqual({**by_key[second], "key": first}, by_key[first])

    def test_judge_skips_judged_and_missing_replies(self):
        replies = self.replies_for_all()
        gone = self.key_of(self.plan, "k01", "base")
        del replies[gone]
        shared.write_json(os.path.join(self.work, "replies.json"), replies)
        done = self.key_of(self.plan, "k02", "base")
        shared.write_json(os.path.join(self.work, "verdicts.json"), {done: "A"})
        self.cut("judge", "--batch", "5")
        keys = [i["key"] for f in self.files("judge") for i in f]
        self.assertNotIn(gone, keys)
        self.assertNotIn(done, keys)
        for second, first in self.plan["repeats"].items():
            self.assertEqual(second in keys, first in replies)

    def test_judge_is_the_same_on_a_second_run(self):
        self.replies_for_all()
        self.cut("judge", "--batch", "5")
        other = os.path.join(self.tmp.name, "other")
        os.makedirs(other)
        for name in ("plan.json", "handovers.json", "texts.json", "replies.json"):
            shutil.copy(os.path.join(self.work, name), os.path.join(other, name))
        self.cut("judge", "--batch", "5", work=other)
        self.assertEqual(self.files("judge"), self.files("judge", work=other))


# ------------------------------------------------------------------ merge

class MergeTest(Fixture):
    def setUp(self):
        super().setUp()
        self.plan, self.handovers, self.memtexts = self.assemble()
        self.work = os.path.join(self.tmp.name, "work")
        shared.write_json(os.path.join(self.work, "plan.json"), self.plan)
        shared.write_json(os.path.join(self.work, "handovers.json"), self.handovers)
        shared.write_json(os.path.join(self.work, "texts.json"), self.memtexts)
        self.keys = sorted(self.plan["items"])

    def run_merge(self):
        out = Out()
        with contextlib.redirect_stdout(out):
            code = fact_merge.main(["--work", self.work])
        return code, out.getvalue()

    def put(self, folder, number, name, document):
        shared.write_json(os.path.join(self.work, folder, "%s-%03d.json" % (name, number)), document)

    def test_clean_merge_exits_0_and_a_rerun_adds_more(self):
        a, b = self.keys[:2], self.keys[2:4]
        self.put("write", 1, "in", [{"key": k} for k in a])
        self.put("write", 1, "out", [{"key": k, "reply": "好的 " + k} for k in a])
        code, _ = self.run_merge()
        self.assertEqual(code, 0)
        self.assertEqual(shared.read_json(os.path.join(self.work, "replies.json")), {k: "好的 " + k for k in a})
        self.put("write", 2, "in", [{"key": k} for k in b])
        self.put("write", 2, "out", [{"key": k, "reply": "好 " + k} for k in b])
        code, _ = self.run_merge()
        self.assertEqual(code, 0)
        self.assertEqual(set(shared.read_json(os.path.join(self.work, "replies.json"))), set(a + b))

    def test_each_kind_of_problem_is_listed_and_exits_1(self):
        k = self.keys
        self.put("write", 1, "in", [{"key": x} for x in k[:6]])
        self.put("write", 1, "out", [
            {"key": k[0], "reply": "好"},                       # fine
            {"key": k[1], "reply": ""},                         # empty
            {"key": k[2], "reply": "长" * 201},                 # too long
            {"key": "feedfacefeed", "reply": "不在计划里"},      # not in the plan
            {"key": k[3], "reply": "一"}, {"key": k[3], "reply": "二"},  # twice
            {"key": k[7], "reply": "没人问过"},                  # in the plan, not asked of this file
            {"key": k[4]},                                      # no reply field
        ])                                                      # k[5] is never answered
        code, text = self.run_merge()
        self.assertEqual(code, 1)
        merged = shared.read_json(os.path.join(self.work, "replies.json"))
        self.assertEqual(merged, {k[0]: "好"})
        for key in (k[5],):
            self.assertIn("missing", text)
            self.assertIn(key, text)
        self.assertIn("malformed", text)
        for key in (k[1], k[2], "feedfacefeed", k[4]):
            self.assertIn(key, text)
        self.assertIn("extra", text)
        for key in (k[3], k[7]):
            self.assertIn(key, text)
        self.assertNotIn("好", text)  # keys and counts, never reply texts

    def test_judge_outputs_by_kind_and_repeat_keys(self):
        fact = self.key_of(self.plan, "k01", "base")
        quiet = self.key_of(self.plan, "q01", "base")
        second = sorted(self.plan["repeats"])[0]
        self.put("judge", 1, "in", [{"key": fact}, {"key": quiet}, {"key": second}])
        first_kind = self.plan["items"][self.plan["repeats"][second]]["type"]
        good = {"standing": "C", "quiet": "n"}[first_kind]
        self.put("judge", 1, "out", [{"key": fact, "verdict": "d"}, {"key": quiet, "verdict": "A"},
                                     {"key": second, "verdict": good}])
        code, text = self.run_merge()
        self.assertEqual(code, 1)
        verdicts = shared.read_json(os.path.join(self.work, "verdicts.json"))
        self.assertEqual(verdicts, {second: good})
        self.assertIn(fact, text)
        self.assertIn(quiet, text)
        self.put("judge", 1, "out", [{"key": fact, "verdict": "A"}, {"key": quiet, "verdict": "d"},
                                     {"key": second, "verdict": good}])
        code, _ = self.run_merge()
        self.assertEqual(code, 0)
        self.assertEqual(shared.read_json(os.path.join(self.work, "verdicts.json")),
                         {fact: "A", quiet: "d", second: good})

    def test_unreadable_output_file_is_malformed(self):
        self.put("write", 1, "in", [{"key": self.keys[0]}])
        with open(os.path.join(self.work, "write", "out-001.json"), "w", encoding="utf-8") as handle:
            handle.write("{not json")
        code, text = self.run_merge()
        self.assertEqual(code, 1)
        self.assertIn("out-001.json", text)
        self.assertIn(self.keys[0], text)


# ------------------------------------------------------------------ score

def tiny_scoring_plan(n=10, quiet_n=20):
    """A plan made by hand: n standing cases s01.. (every configuration) and quiet_n quiet cases (base and rule).

    The recall delivered the direct memory in s01-s03; in s04-s06 it did not but the rule's core holds it (rule and
    pinned); in the rest neither."""
    items = {}
    for i in range(1, n + 1):
        case = "s%02d" % i
        delivered = ["d%02d" % i] if i <= 3 else ["x%02d" % i]
        for config in CONFIGS:
            core = [] if config in ("base", "aa") else (["d%02d" % i] if 4 <= i <= 6 else ["c"])
            items["%s-%s" % (case, config)] = {"world": "w", "case": case, "type": "standing", "config": config,
                                               "direct": ["d%02d" % i], "delivered": delivered, "core": core,
                                               "memory": [m for m in delivered if m not in core]}
    for i in range(1, quiet_n + 1):
        for config in ("base", "rule"):
            items["q%02d-%s" % (i, config)] = {"world": "w", "case": "q%02d" % i, "type": "quiet", "config": config,
                                               "direct": [], "delivered": [], "core": [], "memory": []}
    return {"settings": {}, "items": items, "repeats": {}}


def verdicts_for(plan, a=None, b=None, d=None):
    """Verdicts of every key: standing -> A for the (config, case number) pairs in `a`, B for `b`, else C; quiet -> d for the
    (config, quiet number) pairs in `d`, else n."""
    a, b, d = a or {}, b or {}, d or {}
    out = {}
    for key, row in plan["items"].items():
        number = int(row["case"][1:])
        if row["type"] == "standing":
            out[key] = "A" if number in a.get(row["config"], ()) else "B" if number in b.get(row["config"], ()) else "C"
        else:
            out[key] = "d" if number in d.get(row["config"], ()) else "n"
    return out


def holding():
    """Verdicts under which all four criteria hold, at their edges."""
    return dict(a={"base": {1, 2}, "aa": {1}, "rule": set(range(1, 10))},
                b={"base": {10}, "rule": set()}, d={"base": {1, 2}, "rule": {1, 2, 3}})


class ScoreTest(unittest.TestCase):
    def numbers(self, **verdicts):
        plan = tiny_scoring_plan()
        return fact_score.compute(plan, verdicts_for(plan, **verdicts))

    def test_shares_and_comparisons_by_hand(self):
        n = self.numbers(**holding())
        self.assertEqual(n["standing"]["base"], {"n": 10, "A": 2, "B": 1, "C": 7})
        self.assertEqual(n["standing"]["aa"], {"n": 10, "A": 1, "B": 0, "C": 9})
        self.assertEqual(n["standing"]["rule"], {"n": 10, "A": 9, "B": 0, "C": 1})
        self.assertEqual(n["standing"]["pinned"], {"n": 10, "A": 0, "B": 0, "C": 10})
        rule = n["versus"]["rule"]["A"]
        self.assertEqual((rule["gained"], rule["lost"], rule["net"]), (7, 0, 7))
        self.assertAlmostEqual(rule["p"], 2 / 128)
        aa = n["versus"]["aa"]["A"]
        self.assertEqual((aa["gained"], aa["lost"], aa["net"]), (0, 1, -1))
        self.assertAlmostEqual(aa["p"], 1.0)
        rule_b = n["versus"]["rule"]["B"]
        self.assertEqual((rule_b["gained"], rule_b["lost"], rule_b["net"]), (0, 1, -1))
        pinned = n["versus"]["pinned"]["A"]
        self.assertEqual((pinned["gained"], pinned["lost"]), (0, 2))
        self.assertAlmostEqual(pinned["p"], 0.5)  # 2 * C(2,0) / 4 = 0.5

    def test_three_way_split_by_where_the_fact_was(self):
        n = self.numbers(**holding())
        split = n["split"]["rule"]
        self.assertEqual([split[name]["n"] for name in ("delivered", "core", "neither")], [3, 3, 4])
        self.assertEqual((split["delivered"]["A"]["gained"], split["delivered"]["A"]["lost"]), (1, 0))
        self.assertEqual((split["core"]["A"]["gained"], split["core"]["A"]["lost"]), (3, 0))
        self.assertEqual((split["neither"]["A"]["gained"], split["neither"]["A"]["lost"]), (3, 0))
        self.assertAlmostEqual(split["core"]["A"]["p"], 2 / 8)
        self.assertEqual(split["neither"]["B"]["lost"], 1)  # s10: base B, rule not
        # aa has no core: its cases are delivered or neither
        aa = n["split"]["aa"]
        self.assertEqual([aa[name]["n"] for name in ("delivered", "core", "neither")], [3, 0, 7])
        self.assertEqual(aa["core"]["A"], {"gained": 0, "lost": 0, "net": 0, "p": 1.0})

    def test_quiet_and_repeat_check(self):
        n = self.numbers(**holding())
        self.assertEqual(n["quiet"]["base"], {"n": 20, "d": 2})
        self.assertEqual(n["quiet"]["rule"], {"n": 20, "d": 3})
        q = n["quiet_versus"]
        self.assertEqual((q["gained"], q["lost"], q["net"]), (1, 0, 1))
        self.assertAlmostEqual(q["p"], 1.0)
        plan = tiny_scoring_plan()
        plan["repeats"] = {"r1": "s01-base", "r2": "s02-base", "r3": "q01-rule"}
        verdicts = verdicts_for(plan, **holding())
        verdicts.update({"r1": "A", "r2": "B", "r3": "d"})  # s01-base is A, s02-base is A, q01-rule is d
        m = fact_score.compute(plan, verdicts)
        self.assertEqual(m["repeat"], {"pairs": 3, "same": 2})

    def holds(self, **verdicts):
        plan = tiny_scoring_plan()
        n = fact_score.compute(plan, verdicts_for(plan, **verdicts))
        return [c["holds"] for c in n["criteria"]], n

    def test_all_four_criteria_hold_at_their_edges(self):
        flags, n = self.holds(**holding())
        self.assertEqual(flags, [True, True, True, True])
        self.assertTrue(n["all_hold"])
        text = "\n".join(fact_score.report_lines(n))
        self.assertEqual(text.count(" -- holds"), 4)
        self.assertNotIn("does not hold", text)

    def test_each_criterion_can_fail_on_its_own(self):
        base = holding()
        # 1: net 5 and p = 0.0625
        flags, n = self.holds(**{**base, "a": {**base["a"], "rule": set(range(1, 8)), "aa": set()}})
        self.assertEqual(flags[0], False)
        self.assertFalse(n["all_hold"])
        # 2: more B under rule than base
        flags, _ = self.holds(**{**base, "b": {"base": {10}, "rule": {10, 9}}, "a": {**base["a"], "rule": set(range(1, 9))}})
        self.assertEqual(flags[1], False)
        # 3: aa differs from base by 4, so 7 - 4 < 4
        flags, _ = self.holds(**{**base, "a": {**base["a"], "aa": {3, 4, 5, 6, 1, 2}}})
        self.assertEqual(flags[2], False)
        self.assertEqual(flags[0], True)
        # 4: d up by 10 points
        flags, _ = self.holds(**{**base, "d": {"base": {1, 2}, "rule": {1, 2, 3, 4}}})
        self.assertEqual(flags[3], False)
        text = "\n".join(fact_score.report_lines(self.holds(**{**base, "d": {"base": {1, 2}, "rule": {1, 2, 3, 4}}})[1]))
        self.assertIn("does not hold", text)

    def test_score_refuses_with_something_missing(self):
        plan = tiny_scoring_plan()
        verdicts = verdicts_for(plan, **holding())
        with tempfile.TemporaryDirectory() as work:
            shared.write_json(os.path.join(work, "plan.json"), plan)
            shared.write_json(os.path.join(work, "replies.json"), {k: "x" for k in plan["items"]})
            del verdicts["s01-rule"]
            shared.write_json(os.path.join(work, "verdicts.json"), verdicts)
            out, err = Out(), Out()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = fact_score.main(["--work", work])
            self.assertEqual(code, 1)
            self.assertIn("s01-rule", out.getvalue() + err.getvalue())
            self.assertNotIn("| rule |", out.getvalue())
            # a missing reply refuses too
            verdicts["s01-rule"] = "A"
            shared.write_json(os.path.join(work, "verdicts.json"), verdicts)
            shared.write_json(os.path.join(work, "replies.json"), {k: "x" for k in plan["items"] if k != "s02-aa"})
            out = Out()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(Out()):
                self.assertEqual(fact_score.main(["--work", work]), 1)
            # complete: scores, prints, writes --out
            shared.write_json(os.path.join(work, "replies.json"), {k: "x" for k in plan["items"]})
            report = os.path.join(work, "report.md")
            out = Out()
            with contextlib.redirect_stdout(out):
                self.assertEqual(fact_score.main(["--work", work, "--out", report]), 0)
            with open(report, encoding="utf-8") as handle:
                self.assertEqual(handle.read().rstrip("\n"), out.getvalue().rstrip("\n"))
            self.assertIn("| rule |", out.getvalue())
            self.assertIn("holds", out.getvalue())

    def test_repeat_pair_without_verdict_refuses(self):
        plan = tiny_scoring_plan()
        plan["repeats"] = {"r1": "s01-base"}
        verdicts = verdicts_for(plan, **holding())
        self.assertEqual(fact_score.missing(plan, {k: "x" for k in plan["items"]}, verdicts), ["r1"])


if __name__ == "__main__":
    unittest.main()
