"""The `feiyu-memgate core ...` commands and the core memory section of `check`, on temporary configurations
with sqlite stores and a fake clock (cli.CLOCK, a seam that is not a user option)."""
import calendar
import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from feiyu_memgate import cli, registry
from feiyu_memgate.backends.inmemory import InMemoryBackend
from feiyu_memgate.standing.state import State

NOW = float(calendar.timegm((2026, 11, 28, 12, 0, 0)))
LONG_TEXT = "ADD-ONE " + "很" * 87  # 95 characters

# ref -> (text, date, fields)
WIDE = """
[stores.wide]
type = "sqlite"
path = "%s"
audience = "group"
"""
PLAIN = """
[stores.plain]
type = "tests.test_cli_core:NoFields"
"""


class NoFields(InMemoryBackend):
    """A store that keeps no record fields: it cannot take part in core memory."""
    stores_fields = False


RECORDS = {
    "a1": (LONG_TEXT, "2026-01-01", {"kind": "event"}),
    "a2": ("ADD-TWO 第二件", "2026-02-02", {"kind": "event"}),
    "r1": ("REMOVED-IDENT 被去掉的身份", "2025-03-03", {"kind": "identity"}),
    "i1": ("IDENT-ONE 主人的身份", "2025-05-05", {"kind": "identity"}),
    "x1": ("IDENT-BOB 别人的身份", "2025-06-06", {"kind": "identity", "about": "bob"}),
    "e1": ("PLAIN-EVENT 普通事件", "2026-03-03", {"kind": "event"}),
}


def run(*argv, now=NOW):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch.object(cli, "CLOCK", lambda: now):
        code = cli.main(list(argv))
    return code, out.getvalue()


def toml_path(path):
    return Path(path).as_posix()


class CoreCase(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.dir = Path(self._dir.name)

    def seed(self, name="private.db", records=RECORDS):
        store = registry.create("backend", {"type": "sqlite", "path": str(self.dir / name)})
        try:
            for ref, (text, date, fields) in records.items():
                store.put(text, ref=ref, date=date, fields=fields)
        finally:
            store.close()

    def config(self, standing=True, identity=True, extra_standing="", extra_stores="", client_standing=True):
        text = """
[stores.private]
type = "sqlite"
path = "%s"
%s
[clients.owner]
recall = ["private"]
platforms = ["qq"]
%s
""" % (toml_path(self.dir / "private.db"), extra_stores, "standing = true\nstanding_edit = true" if client_standing
       else "")
        if identity:
            text += """
[identity]
type = "table"

[identity.people.amy]
owner = true
accounts = ["qq:10001"]

[identity.people.bob]
accounts = ["qq:10002"]
"""
        if standing:
            text += """
[standing]
state = "%s"
%s
""" % (toml_path(self.dir / "standing.db"), extra_standing)
        path = self.dir / "gateway.toml"
        path.write_text(text, encoding="utf-8")
        return str(path)

    def marks(self):
        state = State(str(self.dir / "standing.db"))
        try:
            return [m[:3] for m in state.marks()]
        finally:
            state.close()


class NotConfiguredTests(CoreCase):
    def test_every_subcommand_explains_how_to_enable_and_exits_1(self):
        self.seed()
        path = self.config(standing=False, client_standing=False)
        for argv in (("show",), ("add", "private", "a1"), ("remove", "private", "a1"), ("clear", "private", "a1")):
            with self.subTest(argv=argv):
                code, text = run("core", argv[0], "--config", path, *argv[1:])
                self.assertEqual(code, 1)
                self.assertIn("[standing]", text)
        self.assertFalse((self.dir / "standing.db").exists())

    def test_a_section_without_an_identity_table_says_so(self):
        self.seed()
        code, text = run("core", "show", "--config", self.config(identity=False, client_standing=False))
        self.assertEqual(code, 1)
        self.assertIn("[identity]", text)

    def test_a_broken_config_is_a_config_error(self):
        code, text = run("core", "show", "--config", str(self.dir / "nope.toml"))
        self.assertEqual(code, 1)
        self.assertIn("配置有问题：", text)


class ShowTests(CoreCase):
    def setUp(self):
        super().setUp()
        self.seed()
        self.path = self.config(extra_standing='rule = "identity"')  # picking by rule is off unless asked for

    def mark(self):
        self.assertEqual(run("core", "add", "--config", self.path, "private", "a1", "a2")[0], 0)
        self.assertEqual(run("core", "remove", "--config", self.path, "private", "r1")[0], 0)

    def test_show_lists_added_then_identity_and_names_the_removed(self):
        self.mark()
        code, text = run("core", "show", "--config", self.path)
        self.assertEqual(code, 0)
        lines = text.splitlines()
        rows = [line for line in lines if line.startswith("  private ")]
        self.assertEqual([r.split()[1:4] for r in rows[:3]],
                         [["a1", "2026-01-01", "added"], ["a2", "2026-02-02", "added"],
                          ["i1", "2025-05-05", "identity"]])
        self.assertIn("amy", text)
        self.assertIn("2026-11-28", text)
        self.assertIn("ADD-TWO 第二件", rows[1])
        # the removed identity record and someone else's are not among the chosen
        self.assertNotIn("IDENT-BOB", text)
        self.assertNotIn("PLAIN-EVENT", text)
        self.assertNotIn("REMOVED-IDENT", text)
        removed = [line for line in lines if line.strip() == "private r1"]
        self.assertEqual(len(removed), 1)

    def test_the_text_is_cut_to_sixty_characters(self):
        self.mark()
        _, text = run("core", "show", "--config", self.path)
        row = next(line for line in text.splitlines() if line.startswith("  private a1 "))
        shown = LONG_TEXT[:60]
        self.assertTrue(row.endswith(shown), row)
        self.assertNotIn(LONG_TEXT[:61], row)

    def test_the_total_and_the_budget_are_shown(self):
        self.mark()
        _, text = run("core", "show", "--config", self.path)
        total = len(LONG_TEXT) + len(RECORDS["a2"][0]) + len(RECORDS["i1"][0])
        self.assertIn("合计 %d 字，预算 800 字" % total, text)

    def test_without_marks_only_the_identity_record_of_the_owner_is_chosen(self):
        code, text = run("core", "show", "--config", self.path)
        self.assertEqual(code, 0)
        rows = [line for line in text.splitlines() if line.startswith("  private ")]
        self.assertEqual([r.split()[1] for r in rows], ["r1", "i1"])  # by date; r1 until it is removed

    def test_show_says_which_rule_is_set(self):
        _, text = run("core", "show", "--config", self.path)
        self.assertIn("挑选规则：identity", text)
        _, text = run("core", "show", "--config", self.config())
        self.assertIn("挑选规则：none", text)

    def test_with_the_rule_off_show_has_only_what_the_owner_added(self):
        plain = self.config()  # no rule setting: "none"
        self.assertEqual(run("core", "add", "--config", plain, "private", "a2")[0], 0)
        code, text = run("core", "show", "--config", plain)
        self.assertEqual(code, 0)
        rows = [line for line in text.splitlines() if line.startswith("  private ")]
        self.assertEqual([r.split()[1:4] for r in rows], [["a2", "2026-02-02", "added"]])
        self.assertNotIn("IDENT-ONE", text)

    def test_added_ones_that_do_not_fit_are_listed_apart(self):
        path = self.config(extra_standing="budget_chars = 100")
        run("core", "add", "--config", path, "private", "a1", "a2")
        code, text = run("core", "show", "--config", path)
        self.assertEqual(code, 0)
        head, found, tail = text.partition("放不下")
        self.assertTrue(found)
        self.assertIn(" a1 ", head)  # 95 characters fit the budget of 100
        self.assertNotIn(" a2 ", head)  # 11 more do not
        self.assertIn(" a2 ", tail)
        self.assertIn("合计 95 字，预算 100 字", text)

    def test_show_changes_nothing(self):
        self.mark()
        before = self.marks()
        run("core", "show", "--config", self.path)
        self.assertEqual(self.marks(), before)

    def test_stores_that_cannot_take_part_are_named_with_the_reason(self):
        self.seed("wide.db")
        path = self.config(extra_stores=WIDE % toml_path(self.dir / "wide.db") + PLAIN)
        code, out = run("core", "show", "--config", path)
        self.assertEqual(code, 0)
        self.assertIn("wide：不是主人级", out)
        self.assertIn("plain：不记录字段", out)
        self.assertEqual(len([line for line in out.splitlines() if line.startswith("  wide ")]), 0)


class EditTests(CoreCase):
    def setUp(self):
        super().setUp()
        self.seed()
        self.path = self.config()

    def test_add_remove_and_clear_write_marks_and_say_how_many_changed(self):
        code, text = run("core", "add", "--config", self.path, "private", "a1", "a2")
        self.assertEqual((code, "2" in text), (0, True))
        self.assertEqual(self.marks(), [("private", "a1", "add"), ("private", "a2", "add")])
        code, text = run("core", "add", "--config", self.path, "private", "a1")
        self.assertEqual((code, "0" in text), (0, True))
        code, text = run("core", "remove", "--config", self.path, "private", "a1")
        self.assertEqual(code, 0)
        self.assertEqual(self.marks(), [("private", "a1", "remove"), ("private", "a2", "add")])
        code, text = run("core", "clear", "--config", self.path, "private", "a1", "a2")
        self.assertEqual((code, "2" in text), (0, True))
        self.assertEqual(self.marks(), [])

    def test_an_unknown_ref_exits_1_and_writes_nothing(self):
        code, text = run("core", "add", "--config", self.path, "private", "a1", "nope")
        self.assertEqual(code, 1)
        self.assertIn("nope", text)
        self.assertEqual(self.marks(), [])

    def test_an_unknown_ref_for_remove_exits_1_and_writes_nothing(self):
        code, _ = run("core", "remove", "--config", self.path, "private", "nope")
        self.assertEqual(code, 1)
        self.assertEqual(self.marks(), [])

    def test_a_store_that_is_not_owner_level_exits_1(self):
        self.seed("wide.db")
        path = self.config(extra_stores=WIDE % toml_path(self.dir / "wide.db"))
        code, out = run("core", "add", "--config", path, "wide", "a1")
        self.assertEqual(code, 1)
        self.assertIn("wide", out)
        self.assertEqual(self.marks(), [])

    def test_a_store_that_does_not_exist_exits_1(self):
        code, out = run("core", "add", "--config", self.path, "ghost", "a1")
        self.assertEqual(code, 1)
        self.assertIn("ghost", out)

    def test_a_store_without_fields_exits_1(self):
        path = self.config(extra_stores=PLAIN)
        code, out = run("core", "add", "--config", path, "plain", "a1")
        self.assertEqual(code, 1)
        self.assertIn("plain", out)
        self.assertEqual(self.marks(), [])

    def test_clear_works_for_a_mark_whose_memory_is_gone(self):
        run("core", "add", "--config", self.path, "private", "a1")
        store = registry.create("backend", {"type": "sqlite", "path": str(self.dir / "private.db")})
        store.delete("a1")
        store.close()
        code, _ = run("core", "clear", "--config", self.path, "private", "a1")
        self.assertEqual((code, self.marks()), (0, []))
        code, _ = run("core", "clear", "--config", self.path, "private", "a1")
        self.assertEqual(code, 1)  # no mark and no memory: nothing to clear

    def test_output_never_holds_memory_text_except_show(self):
        for argv in (("add", "private", "a1"), ("remove", "private", "a2"), ("clear", "private", "a2")):
            _, text = run("core", argv[0], "--config", self.path, *argv[1:])
            self.assertNotIn("ADD-", text)

    def test_the_command_works_while_a_gateway_holds_the_file(self):
        from feiyu_memgate import config
        gateway = config.build_gateway(config.load(self.path), log=lambda line: None, wall=lambda: NOW)
        try:
            code, _ = run("core", "add", "--config", self.path, "private", "a2")
            self.assertEqual(code, 0)
            self.assertEqual(gateway.standing.state.marks_gen(), 1)
        finally:
            gateway.close()


class CheckTests(CoreCase):
    def test_check_has_no_core_section_without_it(self):
        self.seed()
        code, text = run("check", "--config", self.config(standing=False, client_standing=False))
        self.assertEqual(code, 0)
        self.assertNotIn("核心记忆", text)

    def test_check_names_the_clients_and_the_stores(self):
        self.seed()
        code, out = run("check", "--config", self.config(extra_stores=PLAIN))
        self.assertEqual(code, 0)
        section = out[out.index("核心记忆"):]
        self.assertIn("owner", section)
        self.assertIn("private", section)
        self.assertIn("plain：不记录字段", section)
        self.assertIn("可以取", section)
        self.assertIn("可以改", section)
        self.assertNotIn("ADD-", out)

    def test_check_says_which_rule_is_set(self):
        self.seed()
        _, out = run("check", "--config", self.config())
        self.assertIn("挑选规则：none", out[out.index("核心记忆"):])
        _, out = run("check", "--config", self.config(extra_standing='rule = "identity"'))
        self.assertIn("挑选规则：identity", out[out.index("核心记忆"):])

    def test_check_with_a_section_but_no_client_using_it(self):
        self.seed()
        code, out = run("check", "--config", self.config(client_standing=False))
        self.assertEqual(code, 0)
        self.assertIn("核心记忆", out)


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUTF8", "1")
    unittest.main()
