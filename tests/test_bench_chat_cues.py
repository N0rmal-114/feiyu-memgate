"""bench/chat/run.py: --cues, --cue-margin, --min-score and --ratio.

They are written with the memories, handed to the store and the stages, recorded in the settings, and
invisible when not given. The runner itself is covered by test_bench_chat.py (same fixture world).
"""
import contextlib
import io
import json
import os
import tempfile
import unittest

from tests.test_backend_embedding import FakeEmbeddingServer
from tests.test_bench_chat import FIXTURES, run


class RunnerCuesTest(unittest.TestCase):
    WORLD = "fixture-demo"
    CUES = {"m001": ["天气很热", "夏天到了"], "m002": ["想吃点凉的"], "m004": []}
    MORE = {"m001": ["热得受不了"], "m003": ["喝点什么好"]}
    DEFAULT_KEYS = {"profile", "limit", "query", "short", "context_chars", "remark_profile", "linked", "links",
                    "link_top", "link_max", "link_min_kw", "link_min_vec", "ranks"}

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(FIXTURES, "fixture-world.json"), encoding="utf-8") as handle:
            cls.world = json.load(handle)

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)

    def folder(self, name, rows, world=None):
        path = os.path.join(self._tmp.name, name)
        os.makedirs(path, exist_ok=True)
        with open(os.path.join(path, (world or self.WORLD) + ".json"), "w", encoding="utf-8") as handle:
            json.dump(rows, handle, ensure_ascii=False)
        return path

    def go(self, backend="sqlite", url=None, model="fake-model", **settings):
        return run.run_split(FIXTURES, backend, url or run.DEFAULT_URL, model, [run.merged_settings(settings)])[0]

    def stored(self, **kwargs):
        """{memory id: record} of the fixture world written by a Session with these cue arguments."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            session = run.Session(self.world, "sqlite", run.DEFAULT_URL, run.DEFAULT_MODEL, directory, **kwargs)
            try:
                session.client("broad", 5)
                store = session.store()
                return {session.refs[r["ref"]]: r for r in store.records()}
            finally:
                session.close()

    def test_without_them_nothing_changes_in_the_settings_or_the_record(self):
        self.assertEqual(set(run.DEFAULTS), self.DEFAULT_KEYS)
        self.assertEqual(set(run.merged_settings({})), self.DEFAULT_KEYS)
        self.assertEqual(set(run.merged_settings({"cues": None, "cue_margin": None, "min_score": None,
                                                  "ratio": None})), self.DEFAULT_KEYS)
        document = run.result_document(self.go(), FIXTURES, "sqlite", run.DEFAULT_URL, run.DEFAULT_MODEL)
        self.assertEqual(set(document["settings"]), self.DEFAULT_KEYS | {"backend", "split"})
        self.assertTrue(all("cues" not in r for r in self.stored().values()))

    def test_the_memories_are_written_with_the_cues_of_every_folder_in_order(self):
        first, second = self.folder("one", self.CUES), self.folder("two", self.MORE)
        rows = self.stored(cues=[first, second])
        self.assertEqual(rows["m001"]["cues"], ["天气很热", "夏天到了", "热得受不了"])
        self.assertEqual(rows["m002"]["cues"], ["想吃点凉的"])
        self.assertEqual(rows["m003"]["cues"], ["喝点什么好"])
        self.assertNotIn("cues", rows["m004"])  # an empty list is no cues
        self.assertNotIn("cues", rows["m005"])
        self.assertEqual(self.stored(cues=[first])["m001"]["cues"], ["天气很热", "夏天到了"])

    def test_more_than_six_cues_stop_the_run_naming_the_world(self):
        many = self.folder("many", {"m001": ["一", "二", "三", "四"]})
        more = self.folder("more", {"m001": ["五", "六", "七"]})
        with self.assertRaises(run.RunError) as caught:
            self.go(cues=[many, more])
        self.assertIn(self.WORLD, str(caught.exception))
        self.assertIn("m001", str(caught.exception))
        six = self.folder("six", {"m001": ["五", "六"]})
        self.go(cues=[many, six])  # exactly six is fine

    def test_a_missing_file_or_an_unknown_memory_stops_the_run_naming_the_world(self):
        other = self.folder("other", self.CUES, world="some-other-world")
        with self.assertRaises(run.RunError) as caught:
            self.go(cues=[other])
        self.assertIn(self.WORLD, str(caught.exception))
        unknown = self.folder("unknown", {"m999": ["x"]})
        with self.assertRaises(run.RunError) as caught:
            self.go(cues=[unknown])
        self.assertIn(self.WORLD, str(caught.exception))
        self.assertIn("m999", str(caught.exception))

    def test_a_cue_folder_that_is_not_a_folder_is_refused_before_anything_runs(self):
        with self.assertRaises(SystemExit):
            self.go(cues=[os.path.join(self._tmp.name, "nowhere")])
        with self.assertRaises(SystemExit):
            self.go(cues=[])
        with self.assertRaises(SystemExit):
            self.go(cues="folder")

    def test_the_settings_record_all_four_only_when_given(self):
        folder = self.folder("one", self.CUES)
        result = self.go(cues=[folder], cue_margin=0.1, min_score=0.2, ratio=0.5)
        document = run.result_document(result, FIXTURES, "sqlite", run.DEFAULT_URL, run.DEFAULT_MODEL)
        self.assertEqual(document["settings"]["cues"], ["one"])
        self.assertEqual((document["settings"]["cue_margin"], document["settings"]["min_score"],
                          document["settings"]["ratio"]), (0.1, 0.2, 0.5))
        only = run.result_document(self.go(ratio=0.5), FIXTURES, "sqlite", run.DEFAULT_URL, run.DEFAULT_MODEL)
        self.assertEqual(set(only["settings"]) - self.DEFAULT_KEYS - {"backend", "split"}, {"ratio"})

    def test_the_command_line_takes_all_four(self):
        first, second = self.folder("one", self.CUES), self.folder("two", self.MORE)
        out = os.path.join(self._tmp.name, "out.json")
        with contextlib.redirect_stdout(io.StringIO()):
            code = run.main(["--split", FIXTURES, "--backend", "sqlite", "--cues", first, "--cues", second,
                             "--cue-margin", "0.1", "--min-score", "0.2", "--ratio", "0.5", "--out", out])
        self.assertEqual(code, 0)
        with open(out, encoding="utf-8") as handle:
            settings = json.load(handle)["settings"]
        self.assertEqual((settings["cues"], settings["cue_margin"], settings["min_score"], settings["ratio"]),
                         (["one", "two"], 0.1, 0.2, 0.5))
        plain = os.path.join(self._tmp.name, "plain.json")
        with contextlib.redirect_stdout(io.StringIO()):
            run.main(["--split", FIXTURES, "--backend", "sqlite", "--out", plain])
        with open(plain, encoding="utf-8") as handle:
            self.assertEqual(set(json.load(handle)["settings"]), self.DEFAULT_KEYS | {"backend", "split"})

    def test_bad_values_stop_the_run(self):
        for bad in ({"cue_margin": -0.1}, {"cue_margin": 0.6}, {"cue_margin": True}, {"cue_margin": "x"},
                    {"min_score": True}, {"min_score": "x"}, {"ratio": 1.5}, {"ratio": -0.1}, {"ratio": True},
                    {"ratio": "x"}):
            with self.subTest(bad=bad):
                with self.assertRaises(SystemExit):
                    self.go(**bad)

    def test_the_stages_use_the_given_line_and_ratio(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            session = run.Session(self.world, "sqlite", run.DEFAULT_URL, run.DEFAULT_MODEL, directory)
            try:
                plain = session.client("broad", 5)
                tuned = session.client("broad", 5, "on", 0.77, 0.66)
                half = session.client("broad", 5, "off", None, 0.4)
                self.assertIsNot(plain, tuned)
                self.assertIs(session.client("broad", 5, "on", 0.77, 0.66), tuned)

                def stage(client, name):
                    return [s for s in client.gateway.stages if s.name == name][0]
                self.assertEqual((stage(plain, "min_score").value, stage(plain, "relative_score").ratio), (None, None))
                self.assertEqual((stage(tuned, "min_score").value, stage(tuned, "relative_score").ratio), (0.77, 0.66))
                self.assertEqual((stage(half, "min_score").value, stage(half, "relative_score").ratio), (None, 0.4))
                self.assertNotIn("linked", [s.name for s in half.gateway.stages])
                self.assertIn("linked", [s.name for s in tuned.gateway.stages])
                self.assertEqual(stage(tuned, "min_score").profile, "broad")
            finally:
                session.close()

    def test_a_line_nothing_reaches_delivers_nothing(self):
        self.assertTrue(any(r["delivered"] for r in self.go()["cases"]))
        self.assertTrue(all(not r["delivered"] for r in self.go(min_score=1.5)["cases"]))

    def test_the_settings_of_one_run_must_agree_on_the_cues_and_the_margin(self):
        folder = self.folder("one", self.CUES)
        a, b = run.merged_settings({"cues": [folder]}), run.merged_settings({})
        with self.assertRaises(SystemExit):
            run.run_split(FIXTURES, "sqlite", run.DEFAULT_URL, run.DEFAULT_MODEL, [a, b])
        c = run.merged_settings({"cues": [folder], "min_score": 0.3})  # the lines may differ
        self.assertEqual(len(run.run_split(FIXTURES, "sqlite", run.DEFAULT_URL, run.DEFAULT_MODEL, [a, c])), 2)


class RunnerKeywordCuesTest(unittest.TestCase):
    """--keyword-cue-margin, --keyword-cues and --vector-cues: store options, recorded only when given."""

    DEFAULT_KEYS = RunnerCuesTest.DEFAULT_KEYS
    NAMES = ("keyword_cue_margin", "keyword_cues", "vector_cues")

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        with open(os.path.join(FIXTURES, "fixture-world.json"), encoding="utf-8") as handle:
            self.world = json.load(handle)

    def spec(self, backend, **kwargs):
        return run.store_spec(backend, self._tmp.name, run.DEFAULT_URL, run.DEFAULT_MODEL, **kwargs)

    def test_without_them_the_spec_and_the_settings_are_what_they_were(self):
        self.assertEqual(self.spec("sqlite"), {"type": "sqlite", "path": os.path.join(self._tmp.name, "keyword.db")})
        for backend in ("embedding", "hybrid"):
            text = json.dumps(self.spec(backend))
            self.assertNotIn("use_cues", text)
            self.assertNotIn("cue_margin", text)
        self.assertEqual(set(run.merged_settings({})), self.DEFAULT_KEYS)
        self.assertEqual(set(run.merged_settings({name: None for name in self.NAMES})), self.DEFAULT_KEYS)

    def test_the_keyword_options_reach_the_sqlite_store_and_the_keyword_child(self):
        sqlite_spec = self.spec("sqlite", keyword_cue_margin=0.2, keyword_cues="off", vector_cues="off")
        self.assertEqual(sqlite_spec["cue_margin"], 0.2)
        self.assertIs(sqlite_spec["use_cues"], False)
        hybrid = self.spec("hybrid", keyword_cue_margin=0.2, keyword_cues="off", vector_cues="on")
        keyword, vector = hybrid["children"]
        self.assertEqual((keyword["cue_margin"], keyword["use_cues"]), (0.2, False))
        self.assertIs(vector["use_cues"], True)
        self.assertNotIn("cue_margin", vector)

    def test_vector_cues_reach_the_embedding_store_and_the_vector_child_only(self):
        embedding = self.spec("embedding", keyword_cue_margin=0.2, keyword_cues="off", vector_cues="off")
        self.assertIs(embedding["use_cues"], False)
        self.assertNotIn("cue_margin", embedding)
        keyword, vector = self.spec("hybrid", vector_cues="off")["children"]
        self.assertIs(vector["use_cues"], False)
        self.assertNotIn("use_cues", keyword)
        self.assertNotIn("cue_margin", keyword)
        self.assertNotIn("use_cues", self.spec("sqlite", vector_cues="off"))

    def test_the_session_opens_the_store_with_them(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            session = run.Session(self.world, "sqlite", run.DEFAULT_URL, run.DEFAULT_MODEL, directory,
                                  keyword_cue_margin=0.25, keyword_cues="off")
            try:
                session.client("broad", 5)
                store = session.store()
                self.assertEqual(store.cue_margin, 0.25)
                self.assertIs(store.use_cues, False)
            finally:
                session.close()

    def test_the_settings_record_them_only_when_given(self):
        result = run.run_split(FIXTURES, "sqlite", run.DEFAULT_URL, run.DEFAULT_MODEL,
                               [run.merged_settings({"keyword_cue_margin": 0.1, "keyword_cues": "off",
                                                     "vector_cues": "on"})])[0]
        settings = run.result_document(result, FIXTURES, "sqlite", run.DEFAULT_URL, run.DEFAULT_MODEL)["settings"]
        self.assertEqual((settings["keyword_cue_margin"], settings["keyword_cues"], settings["vector_cues"]),
                         (0.1, "off", "on"))
        only = run.merged_settings({"keyword_cues": "on"})
        self.assertEqual(set(only) - self.DEFAULT_KEYS, {"keyword_cues"})

    def test_the_command_line_takes_all_three(self):
        out = os.path.join(self._tmp.name, "out.json")
        with contextlib.redirect_stdout(io.StringIO()):
            code = run.main(["--split", FIXTURES, "--backend", "sqlite", "--keyword-cue-margin", "0.1",
                             "--keyword-cues", "off", "--vector-cues", "on", "--out", out])
        self.assertEqual(code, 0)
        with open(out, encoding="utf-8") as handle:
            settings = json.load(handle)["settings"]
        self.assertEqual((settings["keyword_cue_margin"], settings["keyword_cues"], settings["vector_cues"]),
                         (0.1, "off", "on"))

    def test_bad_values_stop_the_run(self):
        for bad in ({"keyword_cue_margin": -0.1}, {"keyword_cue_margin": 0.6}, {"keyword_cue_margin": True},
                    {"keyword_cue_margin": "x"}, {"keyword_cues": "maybe"}, {"keyword_cues": True},
                    {"vector_cues": "maybe"}, {"vector_cues": 1}):
            with self.subTest(bad=bad):
                with self.assertRaises(SystemExit):
                    run.check_settings(run.merged_settings(bad), "sqlite")

    def test_the_settings_of_one_run_must_agree(self):
        a, b = run.merged_settings({"keyword_cues": "off"}), run.merged_settings({})
        with self.assertRaises(SystemExit):
            run.run_split(FIXTURES, "sqlite", run.DEFAULT_URL, run.DEFAULT_MODEL, [a, b])

    def test_switching_the_keyword_cues_off_gives_the_result_of_a_run_without_cues(self):
        folder = os.path.join(self._tmp.name, "cues")
        os.makedirs(folder)
        with open(os.path.join(folder, "fixture-demo.json"), "w", encoding="utf-8") as handle:
            json.dump({"m001": ["天气很热", "夏天到了"]}, handle, ensure_ascii=False)
        plain = run.run_split(FIXTURES, "sqlite", run.DEFAULT_URL, run.DEFAULT_MODEL, [run.merged_settings({})])[0]
        off = run.run_split(FIXTURES, "sqlite", run.DEFAULT_URL, run.DEFAULT_MODEL,
                            [run.merged_settings({"cues": [folder], "keyword_cues": "off"})])[0]
        self.assertEqual(plain["cases"], off["cases"])


class RunnerCuesWithEmbeddingsTest(unittest.TestCase):
    def setUp(self):
        self.server = FakeEmbeddingServer()
        self.addCleanup(self.server.stop)
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        with open(os.path.join(FIXTURES, "fixture-world.json"), encoding="utf-8") as handle:
            self.world = json.load(handle)

    def test_the_margin_reaches_the_embedding_store_and_the_vector_child_of_a_hybrid(self):
        for backend in ("embedding", "hybrid"):
            with self.subTest(backend=backend):
                with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
                    session = run.Session(self.world, backend, self.server.url, "fake-model", directory,
                                          cue_margin=0.2)
                    try:
                        vector = session.spec if backend == "embedding" else session.spec["children"][1]
                        self.assertEqual(vector["cue_margin"], 0.2)
                        if backend == "hybrid":
                            self.assertNotIn("cue_margin", session.spec["children"][0])
                        session.client("broad", 5)
                        store = session.store()
                        embedding = store if backend == "embedding" else store.children[1]
                        self.assertEqual(embedding.cue_margin, 0.2)
                    finally:
                        session.close()

    def test_without_a_margin_the_spec_is_what_it_was(self):
        for backend in ("embedding", "hybrid"):
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
                session = run.Session(self.world, backend, self.server.url, "fake-model", directory)
                vector = session.spec if backend == "embedding" else session.spec["children"][1]
                self.assertNotIn("cue_margin", vector)

    def test_a_run_with_cues_writes_them_with_their_vectors(self):
        folder = os.path.join(self._tmp.name, "cues")
        os.makedirs(folder)
        with open(os.path.join(folder, "fixture-demo.json"), "w", encoding="utf-8") as handle:
            json.dump({"m001": ["天气很热", "夏天到了"]}, handle, ensure_ascii=False)
        result = run.run_split(FIXTURES, "embedding", self.server.url, "fake-model",
                               [run.merged_settings({"cues": [folder], "cue_margin": 0.1})])[0]
        inputs = [t for r in self.server.requests for t in r["body"]["input"]]
        self.assertIn("天气很热", inputs)
        self.assertIn("夏天到了", inputs)
        self.assertEqual(len(result["cases"]), 8)


if __name__ == "__main__":
    unittest.main()
