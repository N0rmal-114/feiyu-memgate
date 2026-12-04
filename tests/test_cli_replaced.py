"""`feiyu-memgate memories replaced`, the tags `list` and `show` give a marked memory, and the line `check` has for a
client with the setting `replace`. The commands work on the configuration directly, as the other `memories` commands
do: no client, no identity table and no `manage` setting is needed."""
import unittest

from tests.test_cli_memories import RECORDS, Case, NoCues, run  # noqa: F401 - NoCues: second_store("NoCues")

from feiyu_memgate.backends.inmemory import InMemoryBackend

MARK = "superseded_by"


class NoSetFields(InMemoryBackend):
    set_fields = None


class Plain(InMemoryBackend):
    stores_fields = False


class ReplacedTests(Case):
    def test_by_marks_the_memory_and_prints_the_refs_only(self):
        self.seed()
        code, out = run("memories", "replaced", "--config", self.config(), "private", "a1", "--by", "b1")
        self.assertEqual((code, out), (0, "已标记：a1 被 b1 取代\n"))
        self.assertEqual(self.records()["a1"]["fields"][MARK], "b1")
        self.assertEqual(self.records()["a1"]["text"], RECORDS["a1"][0])
        self.assertNotIn(MARK, self.records()["b1"]["fields"])
        self.assertNotIn("ALPHA", out)

    def test_clear_takes_the_mark_off(self):
        self.seed()
        path = self.config()
        run("memories", "replaced", "--config", path, "private", "a1", "--by", "b1")
        code, out = run("memories", "replaced", "--config", path, "private", "a1", "--clear")
        self.assertEqual((code, out), (0, "已去掉标记：a1\n"))
        self.assertNotIn(MARK, self.records()["a1"]["fields"])

    def test_one_of_by_and_clear_is_needed(self):
        self.seed()
        with self.assertRaises(SystemExit):
            run("memories", "replaced", "--config", self.config(), "private", "a1")
        with self.assertRaises(SystemExit):
            run("memories", "replaced", "--config", self.config(), "private", "a1", "--by", "b1", "--clear")

    def test_a_memory_cannot_replace_itself_and_nothing_changes(self):
        self.seed()
        code, out = run("memories", "replaced", "--config", self.config(), "private", "a1", "--by", "a1")
        self.assertEqual(code, 1)
        self.assertTrue(out.startswith("错误："), out)
        self.assertNotIn(MARK, self.records()["a1"]["fields"])

    def test_both_memories_have_to_be_in_the_store(self):
        self.seed()
        path = self.config(self.second_store())
        code, out = run("memories", "replaced", "--config", path, "private", "nope", "--by", "b1")
        self.assertEqual(code, 1)
        self.assertIn("错误：存储 private 里没有这个记忆：nope", out)
        code, out = run("memories", "replaced", "--config", path, "private", "a1", "--by", "z1")  # z1 is in `second`
        self.assertEqual(code, 1)
        self.assertIn("错误：存储 private 里没有这个记忆：z1", out)
        code, out = run("memories", "replaced", "--config", path, "nothing", "a1", "--by", "b1")
        self.assertEqual(code, 1)
        self.assertIn("错误：没有这个存储：nothing", out)
        self.assertNotIn(MARK, self.records()["a1"]["fields"])

    def test_clearing_a_memory_that_is_not_there_is_an_error(self):
        self.seed()
        code, out = run("memories", "replaced", "--config", self.config(), "private", "nope", "--clear")
        self.assertEqual(code, 1)
        self.assertIn("错误：存储 private 里没有这个记忆：nope", out)

    def test_a_store_that_cannot_change_a_field_is_refused_with_the_reason(self):
        self.seed()
        for kind, reason in (("NoSetFields", "不记录字段"), ("Plain", "不记录字段")):
            with self.subTest(kind=kind):
                path = self.config('\n[stores.second]\ntype = "tests.test_cli_replaced:%s"\n' % kind)
                code, out = run("memories", "replaced", "--config", path, "second", "x", "--by", "y")
                self.assertEqual(code, 1)
                self.assertIn("错误：存储 second 不能标记被取代：" + reason, out)

    def test_a_read_only_store_is_refused(self):
        self.seed()
        code, out = run("memories", "replaced", "--config", self.config("writable = false"), "private", "a1", "--by",
                        "b1")
        self.assertEqual(code, 1)
        self.assertIn("不能标记被取代：只读", out)
        self.assertNotIn(MARK, self.records()["a1"]["fields"])


class ListAndShowTests(Case):
    def test_an_unmarked_store_prints_exactly_what_it_did(self):
        self.seed()
        _, out = run("memories", "list", "--config", self.config())
        self.assertNotIn("取代", out)

    def test_list_tags_a_marked_memory_whose_replacement_is_stored(self):
        self.seed()
        path = self.config()
        run("memories", "replaced", "--config", path, "private", "a1", "--by", "b1")
        code, out = run("memories", "list", "--config", path)
        lines = {line.split()[1]: line for line in out.splitlines()[:-1]}
        self.assertTrue(lines["a1"].endswith(" 被取代"), lines["a1"])
        self.assertNotIn("取代", lines["b1"])
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines()[-1], "共 5 条")

    def test_list_says_when_the_replacement_is_gone(self):
        self.seed()
        path = self.config()
        run("memories", "replaced", "--config", path, "private", "a1", "--by", "b1")
        run("memories", "delete", "--config", path, "private", "b1", "--yes")
        _, out = run("memories", "list", "--config", path)
        line = next(line for line in out.splitlines() if " a1 " in line)
        self.assertTrue(line.endswith(" 取代者已不在"), line)

    def test_show_has_a_line_for_a_marked_memory_only(self):
        self.seed()
        path = self.config()
        run("memories", "replaced", "--config", path, "private", "a1", "--by", "b1")
        _, out = run("memories", "show", "--config", path, "private", "a1")
        self.assertIn("被取代：被 b1 取代", out)
        _, out = run("memories", "show", "--config", path, "private", "b1")
        self.assertNotIn("取代", out)

    def test_show_says_when_the_replacement_is_gone(self):
        self.seed()
        path = self.config()
        run("memories", "replaced", "--config", path, "private", "a1", "--by", "b1")
        run("memories", "delete", "--config", path, "private", "b1", "--yes")
        _, out = run("memories", "show", "--config", path, "private", "a1")
        self.assertIn("被取代：标记指向 b1，它已不在存储里，不起作用", out)

    def test_the_export_carries_the_mark_in_the_fields(self):
        self.seed()
        path = self.config()
        run("memories", "replaced", "--config", path, "private", "a1", "--by", "b1")
        out_path = self.dir / "out.jsonl"
        run("memories", "export", "--config", path, "--out", str(out_path))
        import json
        rows = {r["id"]: r for r in map(json.loads, out_path.read_text(encoding="utf-8").splitlines())}
        self.assertEqual(rows["a1"]["fields"][MARK], "b1")


class CheckTests(Case):
    def check(self, client_extra="", extra_stores=""):
        path = self.config(extra_stores, client_extra=client_extra)
        code, out = run("check", "--config", path)
        self.assertEqual(code, 0, out)
        return out

    def test_without_the_setting_nothing_is_said(self):
        self.seed()
        self.assertNotIn("replaces", self.check('write = "private"'))

    def test_a_client_with_replace_and_a_capable_write_store(self):
        self.seed()
        out = self.check('write = "private"\nreplace = true')
        self.assertIn("写入时标记被取代的记忆（replaces）：", out)
        self.assertIn("  owner：写入存储 private 可以", out)

    def test_a_write_store_that_cannot(self):
        self.seed()
        extra = '\n[stores.second]\ntype = "tests.test_cli_replaced:Plain"\n'
        out = self.check('write = "second"\nreplace = true', extra)
        self.assertIn("  owner：写入存储 second 不能：不记录字段，或没有 set_fields", out)

    def test_a_client_that_cannot_write(self):
        self.seed()
        out = self.check("replace = true")
        self.assertIn("  owner：没有写入存储，用不上", out)


if __name__ == "__main__":
    unittest.main()
