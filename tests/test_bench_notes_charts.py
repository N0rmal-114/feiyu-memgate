"""The charts of the design notes: every chart in both languages and both themes, from the real notes.json and from a
small hand-made input, and a guard that every figure in notes.json occurs in the document it is copied from."""
import copy
import decimal
import importlib.util
import json
import os
import re
import tempfile
import unittest
import xml.etree.ElementTree as ET

_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
_spec = importlib.util.spec_from_file_location("bench_notes_charts", os.path.join(_ROOT, "bench", "notes_charts.py"))
notes_charts = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(notes_charts)

NOTES_PATH = os.path.join(_ROOT, "bench", "results", "notes.json")
BANNED = re.compile(r"\bnan\b|\bNone\b|\binf\b")
SECTIONS = ("linked", "limit", "noise", "replies", "budget")


def _read_notes(**kwargs):
    with open(NOTES_PATH, encoding="utf-8") as f:
        return json.load(f, **kwargs)


def small_notes():
    """The same shapes as notes.json with made-up numbers: two stores, two splits, one row per kind."""
    def row(base):
        return {"direct": base, "chain": base + 1.0, "related": base + 2.0, "items": 2.5 + base / 100,
                "follow_up": base + 3.0, "quiet": base + 4.0}
    stores = {s: {sp: {"off": row(10.0 + i), "on": row(20.0 + i)} for i, sp in enumerate(("dev", "heldout"))}
              for s in ("hybrid", "embedding")}
    stores["embedding"]["dev"]["on"]["quiet"] = stores["embedding"]["dev"]["off"]["quiet"]   # an equal pair
    series = {s: {"dev": {"limits": [1, 2, 3, 4], "direct": [50.0, 52.0, 55.0, 55.0], "unrelated": [1.0, 1.5, 2.0, 2.5]},
                  "heldout": {"limits": [1, 3], "direct": [51.0, 56.0], "unrelated": [1.1, 2.1]}}
              for s in ("hybrid", "embedding")}
    pair = {"dev": {"before": 40.0, "after": 20.0}, "heldout": {"before": 30.0, "after": 10.0}}
    rows = [{"id": name, "identical": 10, "judged": 30, "wins": 15, "losses": 10, "ties": 5, "p_turn": 0.2,
             "judged_sessions": 5, "sessions_for": 2, "sessions_against": 2, "sessions_tied": 1, "p_session": 0.5}
            for name in ("after", "recent", "cap3", "strict")]
    return {
        "note": "made up",
        "linked": {"source": "x.md", "date": "2000-01-01", "limit": 5, "stores": stores},
        "limit": {"source": "x.md", "date": "2000-01-01", "default": 3, "series": series},
        "noise": {"source": "x.md", "date": "2000-01-01",
                  "strict": {"rows": [{"id": i, **copy.deepcopy(pair)}
                                      for i in ("assoc_unrelated", "quiet_unrelated", "assoc_related")]},
                  "picks": {"related_share": copy.deepcopy(pair),
                            "items": {"dev": {"before": 4.0, "after": 2.0}, "heldout": {"before": 4.5, "after": 2.5}}}},
        "replies": {"source": "x.md", "date": "2000-01-01", "turns": 40, "sessions": 8, "rows": rows},
        "budget": {"source": "x.md", "date": "2000-01-01", "limit": 8, "budgets": [1, 2, 4, 8],
                   "sets": [{"id": "beam", "chars": [10, 20, 40, 80], "questions": [60.0, 62.0, 65.0, 65.0],
                             "share": [20.0, 18.0, 16.0, 14.0]},
                            {"id": "longmemeval", "chars": [11, 21, 41, 81], "questions": [70.0, 72.0, 75.0, 75.0],
                             "share": [30.0, 28.0, 26.0, 24.0]}]},
    }


def _well_formed(case, svg):
    root = ET.fromstring(svg)
    case.assertEqual(root.get("width"), "1000")
    case.assertEqual(root.get("viewBox").split()[2], "1000")
    case.assertIsNone(BANNED.search(svg), BANNED.search(svg))
    return root


class NotesChartsOnRealNotes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.notes = _read_notes()

    def test_every_chart_is_well_formed_in_both_languages_and_themes(self):
        for name in notes_charts.CHARTS:
            for lang in notes_charts.LANGS:
                for theme in notes_charts.THEMES:
                    with self.subTest(chart=name, lang=lang, theme=theme):
                        _well_formed(self, notes_charts.render_chart(name, self.notes, theme, lang))

    def test_the_charts_print_the_figures_of_the_notes(self):
        expect = {"linked": ("46.5 → 55.6", "每句交出 2.79 → 3.62 条", "items per remark 3.73 → 4.29"),
                  "limit": ("63.9", "4.02", "default"),
                  "noise": ("36.5% → 12.7%", "每句闲聊交出 4.29 → 1.66 条", "35.3% → 79.9%"),
                  "replies": ("p（轮）= 0.11", "p（会话）= 0.58", "p (turns) = 1.00"),
                  "budget": ("1242 字/题", "88.2%", "9173 chars")}
        for name, texts in expect.items():
            svg = {lang: notes_charts.render_chart(name, self.notes, "light", lang) for lang in notes_charts.LANGS}
            for text in texts:
                with self.subTest(chart=name, text=text):
                    self.assertTrue(text in svg["zh"] or text in svg["en"], text)

    def test_every_chart_carries_its_source_and_the_data_note_of_the_chat_charts(self):
        for name in SECTIONS:
            for lang, note in (("zh", "题目由语言模型编写，另做过一遍复核"),
                               ("en", "reviewed in a separate pass")):
                svg = notes_charts.render_chart(name, self.notes, "light", lang)
                with self.subTest(chart=name, lang=lang):
                    self.assertIn(self.notes[name]["source"], svg)
                    self.assertIn(self.notes[name]["date"], svg)
                    self.assertEqual(note in svg, name != "budget")

    def test_the_two_stores_wear_the_arm_slots_in_a_fixed_order(self):
        svg = notes_charts.render_chart("limit", self.notes, "light", "zh")
        arm = notes_charts.PALETTE["light"]["arm"]
        self.assertIn(arm[notes_charts.HYBRID], svg)
        self.assertIn(arm[notes_charts.EMBEDDING], svg)
        self.assertEqual((notes_charts.HYBRID, notes_charts.EMBEDDING), (0, 1))

    def test_the_counts_of_the_reply_table_add_up(self):
        replies = self.notes["replies"]
        for row in replies["rows"]:
            with self.subTest(row=row["id"]):
                self.assertEqual(row["wins"] + row["losses"] + row["ties"], row["judged"])
                self.assertEqual(row["judged"] + row["identical"], replies["turns"])
                self.assertEqual(row["sessions_for"] + row["sessions_against"] + row["sessions_tied"],
                                 row["judged_sessions"])
                self.assertLessEqual(row["judged_sessions"], replies["sessions"])


class NotesChartsOnSmallInput(unittest.TestCase):
    def test_every_chart_builds_from_a_small_input(self):
        notes = small_notes()
        for name in notes_charts.CHARTS:
            for lang in notes_charts.LANGS:
                for theme in notes_charts.THEMES:
                    with self.subTest(chart=name, lang=lang, theme=theme):
                        _well_formed(self, notes_charts.render_chart(name, notes, theme, lang))

    def test_render_all_writes_the_expected_files(self):
        with tempfile.TemporaryDirectory() as out:
            paths = notes_charts.render_all(small_notes(), out)
            expected = sorted("note-%s.%s.%s.svg" % (n, lang, theme) for n in SECTIONS
                              for lang in ("zh", "en") for theme in ("light", "dark"))
            self.assertEqual(len(paths), 20)
            self.assertEqual(sorted(os.listdir(out)), expected)
            for path in paths:
                with open(path, encoding="utf-8") as f:
                    ET.fromstring(f.read())

    def test_equal_before_and_after_draw_one_filled_dot_and_one_value(self):
        notes = small_notes()
        notes["noise"]["strict"]["rows"][0]["dev"] = {"before": 40.0, "after": 40.0}
        svg = notes_charts.render_chart("noise", notes, "light", "zh")
        self.assertIn(">40.0%<", svg)
        self.assertNotIn("40.0% → 40.0%", svg)


class WrapAndLabels(unittest.TestCase):
    def test_wrap_keeps_latin_words_whole_and_punctuation_off_the_line_start(self):
        text = "存储是 embedding，档位 broad，limit 8；这两套英文题库把助手的长篇回话也算作记忆。" * 3
        lines = notes_charts.wrap(text, 11, 200)
        self.assertGreater(len(lines), 1)
        self.assertEqual("".join(lines).replace(" ", ""), text.replace(" ", ""))
        for line in lines:
            self.assertNotIn(line[0], "。，、；：！？）")
        for word in ("embedding", "broad", "limit"):
            self.assertEqual(sum(line.count(word) for line in lines), 3)

    def test_value_labels_do_not_overlap_each_other_or_a_marker(self):
        points = [(100.0, 100.0, "60.4", None), (100.0, 108.0, "61.8", None), (160.0, 100.0, "66.7", None),
                  (160.0, 104.0, "67.4", None)]
        placed = notes_charts.place_values(points, [], (0.0, 0.0, 400.0, 300.0))
        boxes = [box for box, _ in placed]
        for i, a in enumerate(boxes):
            for b in boxes[i + 1:]:
                self.assertEqual(notes_charts._overlap(a, b), 0.0)
            for x, y, _, _ in points:
                self.assertEqual(notes_charts._overlap(a, (x - 5, y - 5, x + 5, y + 5)), 0.0)


class Transcription(unittest.TestCase):
    """Every figure of notes.json, printed as the source document prints it, occurs in that document."""

    @staticmethod
    def _figures(node, path=""):
        if isinstance(node, bool):
            return
        if isinstance(node, (int, decimal.Decimal)):
            yield path, str(node)
        elif isinstance(node, dict):
            for key, value in node.items():
                yield from Transcription._figures(value, path + "/" + key)
        elif isinstance(node, list):
            for i, value in enumerate(node):
                yield from Transcription._figures(value, "%s[%d]" % (path, i))

    def test_every_figure_occurs_in_the_source_document(self):
        notes = _read_notes(parse_float=decimal.Decimal)
        self.assertEqual([k for k in notes if k != "note"], list(SECTIONS))
        for name in SECTIONS:
            section = notes[name]
            with open(os.path.join(_ROOT, *section["source"].split("/")), encoding="utf-8") as f:
                text = f.read()
            figures = list(self._figures({k: v for k, v in section.items() if k not in ("source", "date")}))
            self.assertGreater(len(figures), 10)
            for path, printed in figures:
                with self.subTest(section=name, figure=path, printed=printed):
                    found = re.search(r"(?<![\d.])%s(?!\d|\.\d)" % re.escape(printed), text)
                    self.assertIsNotNone(found, "%s is not printed in %s" % (printed, section["source"]))

    def test_the_dates_are_the_dates_of_the_documents(self):
        notes = _read_notes()
        for name in SECTIONS:
            with self.subTest(section=name):
                self.assertTrue(os.path.isfile(os.path.join(_ROOT, *notes[name]["source"].split("/"))))
                base = os.path.basename(notes[name]["source"])
                self.assertEqual(notes[name]["date"], base[:10] if re.match(r"\d{4}-\d\d-\d\d-", base) else "2026-11-24")


if __name__ == "__main__":
    unittest.main()
