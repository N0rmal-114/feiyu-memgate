"""The `feiyu-memgate memories ...` commands and the memory management part of `check`, on temporary configurations
with sqlite stores. The commands work on the configuration directly: no client, no identity table and no `manage`
setting is needed, and they apply no redactor (it is the operator's own terminal)."""
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from feiyu_memgate import cli, registry
from feiyu_memgate.backends.inmemory import InMemoryBackend
from feiyu_memgate.forgetting.archive import Archive

LONG = "LONG-" + "很" * 70  # 75 characters

# ref -> (text, date, fields, cues)
RECORDS = {
    "a1": ("ALPHA 主人住在杭州", "2025-05-05", {"kind": "identity"}, ["home city", "where I live"]),
    "b1": ("BETA 周五的晚饭", "2026-03-03", {"kind": "event"}, []),
    "b2": ("BETA-TWO 同一天的另一件", "2026-03-03", {}, ["same day"]),
    "c1": ("GAMMA 没有日期", None, {}, []),
    "d1": (LONG, "2026-04-04", {}, []),
}
SECOND = {"z1": ("ZETA 第二个存储里的", "2026-03-03", {}, [])}


class NoRecords(InMemoryBackend):
    """A store that cannot list its records."""
    records = None


class NoDelete(InMemoryBackend):
    delete = None


class NoCues(InMemoryBackend):
    stores_cues = False


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(list(argv))
    return code, out.getvalue()


def toml_path(path):
    return Path(path).as_posix()


class Case(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.dir = Path(self._dir.name)

    def seed(self, name="private.db", records=RECORDS):
        store = registry.create("backend", {"type": "sqlite", "path": str(self.dir / name)})
        try:
            for ref, (text, date, fields, cues) in records.items():
                store.put(text, ref=ref, date=date, fields=fields, cues=cues)
        finally:
            store.close()

    def config(self, extra_stores="", forgetting=False, client_extra="", clients=True):
        text = """
[stores.private]
type = "sqlite"
path = "%s"
%s
""" % (toml_path(self.dir / "private.db"), extra_stores)
        if clients:
            text += """
[clients.owner]
recall = ["private"]
%s
""" % client_extra
        if forgetting:
            text += """
[forgetting]
stores = ["private"]
ledger = "%s"
archive = "%s"
""" % (toml_path(self.dir / "ledger.db"), toml_path(self.dir / "archive.db"))
        path = self.dir / "gateway.toml"
        path.write_text(text, encoding="utf-8")
        return str(path)

    def second_store(self, kind="sqlite"):
        if kind == "sqlite":
            self.seed("second.db", SECOND)
            return '\n[stores.second]\ntype = "sqlite"\npath = "%s"\n' % toml_path(self.dir / "second.db")
        return '\n[stores.second]\ntype = "tests.test_cli_memories:%s"\n' % kind

    def records(self, name="private.db"):
        store = registry.create("backend", {"type": "sqlite", "path": str(self.dir / name)})
        try:
            return {r["ref"]: r for r in store.records()}
        finally:
            store.close()


class ListTests(Case):
    def test_one_line_per_memory_in_the_order_of_the_route_and_a_last_line_with_the_total(self):
        self.seed()
        code, out = run("memories", "list", "--config", self.config())
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertEqual(lines, [
            "private d1 2026-04-04 75 0",
            "private b1 2026-03-03 %d 0" % len(RECORDS["b1"][0]),
            "private b2 2026-03-03 %d 1" % len(RECORDS["b2"][0]),
            "private a1 2025-05-05 %d 2" % len(RECORDS["a1"][0]),
            "private c1 - %d 0" % len(RECORDS["c1"][0]),
            "共 5 条"])

    def test_the_order_goes_date_descending_then_stores_then_id_over_all_stores(self):
        self.seed()
        code, out = run("memories", "list", "--config", self.config(self.second_store()))
        self.assertEqual(code, 0)
        self.assertEqual([line.split()[:2] for line in out.splitlines()[:-1]],
                         [["private", "d1"], ["private", "b1"], ["private", "b2"], ["second", "z1"],
                          ["private", "a1"], ["private", "c1"]])

    def test_show_text_adds_the_first_60_characters(self):
        self.seed()
        _, out = run("memories", "list", "--config", self.config(), "--show-text")
        lines = out.splitlines()
        self.assertTrue(lines[0].endswith(" " + LONG[:60]))
        self.assertEqual(len(lines[0].split(" ", 5)[5]), 60)
        self.assertTrue(lines[1].endswith(" " + RECORDS["b1"][0]))
        _, plain = run("memories", "list", "--config", self.config())
        self.assertNotIn("ALPHA", plain)  # without the flag no text is printed

    def test_store_picks_one_and_an_unknown_one_is_an_error(self):
        self.seed()
        path = self.config(self.second_store())
        code, out = run("memories", "list", "--config", path, "--store", "second")
        self.assertEqual((code, out.splitlines()), (0, ["second z1 2026-03-03 %d 0" % len(SECOND["z1"][0]),
                                                        "共 1 条"]))
        code, out = run("memories", "list", "--config", path, "--store", "nothing")
        self.assertEqual(code, 1)
        self.assertIn("错误：没有这个存储：nothing", out)

    def test_query_is_a_casefolded_substring_of_the_text_or_a_cue(self):
        self.seed()
        path = self.config()
        for query, refs in (("beta", ["b1", "b2"]), ("HOME CITY", ["a1"]), ("  same day ", ["b2"]), ("nothing", [])):
            with self.subTest(query=query):
                code, out = run("memories", "list", "--config", path, "--query", query)
                self.assertEqual(code, 0)
                self.assertEqual([line.split()[1] for line in out.splitlines()[:-1]], refs)
                self.assertEqual(out.splitlines()[-1], "共 %d 条" % len(refs))

    def test_limit_and_offset_page_and_the_total_stays_whole(self):
        self.seed()
        path = self.config()
        code, out = run("memories", "list", "--config", path, "--limit", "2", "--offset", "1")
        self.assertEqual([line.split()[1] for line in out.splitlines()[:-1]], ["b1", "b2"])
        self.assertEqual(out.splitlines()[-1], "共 5 条")
        self.assertEqual(run("memories", "list", "--config", path, "--offset", "9")[1], "共 5 条\n")

    def test_bad_query_limit_and_offset_are_errors_and_nothing_is_listed(self):
        self.seed()
        path = self.config()
        for args in (("--query", ""), ("--query", "  "), ("--query", "q" * 201), ("--limit", "0"),
                     ("--limit", "1001"), ("--limit", "x"), ("--offset", "-1"), ("--offset", "x")):
            with self.subTest(args=args):
                code, out = run("memories", "list", "--config", path, *args)
                self.assertEqual(code, 1)
                self.assertTrue(out.startswith("错误："))
                self.assertNotIn("共", out)
        self.assertEqual(run("memories", "list", "--config", path, "--limit", "1000")[0], 0)

    def test_the_default_limit_is_20(self):
        self.seed(records={"r%03d" % i: ("memory %d" % i, "2026-01-01", {}, []) for i in range(30)})
        _, out = run("memories", "list", "--config", self.config())
        self.assertEqual(len(out.splitlines()), 21)
        self.assertEqual(out.splitlines()[-1], "共 30 条")

    def test_a_store_that_cannot_list_has_a_line_and_the_exit_code_is_1(self):
        self.seed()
        code, out = run("memories", "list", "--config", self.config(self.second_store("NoRecords")))
        self.assertEqual(code, 1)
        self.assertIn("second：不能列出记录", out)
        self.assertEqual(out.splitlines()[-1], "共 5 条")  # the others are still listed

    def test_no_client_identity_or_manage_setting_is_needed(self):
        self.seed()
        path = Path(self.config())
        text = path.read_text(encoding="utf-8")
        self.assertNotIn("manage", text)
        self.assertNotIn("identity", text)
        code, out = run("memories", "list", "--config", str(path))
        self.assertEqual((code, out.splitlines()[-1]), (0, "共 5 条"))

    def test_a_tenant_store_can_be_named_as_provider_and_id(self):
        self.seed()
        tenants = os.path.join(self.dir, "tenants")
        os.makedirs(tenants)
        store = registry.create("backend", {"type": "sqlite", "path": os.path.join(tenants, "g1.db")})
        store.put("TENANT-ONE memory", ref="t1", date="2026-05-05")
        store.close()
        extra = ""
        path = Path(self.config(extra))
        path.write_text(path.read_text(encoding="utf-8") + """
[tenants.group]
type = "directory"
path = "%s"
audience = "group"
""" % toml_path(tenants), encoding="utf-8")
        code, out = run("memories", "list", "--config", str(path), "--store", "group:g1")
        self.assertEqual((code, out.splitlines()), (0, ["group:g1 t1 2026-05-05 17 0", "共 1 条"]))

    def test_a_store_that_fails_is_an_error_line_with_the_type_only(self):
        self.seed()
        with mock.patch("feiyu_memgate.backends.sqlite.SQLiteBackend.records", side_effect=RuntimeError("secret ALPHA")):
            code, out = run("memories", "list", "--config", self.config())
        self.assertEqual((code, out), (1, "错误：RuntimeError\n"))


class ShowTests(Case):
    def test_the_whole_memory_is_printed(self):
        self.seed()
        code, out = run("memories", "show", "--config", self.config(), "private", "a1")
        self.assertEqual(code, 0)
        self.assertIn("a1", out)
        self.assertIn("2025-05-05", out)
        self.assertIn("kind=identity", out)
        self.assertIn("home city", out)
        self.assertIn("where I live", out)
        self.assertIn(RECORDS["a1"][0], out)

    def test_a_memory_without_date_fields_or_cues(self):
        self.seed()
        code, out = run("memories", "show", "--config", self.config(), "private", "c1")
        self.assertEqual(code, 0)
        self.assertIn(RECORDS["c1"][0], out)

    def test_the_whole_long_text_is_printed(self):
        self.seed()
        _, out = run("memories", "show", "--config", self.config(), "private", "d1")
        self.assertIn(LONG, out)

    def test_no_such_memory_or_store(self):
        self.seed()
        path = self.config()
        code, out = run("memories", "show", "--config", path, "private", "nope")
        self.assertEqual(code, 1)
        self.assertIn("错误：存储 private 里没有这个记忆：nope", out)
        code, out = run("memories", "show", "--config", path, "nothing", "a1")
        self.assertEqual(code, 1)
        self.assertIn("错误：没有这个存储：nothing", out)

    def test_a_store_that_cannot_list_cannot_show(self):
        code, out = run("memories", "show", "--config", self.config(self.second_store("NoRecords")), "second", "x")
        self.assertEqual(code, 1)
        self.assertIn("不能列出记录", out)


class ExportTests(Case):
    def read(self, path):
        with open(path, encoding="utf-8") as f:
            return [json.loads(line) for line in f.read().splitlines()]

    def test_one_json_line_per_memory_in_the_list_order_with_absent_keys(self):
        self.seed()
        out_path = self.dir / "out.jsonl"
        code, out = run("memories", "export", "--config", self.config(self.second_store()), "--out", str(out_path))
        self.assertEqual((code, out), (0, "已导出 6 条\n"))
        rows = self.read(out_path)
        self.assertEqual([(r["source"], r["id"]) for r in rows],
                         [("private", "d1"), ("private", "b1"), ("private", "b2"), ("second", "z1"),
                          ("private", "a1"), ("private", "c1")])
        by_id = {r["id"]: r for r in rows}
        self.assertEqual(by_id["a1"], {"source": "private", "id": "a1", "text": RECORDS["a1"][0],
                                       "date": "2025-05-05", "fields": {"kind": "identity", "audience": "owner"},  # stamped when the gateway starts
                                       "cues": ["home city", "where I live"]})
        self.assertEqual(set(by_id["c1"]), {"source", "id", "text", "fields"})  # no date, no cues
        self.assertEqual(set(by_id["b2"]), {"source", "id", "text", "date", "fields", "cues"})
        self.assertEqual(by_id["d1"]["text"], LONG)  # whole

    def test_a_memory_with_nothing_but_text_has_no_other_key(self):
        self.seed()
        out_path = self.dir / "out.jsonl"
        extra = '\n[stores.second]\ntype = "inmemory"\nmemories = ["just a text"]\n'
        code, _ = run("memories", "export", "--config", self.config(extra), "--out", str(out_path), "--store", "second")
        self.assertEqual(code, 0)
        (row,) = self.read(out_path)
        self.assertEqual(set(row), {"source", "id", "text", "fields"})  # the gateway stamps the audience on start
        self.assertEqual(row["text"], "just a text")

    def test_the_file_is_utf8_without_escapes(self):
        self.seed()
        out_path = self.dir / "out.jsonl"
        run("memories", "export", "--config", self.config(), "--out", str(out_path))
        self.assertIn("主人住在杭州".encode("utf-8"), out_path.read_bytes())

    def test_store_exports_only_that_one(self):
        self.seed()
        out_path = self.dir / "out.jsonl"
        code, out = run("memories", "export", "--config", self.config(self.second_store()), "--out", str(out_path),
                        "--store", "second")
        self.assertEqual((code, out), (0, "已导出 1 条\n"))
        self.assertEqual([r["id"] for r in self.read(out_path)], ["z1"])

    def test_the_output_names_no_text(self):
        self.seed()
        _, out = run("memories", "export", "--config", self.config(), "--out", str(self.dir / "o.jsonl"))
        for memory, *_ in RECORDS.values():
            self.assertNotIn(memory, out)

    def test_an_existing_file_is_refused_without_force_and_left_alone(self):
        self.seed()
        out_path = self.dir / "out.jsonl"
        out_path.write_text("old", encoding="utf-8")
        code, out = run("memories", "export", "--config", self.config(), "--out", str(out_path))
        self.assertEqual(code, 1)
        self.assertIn("已经有这个文件", out)
        self.assertEqual(out_path.read_text(encoding="utf-8"), "old")
        code, out = run("memories", "export", "--config", self.config(), "--out", str(out_path), "--force")
        self.assertEqual((code, out), (0, "已导出 5 条\n"))
        self.assertEqual(len(self.read(out_path)), 5)

    def test_a_failure_while_writing_leaves_no_file_and_no_temporary_one(self):
        self.seed()
        out_path = self.dir / "out.jsonl"
        out_path.write_text("old", encoding="utf-8")
        with mock.patch.object(json, "dumps", side_effect=[OSError("disk full")]):
            code, out = run("memories", "export", "--config", self.config(), "--out", str(out_path), "--force")
        self.assertEqual((code, out), (1, "错误：OSError\n"))
        self.assertEqual(out_path.read_text(encoding="utf-8"), "old")
        self.assertEqual(sorted(p.name for p in self.dir.iterdir() if p.name.startswith("out")), ["out.jsonl"])

    def test_a_new_file_that_fails_is_not_left_half_written(self):
        self.seed()
        out_path = self.dir / "out.jsonl"
        real = json.dumps
        calls = []

        def failing(*args, **kwargs):
            calls.append(1)
            if len(calls) == 3:
                raise OSError("disk full")
            return real(*args, **kwargs)
        with mock.patch.object(json, "dumps", failing):
            code, _ = run("memories", "export", "--config", self.config(), "--out", str(out_path))
        self.assertEqual(code, 1)
        self.assertEqual([p.name for p in self.dir.iterdir() if p.name.startswith("out")], [])

    def test_a_store_that_cannot_list_is_skipped_with_a_line_or_refused_when_named(self):
        self.seed()
        path = self.config(self.second_store("NoRecords"))
        code, out = run("memories", "export", "--config", path, "--out", str(self.dir / "o.jsonl"))
        self.assertEqual(code, 0)
        self.assertIn("跳过 second：不能列出记录", out)
        self.assertEqual(len(self.read(self.dir / "o.jsonl")), 5)
        code, out = run("memories", "export", "--config", path, "--out", str(self.dir / "p.jsonl"), "--store", "second")
        self.assertEqual(code, 1)
        self.assertFalse((self.dir / "p.jsonl").exists())


class CuesTests(Case):
    def test_set_replaces_the_cues_and_prints_how_many(self):
        self.seed()
        path = self.config()
        code, out = run("memories", "cues", "--config", path, "private", "a1", "--set", " winter ", "cold snow", "winter")
        self.assertEqual((code, out), (0, "现在有 2 条线索\n"))
        self.assertEqual(self.records()["a1"]["cues"], ["winter", "cold snow"])
        self.assertEqual(self.records()["a1"]["text"], RECORDS["a1"][0])

    def test_clear_removes_them(self):
        self.seed()
        code, out = run("memories", "cues", "--config", self.config(), "private", "a1", "--clear")
        self.assertEqual((code, out), (0, "现在有 0 条线索\n"))
        self.assertNotIn("cues", self.records()["a1"])

    def test_one_of_set_and_clear_is_needed(self):
        self.seed()
        with self.assertRaises(SystemExit):
            run("memories", "cues", "--config", self.config(), "private", "a1")
        with self.assertRaises(SystemExit):
            run("memories", "cues", "--config", self.config(), "private", "a1", "--set", "x", "--clear")

    def test_refused_cues_change_nothing_and_are_not_echoed(self):
        self.seed()
        for cues in (["x" * 61], ["a"] * 7 + ["b"], ["  "], ["two\nlines"]):
            with self.subTest(cues=cues):
                code, out = run("memories", "cues", "--config", self.config(), "private", "a1", "--set", *cues)
                self.assertEqual(code, 1)
                self.assertTrue(out.startswith("错误："))
                self.assertNotIn("xxxx", out)
        self.assertEqual(self.records()["a1"]["cues"], ["home city", "where I live"])

    def test_no_such_memory_or_store(self):
        self.seed()
        code, out = run("memories", "cues", "--config", self.config(), "private", "nope", "--set", "x")
        self.assertEqual(code, 1)
        self.assertIn("错误：存储 private 里没有这个记忆：nope", out)
        code, out = run("memories", "cues", "--config", self.config(), "nothing", "a1", "--set", "x")
        self.assertEqual(code, 1)
        self.assertIn("错误：没有这个存储：nothing", out)

    def test_a_store_that_cannot_take_cues_is_refused_with_the_reason(self):
        self.seed()
        code, out = run("memories", "cues", "--config", self.config(self.second_store("NoCues")), "second", "x",
                        "--set", "y")
        self.assertEqual(code, 1)
        self.assertIn("错误：存储 second 不能改线索：不记录线索", out)

    def test_a_read_only_store_is_refused(self):
        self.seed()
        path = self.config('writable = false')
        code, out = run("memories", "cues", "--config", path, "private", "a1", "--set", "y")
        self.assertEqual(code, 1)
        self.assertIn("不能改线索：只读", out)
        self.assertEqual(self.records()["a1"]["cues"], ["home city", "where I live"])


class DeleteTests(Case):
    def test_without_yes_nothing_is_deleted_and_the_exit_code_is_1(self):
        self.seed()
        code, out = run("memories", "delete", "--config", self.config(), "private", "a1", "b1", "nope")
        self.assertEqual(code, 1)
        self.assertIn("2", out)
        self.assertIn("什么都没有删", out)
        self.assertEqual(set(self.records()), set(RECORDS))

    def test_with_yes_the_named_memories_go_and_the_report_counts(self):
        self.seed()
        code, out = run("memories", "delete", "--config", self.config(), "private", "a1", "b1", "--yes")
        self.assertEqual((code, out), (0, "已删除 2 条，没找到 0 条\n"))
        self.assertEqual(set(self.records()), {"b2", "c1", "d1"})

    def test_a_ref_that_is_not_there_gives_exit_1_and_the_rest_are_still_deleted(self):
        self.seed()
        code, out = run("memories", "delete", "--config", self.config(), "private", "a1", "nope", "--yes")
        self.assertEqual(code, 1)
        self.assertIn("已删除 1 条，没找到 1 条", out)
        self.assertIn("没找到：nope", out)
        self.assertNotIn("a1 ", out.replace("已删除", ""))
        self.assertNotIn("a1", self.records())

    def test_the_output_has_no_memory_text(self):
        self.seed()
        _, out = run("memories", "delete", "--config", self.config(), "private", "a1", "--yes")
        for memory, *_ in RECORDS.values():
            self.assertNotIn(memory, out)

    def test_a_store_without_delete_is_refused(self):
        code, out = run("memories", "delete", "--config", self.config(self.second_store("NoDelete")), "second", "x",
                        "--yes")
        self.assertEqual(code, 1)
        self.assertIn("错误：存储 second 不能删除", out)

    def test_a_read_only_store_is_refused_and_nothing_is_deleted(self):
        self.seed()
        code, out = run("memories", "delete", "--config", self.config('writable = false'), "private", "a1", "--yes")
        self.assertEqual(code, 1)
        self.assertEqual(set(self.records()), set(RECORDS))
        self.assertTrue(out.startswith("错误："))

    def test_a_store_that_forgetting_manages_archives_first_and_forget_restore_brings_it_back(self):
        self.seed()
        path = self.config(forgetting=True)
        code, out = run("memories", "delete", "--config", path, "private", "a1", "--yes")
        self.assertEqual((code, out.splitlines()[0]), (0, "已删除 1 条，没找到 0 条"))
        self.assertNotIn("a1", self.records())
        archive = Archive(str(self.dir / "archive.db"))
        try:
            archived = archive.get("private", "a1")
            self.assertEqual((archived.text, archived.date, archived.fields),
                             (RECORDS["a1"][0], "2025-05-05", {"kind": "identity", "audience": "owner"}))
        finally:
            archive.close()
        code, out = run("forget", "restore", "--config", path, "private", "a1")
        self.assertEqual(code, 0)
        restored = self.records()["a1"]
        self.assertEqual((restored["text"], restored["date"]), (RECORDS["a1"][0], "2025-05-05"))
        self.assertEqual(restored["fields"]["kind"], "identity")

    def test_a_store_forgetting_does_not_manage_is_deleted_without_an_archive(self):
        self.seed()
        self.seed("second.db", SECOND)
        path = self.config(self.second_store(), forgetting=True)
        code, _ = run("memories", "delete", "--config", path, "second", "z1", "--yes")
        self.assertEqual(code, 0)
        self.assertEqual(self.records("second.db"), {})
        archive = Archive(str(self.dir / "archive.db"))
        try:
            self.assertEqual(archive.count(), 0)
        finally:
            archive.close()

    def test_a_managed_store_that_cannot_be_archived_is_refused(self):
        self.seed()
        path = self.config(forgetting=True)
        with mock.patch.object(cli, "supports", lambda store: False):
            code, out = run("memories", "delete", "--config", path, "private", "a1", "--yes")
        self.assertEqual(code, 1)
        self.assertIn("不能存档", out)
        self.assertIn("a1", self.records())


class CheckTests(Case):
    def identity(self):
        return """
[identity]
type = "table"

[identity.people.amy]
owner = true
accounts = ["qq:10001"]
"""

    def manage_config(self, extra_stores="", write=""):
        path = Path(self.config(extra_stores, client_extra='platforms = ["qq"]\nmanage = true\n%s' % write))
        path.write_text(path.read_text(encoding="utf-8") + self.identity(), encoding="utf-8")
        return str(path)

    def test_the_client_line_says_it_can_manage_and_a_section_lists_the_stores(self):
        self.seed()
        code, out = run("check", "--config", self.manage_config(self.second_store()))
        self.assertEqual(code, 0)
        line = [line for line in out.splitlines() if line.startswith("  owner:")][0]
        self.assertIn("可以管理记忆", line)
        self.assertIn("记忆管理：", out)
        section = out[out.index("记忆管理："):]
        self.assertIn("可以管理的客户端：owner", section)
        self.assertIn("可以管理 private（可以改线索）", section)
        self.assertNotIn("ALPHA", out)

    def test_a_store_that_cannot_be_managed_is_named_with_its_reason(self):
        self.seed()
        path = Path(self.manage_config())
        text = path.read_text(encoding="utf-8").replace('recall = ["private"]', 'recall = ["private", "second"]')
        path.write_text(text + self.second_store("NoRecords"), encoding="utf-8")
        _, out = run("check", "--config", str(path))
        section = out[out.index("记忆管理："):]
        self.assertIn("不能管理 second：不能列出记录", section)

    def test_a_store_that_cannot_change_cues_says_why(self):
        self.seed()
        path = Path(self.manage_config())
        text = path.read_text(encoding="utf-8").replace('recall = ["private"]', 'recall = ["private", "second"]')
        path.write_text(text + self.second_store("NoCues"), encoding="utf-8")
        _, out = run("check", "--config", str(path))
        self.assertIn("second（不能改线索：不记录线索）", out[out.index("记忆管理："):])

    def test_without_a_client_that_manages_there_is_no_section_and_no_phrase(self):
        self.seed()
        code, out = run("check", "--config", self.config())
        self.assertEqual(code, 0)
        self.assertNotIn("记忆管理", out)
        self.assertNotIn("可以管理记忆", out)


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUTF8", "1")
    unittest.main()
