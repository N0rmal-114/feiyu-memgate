"""bench/chat/standing.py --core: the core memory (select.choose over the world's memories) put in front of the
model beside what the lookup delivered. Hand-made worlds on tests/fixtures/chat/fixture-world.json; the keyword
store needs no embeddings server."""
import contextlib
import io
import json
import os
import tempfile
import unittest

from tests.test_bench_chat_standing import _load, base_world, standing_case

KINDS = {"m001": "identity", "m008": "identity", "m010": "identity", "m003": "preference"}


class StandingCoreTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.standing = _load("standing")

    def make_split(self, folder, kinds=KINDS):
        world = base_world()
        for mid, kind in kinds.items():
            world["memories"][mid]["kind"] = kind
        # the wording is shared with m001 on purpose: the keyword store finds it; m008 it cannot find
        world["standing"] = [
            standing_case("k01", "最近想吃冰淇淋", ["m001"]),
            standing_case("k02", "哈哈股市今天大涨", ["m008"]),
        ]
        with open(os.path.join(folder, "fixture-world.json"), "w", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(world, ensure_ascii=False, indent=1) + "\n")
        return world

    def go(self, folder, **options):
        return self.standing.run_standing(folder, "sqlite", "http://unused", "fake", **options)

    def test_the_default_is_no_core_and_the_output_is_the_one_it_was(self):
        with tempfile.TemporaryDirectory() as folder:
            self.make_split(folder)
            default, none = self.go(folder), self.go(folder, core="none")
        self.assertEqual(json.dumps(default), json.dumps(none))
        self.assertNotIn("core", default["settings"])
        for case in default["cases"]:
            self.assertFalse({"core", "core_characters"} & set(case))
            self.assertEqual(case["in_front"], [d["id"] for d in case["delivered"]])
        self.assertEqual(set(default["summary"]["all"]), {"n", "direct_hit", "items", "noise"})
        self.assertEqual(self.standing.format_table(default["summary"]).splitlines()[0],
                         "| scope | n | direct_hit | items | noise |")

    def test_identity_core_follows_the_delivered_ids_and_adds_no_duplicate(self):
        with tempfile.TemporaryDirectory() as folder:
            self.make_split(folder)
            result = self.go(folder, core="identity")
        first, second = result["cases"]
        delivered = [d["id"] for d in first["delivered"]]
        self.assertIn("m001", delivered)
        # oldest identity memory first: m001 (2026-06-02), m008 (07-01), m010 (08-20); m003 is a preference
        self.assertEqual((first["core"], first["core_characters"]), (["m001", "m008", "m010"], 21 + 23 + 16))
        self.assertEqual(first["in_front"], delivered + [m for m in ("m008", "m010") if m not in delivered])
        self.assertEqual(len(first["in_front"]), len(set(first["in_front"])))
        # items and noise count what the lookup delivered, not the core
        self.assertEqual(first["items"], len(delivered))
        self.assertEqual(first["noise"], len([m for m in delivered if m not in ("m001", "m002")]))
        self.assertEqual(second["delivered"], [])
        self.assertEqual(second["in_front"], ["m001", "m008", "m010"])
        self.assertEqual((second["direct_hit"], second["items"], second["noise"]), (1, 0, 0))

    def test_a_case_missed_by_the_lookup_is_found_through_the_core(self):
        with tempfile.TemporaryDirectory() as folder:
            self.make_split(folder)
            without, result = self.go(folder, core="none"), self.go(folder, core="identity")
        self.assertEqual(without["summary"]["all"]["direct_hit"], 0.5)  # the lookup finds k01 only
        self.assertEqual(result["summary"]["all"]["direct_hit"], 1.0)  # the core brings m008 for k02

    def test_without_identity_memories_the_core_is_empty_and_changes_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            self.make_split(folder, kinds={"m003": "preference"})
            plain, result = self.go(folder), self.go(folder, core="identity")
        for before, after in zip(plain["cases"], result["cases"]):
            self.assertEqual((after["core"], after["core_characters"]), ([], 0))
            for key in ("delivered", "in_front", "direct_hit", "items", "noise"):
                self.assertEqual(before[key], after[key])

    def test_the_summary_has_the_mean_core_numbers_overall_and_per_world(self):
        with tempfile.TemporaryDirectory() as folder:
            self.make_split(folder)
            summary = self.go(folder, core="identity")["summary"]
        for scope in (summary["all"], summary["worlds"]["fixture-demo"]):
            self.assertEqual((scope["core_items"], scope["core_characters"]), (3.0, 60.0))
        self.assertEqual(summary["all"]["n"], 2)

    def test_the_settings_say_which_core_was_used(self):
        with tempfile.TemporaryDirectory() as folder:
            self.make_split(folder)
            self.assertEqual(self.go(folder, core="identity")["settings"]["core"], "identity")

    def test_memory_text_is_never_in_the_output(self):
        with tempfile.TemporaryDirectory() as folder:
            world = self.make_split(folder)
            result = self.go(folder, core="identity")
        dumped = json.dumps(result, ensure_ascii=False)
        for memory in world["memories"].values():
            self.assertNotIn(memory["text"], dumped)

    def test_same_input_same_output(self):
        with tempfile.TemporaryDirectory() as folder:
            self.make_split(folder)
            self.assertEqual(json.dumps(self.go(folder, core="identity")), json.dumps(self.go(folder, core="identity")))

    def test_a_bad_core_stops_the_run(self):
        with tempfile.TemporaryDirectory() as folder:
            self.make_split(folder)
            with self.assertRaises(SystemExit):
                self.go(folder, core="everything")

    def test_the_command_line_takes_core_and_the_table_gains_the_core_columns(self):
        with tempfile.TemporaryDirectory() as folder:
            self.make_split(folder)
            out = os.path.join(folder, "o.json")
            stream = io.StringIO()
            with contextlib.redirect_stdout(stream):
                code = self.standing.main(["--split", folder, "--backend", "sqlite", "--core", "identity",
                                           "--out", out])
            with open(out, encoding="utf-8") as handle:
                document = json.load(handle)
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                self.standing.main(["--split", folder, "--backend", "sqlite", "--core", "maybe"])
        self.assertEqual(code, 0)
        self.assertEqual(document["settings"]["core"], "identity")
        lines = stream.getvalue().splitlines()
        self.assertEqual(lines[0], "| scope | n | direct_hit | items | noise | core_items | core_chars |")
        self.assertTrue(lines[2].startswith("| all | 2 | 100.0 |"), lines[2])
        self.assertTrue(lines[2].endswith("| 3.00 | 60.0 |"), lines[2])

    def test_the_command_line_default_prints_the_old_table(self):
        with tempfile.TemporaryDirectory() as folder:
            self.make_split(folder)
            stream = io.StringIO()
            with contextlib.redirect_stdout(stream):
                self.standing.main(["--split", folder, "--backend", "sqlite"])
        self.assertEqual(stream.getvalue().splitlines()[0], "| scope | n | direct_hit | items | noise |")


if __name__ == "__main__":
    unittest.main()
