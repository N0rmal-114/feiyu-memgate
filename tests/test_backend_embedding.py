import hashlib
import http.server
import json
import logging
import math
import os
import socket
import tempfile
import threading
import time
import unittest
from unittest import mock

from feiyu_memgate import registry
from feiyu_memgate.backends import embedding as embedding_module
from feiyu_memgate.backends.embedding import EmbeddingBackend
from feiyu_memgate.errors import BackendError
from feiyu_memgate.model import Hit

# A model without a preset logs one warning (tested below); the other tests use such a model and should not
# print it, so the logger gets a handler of its own.
logging.getLogger("feiyu_memgate.backends.embedding").addHandler(logging.NullHandler())

DIMS = 64
FAKE_KEY = "test-only-fake-key-0001"


def fake_vector(text, dims=DIMS):
    """Deterministic embedding: character unigrams and bigrams hashed into `dims` signed buckets,
    so texts that share wording really are closer (not unit length on purpose)."""
    vec = [0.0] * dims
    grams = list(text) + [text[i:i + 2] for i in range(len(text) - 1)]
    for gram in grams:
        digest = hashlib.md5(gram.encode("utf-8")).digest()
        vec[digest[0] % dims] += 1.0 if digest[1] % 2 else -1.0
    return vec


class _Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *args):
        pass

    def do_POST(self):
        server = self.server
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        with server.lock:
            server.requests.append({"path": self.path, "body": body, "auth": self.headers.get("Authorization")})
        mode = server.mode
        rule = server.refusal
        if rule is not None and any(len(t) > rule[1] for t in body["input"]):
            return self._send(rule[0], rule[2])
        if mode == "slow":
            time.sleep(server.delay)
        if mode == "error":
            return self._send(500, b"{}")
        if mode == "redirect":
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1:1/elsewhere")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if mode == "garbage":
            return self._send(200, b"not json")
        texts = body["input"]
        dims = server.dims
        data = [{"object": "embedding", "index": i, "embedding": fake_vector(t, dims)} for i, t in enumerate(texts)]
        if mode == "short":
            data = data[:-1]
        if mode == "reversed":
            data = data[::-1]
        self._send(200, json.dumps({"object": "list", "data": data}).encode("utf-8"))

    def _send(self, status, payload):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


class _QuietServer(http.server.ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        pass  # a client that gave up (deadline, cancel) is part of the tests, not noise


class FakeEmbeddingServer:
    """A throwaway OpenAI-style embeddings endpoint on 127.0.0.1 (random port)."""

    def __init__(self):
        self._srv = _QuietServer(("127.0.0.1", 0), _Handler)
        self._srv.daemon_threads = True
        self._srv.lock = threading.Lock()
        self._srv.requests = []
        self._srv.mode = "ok"
        self._srv.delay = 0.0
        self._srv.dims = DIMS
        self._srv.refusal = None
        self.url = "http://127.0.0.1:%d/v1" % self._srv.server_address[1]
        self._thread = threading.Thread(target=self._srv.serve_forever, daemon=True)
        self._thread.start()

    @property
    def requests(self):
        with self._srv.lock:
            return list(self._srv.requests)

    def set(self, mode="ok", delay=0.0, dims=DIMS):
        self._srv.mode, self._srv.delay, self._srv.dims = mode, delay, dims

    def refuse(self, status, over, body=b"{}"):
        """Answer `status` (with `body`) to every request that holds an input longer than `over` characters;
        `over=0` refuses everything. `refuse(None, 0)` lifts the rule."""
        self._srv.refusal = None if status is None else (status, over, body)

    def sizes(self):
        """The number of inputs and their lengths of every request received so far, in order."""
        return [[len(t) for t in r["body"]["input"]] for r in self.requests]

    def stop(self):
        self._srv.shutdown()
        self._srv.server_close()


def closed_port_url():
    """A URL nothing listens on."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return "http://127.0.0.1:%d/v1" % port


class FakeCtl:
    def __init__(self):
        self.attached = 0
        self.detached = 0

    def attach(self, sock):
        self.attached += 1

    def detach(self):
        self.detached += 1


class EmbeddingTestBase(unittest.TestCase):
    def setUp(self):
        self.server = FakeEmbeddingServer()
        self.addCleanup(self.server.stop)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = os.path.join(self._tmp.name, "sub", "vec.db")

    def open(self, path=None, **options):
        options.setdefault("url", self.server.url)
        options.setdefault("model", "fake-model")
        be = EmbeddingBackend(path or self.path, **options)
        self.addCleanup(be.close)
        return be


class EmbeddingBackendTest(EmbeddingTestBase):
    def test_put_read_count_delete_items_refs(self):
        be = self.open()
        ref = be.put("I like green tea", date="2025-01-02")
        self.assertEqual(be.count(), 1)
        self.assertEqual(be.read(ref), "I like green tea")
        self.assertEqual(list(be.items()), [(ref, "I like green tea", "2025-01-02")])
        self.assertEqual(list(be.refs()), [(ref, "2025-01-02")])
        self.assertTrue(be.delete(ref))
        self.assertFalse(be.delete(ref))
        self.assertEqual(be.count(), 0)
        self.assertEqual(be.find("green tea", 5), [])
        with self.assertRaises(KeyError):
            be.read(ref)

    def test_parent_directories_created_and_memory_path(self):
        self.open()
        self.assertTrue(os.path.isfile(self.path))
        be = self.open(":memory:")
        be.put("x y z", ref="a")
        self.assertEqual(be.count(), 1)

    def test_put_replaces_an_existing_ref(self):
        be = self.open()
        be.put("old wording about tea", ref="r")
        be.put("new wording about coffee", ref="r")
        self.assertEqual(be.count(), 1)
        self.assertEqual(be.read("r"), "new wording about coffee")
        self.assertEqual(be.find("new wording about coffee", 1)[0].ref, "r")

    def test_find_ranks_related_text_first_and_maps_scores(self):
        be = self.open()
        be.put("我喜欢喝燕麦拿铁咖啡", ref="coffee")
        be.put("周末去游泳馆游泳", ref="swim")
        hits = be.find("我喜欢喝燕麦拿铁咖啡", 5)
        self.assertEqual(hits[0].ref, "coffee")
        self.assertAlmostEqual(hits[0].score, 1.0)  # identical text: cosine 1 is above ceil, clamped
        self.assertTrue(all(0.0 <= h.score <= 1.0 for h in hits))
        self.assertTrue(all(h.text for h in hits))
        near = be.find("喜欢喝燕麦拿铁", 5)
        self.assertEqual(near[0].ref, "coffee")
        self.assertLess(near[0].score, 1.0)

    def test_score_mapping_uses_floor_and_ceil(self):
        be = self.open(floor=0.0, ceil=1.0)
        be.put("tea with milk please", ref="a")
        be.put("tea and honey", ref="b")
        hits = be.find("tea with milk", 5)
        by_ref = {h.ref: h for h in hits}
        if hasattr(Hit, "__dataclass_fields__") and "meta" in Hit.__dataclass_fields__:
            for h in hits:
                self.assertAlmostEqual(h.score, min(1.0, max(0.0, h.meta["cosine"])), places=6)
        self.assertGreater(by_ref["a"].score, by_ref["b"].score)
        # A narrow band: the same cosines map to higher scores, never above 1.
        narrow = self.open(":memory:", floor=0.0, ceil=0.5)
        narrow.put("tea with milk please", ref="a")
        self.assertAlmostEqual(narrow.find("tea with milk", 1)[0].score, 1.0)

    def test_unrelated_memories_below_floor_are_left_out(self):
        be = self.open(floor=0.5, ceil=0.9)
        be.put("aaaaaaaaaaaa", ref="a")
        be.put("zzzzzzzzzzzz", ref="z")
        refs = [h.ref for h in be.find("aaaaaaaaaaaa", 5)]
        self.assertEqual(refs, ["a"])

    def test_default_min_score_and_options_validation(self):
        self.assertEqual(EmbeddingBackend.default_min_score, 0.50)
        self.assertEqual(EmbeddingBackend.default_relative_ratio, 0.85)
        be = self.open()
        self.assertEqual((be.floor, be.ceil), (0.40, 0.80))
        for bad in ({"floor": 0.8, "ceil": 0.3}, {"timeout": 0}, {"model": ""}, {"url": "ftp://x"},
                    {"url": "http:///v1"}, {"key": 5}):
            with self.assertRaises(ValueError, msg=str(bad)):
                self.open(":memory:", **bad)

    def test_vectors_are_normalised_at_write_time(self):
        be = self.open()
        be.put("some text to embed", ref="a")
        be.find("some text", 1)
        vec = be._vectors["a"]
        self.assertAlmostEqual(math.sqrt(sum(x * x for x in vec)), 1.0, places=5)
        self.assertEqual(len(vec), DIMS)

    def test_put_many_batches_requests(self):
        be = self.open(batch=32)
        refs = be.put_many(["memory number %d about topic %d" % (i, i % 7) for i in range(70)])
        self.assertEqual(len(refs), 70)
        self.assertEqual(len(set(refs)), 70)
        self.assertEqual([len(r["body"]["input"]) for r in self.server.requests], [32, 32, 6])
        self.assertEqual(be.count(), 70)

    def test_put_many_item_shapes_and_validation(self):
        be = self.open()
        refs = be.put_many(["plain", ("tuple text", "t1"), {"text": "dict text", "ref": "d1", "date": "2025-02-03"},
                            ("tuple with date", "t2", "2025-04-05")])
        self.assertEqual(refs[1:], ["t1", "d1", "t2"])
        self.assertEqual(dict((r, d) for r, d in be.refs())["d1"], "2025-02-03")
        before = len(self.server.requests)
        with self.assertRaises(ValueError):
            be.put_many(["fine text", "   "])
        self.assertEqual(len(self.server.requests), before)  # rejected before any request
        self.assertEqual(be.put_many([]), [])

    def test_put_many_failure_leaves_store_unchanged(self):
        be = self.open(batch=2)
        self.server.set("error")
        with self.assertRaises(BackendError):
            be.put_many(["one", "two", "three"])
        self.assertEqual(be.count(), 0)

    def test_request_shape_and_key(self):
        be = self.open(key=FAKE_KEY)
        be.put("hello there", ref="a")
        request = self.server.requests[0]
        self.assertEqual(request["path"], "/v1/embeddings")
        self.assertEqual(request["body"], {"model": "fake-model", "input": ["hello there"]})
        self.assertEqual(request["auth"], "Bearer " + FAKE_KEY)
        anon = self.open(":memory:")
        anon.put("hello there", ref="a")
        self.assertIsNone(self.server.requests[-1]["auth"])

    def test_response_in_any_index_order_is_matched_to_inputs(self):
        be = self.open()
        self.server.set("reversed")
        be.put_many(["alpha alpha alpha", "omega omega omega"], )
        self.server.set("ok")
        self.assertEqual(be.find("alpha alpha alpha", 1)[0].text, "alpha alpha alpha")

    def test_query_embedding_is_cached_and_cache_is_bounded(self):
        be = self.open()
        be.put("cached query text", ref="a")
        n = len(self.server.requests)
        be.find("cached query text", 3)
        be.find("cached query text", 3)
        be.find("cached query text", 3)
        self.assertEqual(len(self.server.requests) - n, 1)
        for i in range(300):
            be._query_vector("query %d" % i, 5.0, None)
        self.assertLessEqual(len(be._qcache), 256)

    def test_persistence_across_reopen_does_not_re_embed(self):
        be = self.open()
        be.put("我最喜欢的饮料是乌龙茶", ref="zh", date="2025-03-04")
        be.close()
        n = len(self.server.requests)
        again = self.open()
        hits = again.find("我最喜欢的饮料是乌龙茶", 3)
        self.assertEqual(hits[0].ref, "zh")
        self.assertEqual(hits[0].date, "2025-03-04")
        self.assertEqual(len(self.server.requests) - n, 1)  # only the query was embedded

    def test_store_remembers_its_model_and_size(self):
        be = self.open()
        be.put("text", ref="a")
        be.close()
        with self.assertRaises(ValueError):
            EmbeddingBackend(self.path, url=self.server.url, model="another-model")
        again = self.open()
        self.server.set("ok", dims=32)
        with self.assertRaises(BackendError):
            again.find("text", 1)
        with self.assertRaises(BackendError):
            again.put("more text")

    def test_a_write_by_another_connection_is_seen(self):
        a = self.open()
        b = self.open()
        a.put("first memory here", ref="a")
        self.assertEqual([h.ref for h in a.find("first memory here", 3)], ["a"])
        b.put("second memory there", ref="b")
        self.assertEqual(a.find("second memory there", 3)[0].ref, "b")

    def test_own_writes_and_deletes_keep_the_cache_in_step(self):
        be = self.open()
        be.put("alpha beta gamma", ref="a")
        be.find("alpha beta gamma", 1)  # cache loaded
        be.put("delta epsilon zeta", ref="b")
        self.assertEqual(be.find("delta epsilon zeta", 1)[0].ref, "b")
        be.delete("b")
        self.assertNotIn("b", [h.ref for h in be.find("delta epsilon zeta", 3)])

    def test_remember_roles_and_receipt_refs(self):
        be = self.open()
        receipt = be.remember([
            {"role": "user", "content": "I adopted a cat named Dango"},
            {"role": "assistant", "content": "Nice to hear that"},
            {"role": "user", "content": "She likes tuna"},
        ])
        self.assertIsInstance(receipt, str)
        refs = be.receipt_refs(receipt)
        self.assertEqual(len(refs), 2)
        self.assertEqual({be.read(r) for r in refs}, {"I adopted a cat named Dango", "She likes tuna"})
        self.assertEqual(dict(be.refs()).keys(), set(refs))
        self.assertTrue(all(d for _, d in be.refs()))
        self.assertIsNone(be.remember([{"role": "assistant", "content": "only assistant"}]))
        self.assertEqual(be.count(), 2)
        self.assertEqual(be.receipt_refs("w-unknown"), [])
        self.assertIsNone(be.receipt_refs(""))
        only_assistant = self.open(":memory:", roles=("assistant",))
        self.assertIsNotNone(only_assistant.remember([{"role": "assistant", "content": "kept now"}]))

    def test_read_only_refuses_writes_but_searches(self):
        writer = self.open()
        writer.put("shared memory text", ref="a")
        writer.close()
        ro = self.open(writable=False)
        self.assertEqual(ro.find("shared memory text", 1)[0].ref, "a")
        n = len(self.server.requests)
        with self.assertRaises(PermissionError):
            ro.put("x")
        with self.assertRaises(PermissionError):
            ro.put_many(["x"])
        with self.assertRaises(PermissionError):
            ro.delete("a")
        with self.assertRaises(PermissionError):
            ro.remember([{"role": "user", "content": "x"}])
        self.assertEqual(len(self.server.requests) - n, 0 + 0)

    def test_health_does_not_call_the_endpoint(self):
        be = self.open(url=closed_port_url())
        self.assertTrue(be.health())
        self.assertEqual(self.server.requests, [])
        be.close()
        self.assertFalse(be.health())

    def test_unreachable_endpoint_is_a_backend_error_not_a_hang(self):
        be = self.open(url=closed_port_url(), timeout=1.0)
        start = time.monotonic()
        with self.assertRaises(BackendError) as cm:
            be.find("anything", 3)
        with self.assertRaises(BackendError):
            be.put("anything")
        self.assertLess(time.monotonic() - start, 8.0)  # a refused connect takes about 2 s on Windows
        self.assertNotIn("anything", str(cm.exception))

    def test_total_deadline_cuts_a_slow_endpoint(self):
        be = self.open(timeout=5.0)
        self.server.set("slow", delay=3.0)
        start = time.monotonic()
        with self.assertRaises(BackendError):
            be.find("slow question", 3, timeout=0.4)
        self.assertLess(time.monotonic() - start, 2.0)
        with self.assertRaises(BackendError):
            be.find("slow question", 3, timeout=0)

    def test_bad_answers_are_backend_errors_without_upstream_text(self):
        be = self.open(key=FAKE_KEY)
        for mode in ("error", "redirect", "garbage", "short"):
            self.server.set(mode)
            with self.assertRaises(BackendError) as cm:
                be.find("secret question text", 3)
            self.assertNotIn("secret question text", str(cm.exception))
            self.assertNotIn(FAKE_KEY, str(cm.exception))
        self.assertEqual(sum(1 for r in self.server.requests if r["path"] != "/v1/embeddings"), 0)

    def test_ctl_is_attached_and_detached_and_optional(self):
        be = self.open()
        ctl = FakeCtl()
        be.put_many(["one text", "two text"], ctl=ctl)
        be.find("one text", 2, ctl=ctl)
        self.assertEqual(ctl.attached, 2)
        self.assertEqual(ctl.detached, 2)
        be.find("two text", 2, ctl=object())  # a ctl without the methods is tolerated
        be.find("three text", 2, ctl=None)

    def test_cancelled_ctl_stops_the_call(self):
        class Cancelled:
            def attach(self, sock):
                raise BackendError("cancelled")

            def detach(self):
                pass

        be = self.open()
        with self.assertRaises(BackendError):
            be.find("q", 1, ctl=Cancelled())

    def test_blank_query_and_empty_store(self):
        be = self.open()
        self.assertEqual(be.find("   ", 3), [])
        self.assertEqual(be.find("nothing stored yet", 3), [])

    def test_registry_builds_it(self):
        be = registry.create("backend", {"type": "embedding", "path": ":memory:", "url": self.server.url,
                                         "model": "fake-model"})
        self.addCleanup(be.close)
        self.assertIsInstance(be, EmbeddingBackend)
        with self.assertRaises(Exception):
            registry.create("backend", {"type": "embedding", "path": ":memory:"})  # url and model missing

    def test_thread_safety_smoke(self):
        be = self.open()
        be.put_many(["seed memory %d about things" % i for i in range(20)])
        errors = []

        def worker(n):
            try:
                for i in range(15):
                    be.put("thread %d memory %d" % (n, i), ref="t%d-%d" % (n, i))
                    be.find("seed memory %d about things" % (i % 20), 3)
                    if i % 5 == 0:
                        be.delete("t%d-%d" % (n, i))
            except Exception as error:  # noqa: BLE001
                errors.append(error)

        threads = [threading.Thread(target=worker, args=(n,)) for n in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        self.assertEqual(errors, [])
        self.assertEqual(be.count(), 20 + 6 * 15 - 6 * 3)
        self.assertEqual(len(be._vectors), be.count())


class PresetAndPrefixTest(EmbeddingTestBase):
    def setUp(self):
        super().setUp()
        saved = set(embedding_module._warned)
        embedding_module._warned.clear()
        self.addCleanup(lambda: (embedding_module._warned.clear(), embedding_module._warned.update(saved)))

    def test_every_preset_model_gets_its_own_numbers(self):
        expected = {
            "bge-m3": (0.40, 0.80, 0.50, 0.85),
            "bge-m3:latest": (0.40, 0.80, 0.50, 0.85),
            "hf.co/CompendiumLabs/bge-small-zh-v1.5-gguf:F16": (0.40, 0.80, 0.30, 0.90),
            "hf.co/CompendiumLabs/bge-base-zh-v1.5-gguf:Q8_0": (0.35, 0.80, 0.25, 0.75),
            "embeddinggemma": (0.30, 0.75, 0.55, 0.85),
            "embeddinggemma:300m": (0.30, 0.75, 0.55, 0.85),
            "qwen3-embedding:0.6b": (0.35, 0.80, 0.20, 0.95),
        }
        for model, numbers in expected.items():
            with self.assertNoLogs("feiyu_memgate.backends.embedding", "WARNING"):
                be = self.open(":memory:", model=model)
            self.assertEqual((be.floor, be.ceil, be.default_min_score, be.default_relative_ratio), numbers, model)
        # per instance: opening one model does not change another, nor the class values
        self.assertEqual((EmbeddingBackend.default_min_score, EmbeddingBackend.default_relative_ratio), (0.50, 0.85))

    def test_recommended_prefixes_of_the_presets(self):
        base = self.open(":memory:", model="bge-base-zh-v1.5")
        self.assertTrue(base._query_prefix.startswith("为这个句子生成表示"))
        self.assertEqual(base._doc_prefix, "")
        qwen = self.open(":memory:", model="qwen3-embedding:0.6b")
        self.assertTrue(qwen._query_prefix.startswith("Instruct: ") and qwen._query_prefix.endswith("\nQuery:"))
        for model in ("bge-m3", "bge-small-zh-v1.5", "embeddinggemma"):
            plain = self.open(":memory:", model=model)
            self.assertEqual((plain._query_prefix, plain._doc_prefix), ("", ""), model)

    def test_unknown_model_warns_once_without_text_or_key(self):
        with self.assertLogs("feiyu_memgate.backends.embedding", "WARNING") as logs:
            self.open(":memory:", model="some-new-model", key=FAKE_KEY)
            self.open(":memory:", model="some-new-model")
        self.assertEqual(len(logs.records), 1)
        message = logs.records[0].getMessage()
        self.assertIn("calibrate", message)
        self.assertNotIn(FAKE_KEY, message)
        be = self.open(":memory:", model="some-new-model")
        self.assertEqual((be.floor, be.ceil, be.default_min_score, be.default_relative_ratio), (0.40, 0.80, 0.50, 0.85))

    def test_explicit_floor_and_ceil_mean_the_operator_calibrated(self):
        with self.assertNoLogs("feiyu_memgate.backends.embedding", "WARNING"):
            be = self.open(":memory:", model="another-new-model", floor=0.2, ceil=0.6)
        self.assertEqual((be.floor, be.ceil), (0.2, 0.6))

    def test_explicit_options_override_the_preset(self):
        be = self.open(":memory:", model="bge-base-zh-v1.5", floor=0.5, ceil=0.9, query_prefix="", document_prefix="D:")
        self.assertEqual((be.floor, be.ceil, be._query_prefix, be._doc_prefix), (0.5, 0.9, "", "D:"))
        with self.assertRaises(ValueError):
            self.open(":memory:", model="bge-m3", floor=0.9)  # the preset's ceil 0.80 is not above it

    def test_prefixes_are_sent_but_never_stored_or_returned(self):
        be = self.open(model="m", query_prefix="Q: ", document_prefix="D: ")
        be.put("hello there friend", ref="a")
        be.put_many(["second memory", ("third memory", "c")])
        be.remember([{"role": "user", "content": "remembered words"}])
        inputs = [r["body"]["input"] for r in self.server.requests]
        self.assertEqual(inputs, [["D: hello there friend"], ["D: second memory", "D: third memory"],
                                  ["D: remembered words"]])
        hits = be.find("hello there friend", 1)
        self.assertEqual(self.server.requests[-1]["body"]["input"], ["Q: hello there friend"])
        self.assertEqual((hits[0].ref, hits[0].text), ("a", "hello there friend"))
        self.assertEqual(be.read("a"), "hello there friend")
        self.assertEqual(be.find("hello there friend", 1)[0].ref, "a")  # the cache is keyed by the raw query
        self.assertEqual(len([r for r in self.server.requests if r["body"]["input"] == ["Q: hello there friend"]]), 1)

    def test_prefix_changes_the_vector(self):
        a = self.open(":memory:", model="m")
        b = self.open(":memory:", model="m", document_prefix="passage: ")
        a.put("identical words", ref="x")
        b.put("identical words", ref="x")
        a.find("identical words", 1)
        b.find("identical words", 1)
        self.assertNotEqual(list(a._vectors["x"]), list(b._vectors["x"]))

    def test_store_remembers_its_document_prefix_like_its_model(self):
        be = self.open(model="m", document_prefix="D: ")
        be.put("some memory", ref="a")
        be.close()
        for other in ("", "E: "):
            with self.assertRaises(ValueError) as caught:
                EmbeddingBackend(self.path, url=self.server.url, model="m", document_prefix=other)
            self.assertNotIn("D:", str(caught.exception))
        again = self.open(model="m", document_prefix="D: ")
        self.assertEqual(again.count(), 1)
        # a query prefix is not part of the store: it may change between runs
        self.open(model="m", document_prefix="D: ", query_prefix="Q: ")

    def test_a_store_without_the_record_was_built_without_a_prefix(self):
        be = self.open(model="m")
        be.put("old memory", ref="a")
        be.close()
        import sqlite3
        db = sqlite3.connect(self.path)
        db.execute("DELETE FROM info WHERE key = 'document_prefix'")  # what a store from before the option looks like
        db.commit()
        db.close()
        with self.assertRaises(ValueError):
            EmbeddingBackend(self.path, url=self.server.url, model="m", document_prefix="D: ")
        self.open(model="m")  # no prefix: fine, and read-only too
        self.open(model="m", writable=False)

    def test_an_empty_store_takes_the_first_prefix_it_is_given(self):
        self.open(model="m").close()
        be = self.open(model="m", document_prefix="D: ")
        be.put("memory", ref="a")
        be.close()
        with self.assertRaises(ValueError):
            EmbeddingBackend(self.path, url=self.server.url, model="m")

    def test_prefix_validation(self):
        for bad in ({"query_prefix": 5}, {"document_prefix": None.__class__}, {"query_prefix": "x" * 513}):
            with self.assertRaises(ValueError, msg=str(bad)):
                self.open(":memory:", model="m", **bad)


class NeighboursTest(EmbeddingTestBase):
    """neighbours(ref, limit): the stored memories most similar to a stored memory, from the stored vectors."""

    TEXTS = {
        "tea": "我喜欢喝绿茶和红茶",
        "tea2": "我喜欢喝绿茶还有乌龙茶",
        "swim": "周末去游泳馆游泳",
        "swim2": "周末去游泳馆游泳放松",
        "code": "写代码调试程序",
    }

    def filled(self, **options):
        options.setdefault("floor", -1.0)  # the fake vectors are far apart: map the whole cosine range
        options.setdefault("ceil", 1.0)
        be = self.open(**options)
        for ref, text in self.TEXTS.items():
            be.put(text, ref=ref, date="2025-01-0%d" % (len(ref) % 9 + 1))
        return be

    def test_best_first_without_the_memory_itself_and_with_text_and_date(self):
        be = self.filled()
        hits = be.neighbours("tea", 10)
        self.assertEqual(hits[0].ref, "tea2")
        self.assertEqual({h.ref for h in hits}, set(self.TEXTS) - {"tea"})
        self.assertEqual([h.score for h in hits], sorted((h.score for h in hits), reverse=True))
        self.assertEqual(hits[0].text, self.TEXTS["tea2"])
        self.assertTrue(hits[0].date)
        self.assertTrue(all(isinstance(h, Hit) and 0.0 <= h.score <= 1.0 for h in hits))
        self.assertEqual(be.neighbours("swim", 1)[0].ref, "swim2")

    def test_scores_are_the_scores_find_gives_for_the_memorys_own_text(self):
        be = self.filled(floor=0.0, ceil=1.0)  # a model without prefixes: the stored vector is the query vector
        for ref in ("tea", "swim"):
            found = {h.ref: h.score for h in be.find(self.TEXTS[ref], 10)}
            for hit in be.neighbours(ref, 10):
                self.assertAlmostEqual(hit.score, found[hit.ref], places=6)
        if "meta" in Hit.__dataclass_fields__:
            for hit in be.neighbours("tea", 3):
                self.assertAlmostEqual(hit.score, min(1.0, max(0.0, hit.meta["cosine"])), places=6)

    def test_no_embeddings_request_is_made(self):
        be = self.filled()
        before = len(self.server.requests)
        be.neighbours("tea", 3)
        self.server.set("error")  # the endpoint is down: neighbours does not need it
        self.assertEqual(len(be.neighbours("tea", 3)), 3)
        self.assertEqual(len(self.server.requests), before)

    def test_limit_and_unknown_ref(self):
        be = self.filled()
        self.assertEqual(len(be.neighbours("tea", 2)), 2)
        self.assertEqual(len(be.neighbours("tea", 100)), len(self.TEXTS) - 1)
        self.assertEqual(be.neighbours("tea", 0), [])
        self.assertEqual(be.neighbours("tea", -1), [])
        self.assertEqual(be.neighbours("no-such-ref", 5), [])
        self.assertEqual(self.open(":memory:").neighbours("tea", 5), [])  # an empty store

    def test_a_memory_at_or_below_the_floor_is_left_out_like_find_does(self):
        be = self.filled(floor=0.9, ceil=1.0)
        refs = [h.ref for h in be.neighbours("tea", 10)]
        self.assertNotIn("code", refs)
        self.assertTrue(all(h.score > 0.0 for h in be.neighbours("tea", 10)))

    def test_a_deleted_or_replaced_memory_is_seen(self):
        be = self.filled()
        self.assertTrue(be.delete("tea2"))
        self.assertNotIn("tea2", [h.ref for h in be.neighbours("tea", 10)])
        self.assertEqual(be.neighbours("tea2", 10), [])
        be.put("我喜欢喝绿茶和红茶还有花茶", ref="tea3")
        self.assertEqual(be.neighbours("tea", 1)[0].ref, "tea3")

    def test_a_read_only_store_answers(self):
        self.filled().close()
        be = self.open(writable=False, floor=-1.0, ceil=1.0)
        self.assertFalse(be.writable)
        self.assertEqual(be.neighbours("tea", 1)[0].ref, "tea2")

    def test_what_another_connection_wrote_is_seen(self):
        be = self.filled()
        be.neighbours("tea", 1)  # loads the cache
        other = self.open(floor=-1.0, ceil=1.0)
        other.put("我喜欢喝绿茶和红茶和黑茶", ref="tea9")
        self.assertIn("tea9", [h.ref for h in be.neighbours("tea", 10)])

    def test_the_deadline_stops_the_scan(self):
        be = self.filled()
        with self.assertRaises(BackendError):
            be.neighbours("tea", 3, timeout=0)
        be.neighbours("tea", 3, timeout=5.0)
        with mock.patch.object(embedding_module, "SCORE_CHECK_EVERY", 1),                 mock.patch.object(embedding_module.time, "monotonic", side_effect=self.ticks(3)):
            with self.assertRaises(BackendError):
                be.neighbours("tea", 3, timeout=1.0)

    @staticmethod
    def ticks(first_calls):
        """A clock that moves 10 s forward after `first_calls` readings."""
        state = {"n": 0}

        def clock():
            state["n"] += 1
            return 0.0 if state["n"] <= first_calls else 10.0
        return clock

    def test_a_cancelled_call_stops(self):
        class Cancelled:
            cancelled = True

        be = self.filled()
        with self.assertRaises(BackendError):
            be.neighbours("tea", 3, ctl=Cancelled())
        self.assertEqual(len(be.neighbours("tea", 3, ctl=object())), 3)  # a ctl without the flag is tolerated
        self.assertEqual(len(be.neighbours("tea", 3, ctl=None)), 3)


class SearchesDoNotWaitForWritesTest(EmbeddingTestBase):
    """Reads use reader connections of their own: a held write lock or a running load blocks no search."""

    TEXTS = ["alpha beta gamma %d" % i for i in range(12)]

    def filled(self, load=True, **options):
        be = self.open(**options)
        be.put_many(self.TEXTS)
        if load:
            be.find(self.TEXTS[0], 3)
        return be

    def while_write_lock_is_held(self, be, call, wait=3.0):
        """Run `call()` in a thread while the test holds the backend's own write lock; (finished in time, result)."""
        box = {}

        def run():
            try:
                box["value"] = call()
            except BaseException as error:  # noqa: BLE001
                box["error"] = error

        thread = threading.Thread(target=run, daemon=True)
        with be._lock:
            thread.start()
            thread.join(wait)
            done = not thread.is_alive()
        thread.join(30)  # the lock is free again: a blocked call ends now (and the test fails below)
        if "error" in box:
            raise box["error"]
        return done, box.get("value")

    def test_a_search_completes_while_a_writer_holds_the_write_lock(self):
        for loaded in (True, False):
            with self.subTest(cache_loaded=loaded):
                be = self.filled(load=loaded)
                done, hits = self.while_write_lock_is_held(be, lambda: be.find(self.TEXTS[3], 3))
                self.assertTrue(done, "the search waited for the write lock")
                self.assertEqual(hits[0].text, self.TEXTS[3])
                be.close()

    def test_a_cold_store_loads_while_the_write_lock_is_held(self):
        self.filled(load=False).close()
        be = self.open()  # a new backend on the same file: the first search has to load
        self.assertIsNone(be._vectors)
        done, hits = self.while_write_lock_is_held(be, lambda: be.find(self.TEXTS[5], 1))
        self.assertTrue(done, "the load waited for the write lock")
        self.assertEqual(hits[0].text, self.TEXTS[5])

    def test_neighbours_count_refs_items_read_and_receipt_refs_do_not_wait_either(self):
        be = self.filled()
        receipt = be.remember([{"role": "user", "content": "kept through a receipt"}])
        ref = be.receipt_refs(receipt)[0]
        calls = {
            "count": lambda: be.count(),
            "refs": lambda: list(be.refs()),
            "items": lambda: list(be.items()),
            "read": lambda: be.read(ref),
            "receipt_refs": lambda: be.receipt_refs(receipt),
            "neighbours": lambda: be.neighbours(ref, 3),
            "health": lambda: be.health(),
        }
        for name, call in calls.items():
            with self.subTest(call=name):
                done, value = self.while_write_lock_is_held(be, call)
                self.assertTrue(done, "%s waited for the write lock" % name)
        self.assertEqual(self.while_write_lock_is_held(be, calls["count"])[1], len(self.TEXTS) + 1)
        self.assertEqual(self.while_write_lock_is_held(be, calls["read"])[1], "kept through a receipt")
        self.assertTrue(self.while_write_lock_is_held(be, calls["health"])[1])

    def test_an_in_memory_store_keeps_one_connection(self):
        be = self.open(":memory:")
        self.assertIsNone(be._readers)
        be.put("kept in memory", ref="m")
        be.put("kept in memory too", ref="n")
        self.assertEqual(be.count(), 2)
        self.assertEqual(be.read("m"), "kept in memory")
        self.assertEqual(be.find("kept in memory", 1)[0].ref, "m")
        self.assertEqual(be.neighbours("m", 1)[0].ref, "n")

    def test_two_searches_during_a_load_load_once_and_agree(self):
        self.filled(load=False).close()
        be = self.open()
        entered, release = threading.Event(), threading.Event()
        decoded = []
        real = embedding_module._blob_to_vector

        def slow_decode(blob):
            decoded.append(1)
            if len(decoded) == 1:
                entered.set()
                release.wait(10)
            return real(blob)

        results = {}

        def search(name):
            results[name] = [(h.ref, h.score, h.text) for h in be.find(self.TEXTS[2], 5)]

        with mock.patch.object(embedding_module, "_blob_to_vector", slow_decode):
            first = threading.Thread(target=search, args=("first",))
            first.start()
            self.assertTrue(entered.wait(10), "the first search never started loading")
            second = threading.Thread(target=search, args=("second",))
            second.start()
            second.join(0.3)
            waited = second.is_alive()
            release.set()
            first.join(30)
            second.join(30)
        self.assertTrue(waited, "the second search did not wait for the load")
        self.assertEqual(len(decoded), len(self.TEXTS), "the vectors were decoded more than once")
        after = [(h.ref, h.score, h.text) for h in be.find(self.TEXTS[2], 5)]
        self.assertEqual(results["first"], after)
        self.assertEqual(results["second"], after)

    def test_a_load_does_not_block_a_write(self):
        self.filled(load=False).close()
        be = self.open()
        entered, release = threading.Event(), threading.Event()
        real = embedding_module._blob_to_vector
        state = {"n": 0}

        def slow_decode(blob):
            state["n"] += 1
            if state["n"] == 1:
                entered.set()
                release.wait(10)
            return real(blob)

        found = {}
        with mock.patch.object(embedding_module, "_blob_to_vector", slow_decode):
            searcher = threading.Thread(target=lambda: found.setdefault("hits", be.find(self.TEXTS[0], 3)))
            searcher.start()
            self.assertTrue(entered.wait(10))
            writer = threading.Thread(target=lambda: found.setdefault("ref", be.put("written during the load", ref="w")))
            writer.start()
            writer.join(5)
            wrote_during_load = not writer.is_alive()
            release.set()
            searcher.join(30)
            writer.join(30)
        self.assertTrue(wrote_during_load, "the write waited for the load")
        self.assertEqual(found["ref"], "w")
        self.assertEqual(be.find("written during the load", 1)[0].ref, "w")  # the load did not hide the write
        self.assertEqual(len(be._vectors), len(self.TEXTS) + 1)

    def test_read_your_writes_after_remember_and_delete_without_a_reload(self):
        be = self.filled()
        decoded = []
        real = embedding_module._blob_to_vector

        def counting(blob):
            decoded.append(1)
            return real(blob)

        with mock.patch.object(embedding_module, "_blob_to_vector", counting):
            receipt = be.remember([{"role": "user", "content": "a brand new memory about otters"}])
            ref = be.receipt_refs(receipt)[0]
            self.assertEqual(be.find("a brand new memory about otters", 1)[0].ref, ref)
            self.assertEqual(be.read(ref), "a brand new memory about otters")
            self.assertTrue(be.delete(ref))
            self.assertNotIn(ref, [h.ref for h in be.find("a brand new memory about otters", 5)])
            with self.assertRaises(KeyError):
                be.read(ref)
            self.assertFalse(be.delete(ref))
        self.assertEqual(decoded, [], "our own writes reloaded the cache")
        self.assertEqual(len(be._vectors), be.count())

    def test_a_write_by_another_backend_is_seen_and_our_own_writes_after_it_are_not_reloads(self):
        a = self.open()
        b = self.open()
        a.put("first memory here", ref="a")
        a.find("first memory here", 3)
        b.put("second memory there", ref="b")
        decoded = []
        real = embedding_module._blob_to_vector

        def counting(blob):
            decoded.append(1)
            return real(blob)

        with mock.patch.object(embedding_module, "_blob_to_vector", counting):
            self.assertEqual(a.find("second memory there", 3)[0].ref, "b")
            self.assertEqual(len(decoded), 2)  # one reload of two vectors
            a.put("third memory again", ref="c")
            self.assertEqual(a.find("third memory again", 1)[0].ref, "c")
            self.assertEqual(len(decoded), 2)  # our own write did not reload
            b.delete("a")
            self.assertNotIn("a", [h.ref for h in a.find("first memory here", 5)])
        self.assertEqual(len(decoded), 2 + 2)  # b's delete: one more reload of the two that are left

    def test_many_readers_and_one_writer_end_consistent(self):
        be = self.filled()
        readers, rounds, written = 5, 12, 25
        seed = next(iter(be.refs()))[0]
        barrier = threading.Barrier(readers + 1)
        errors = []

        def reader(n):
            try:
                barrier.wait(30)
                for i in range(rounds):
                    be.find(self.TEXTS[(n + i) % len(self.TEXTS)], 3)
                    be.count()
                    list(be.refs())
                    be.read(seed)
            except Exception as error:  # noqa: BLE001
                errors.append(error)

        def writer():
            try:
                barrier.wait(30)
                for i in range(written):
                    be.put("written while reading %d" % i, ref="w%d" % i)
                    if i % 5 == 0:
                        be.delete("w%d" % i)
            except Exception as error:  # noqa: BLE001
                errors.append(error)

        threads = [threading.Thread(target=reader, args=(n,)) for n in range(readers)]
        threads.append(threading.Thread(target=writer))
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        self.assertEqual([t for t in threads if t.is_alive()], [])
        self.assertEqual(errors, [])
        self.assertEqual(be.count(), len(self.TEXTS) + written - 5)
        self.assertEqual(len(be._vectors), be.count())
        expected = {"w%d" % i for i in range(written) if i % 5}
        self.assertEqual({r for r, _ in be.refs() if r.startswith("w")}, expected)

    def test_close_closes_every_connection(self):
        be = self.filled(max_readers=4)
        barrier = threading.Barrier(4)

        def work():
            barrier.wait(30)
            for _ in range(5):
                be.count()
                list(be.refs())

        threads = [threading.Thread(target=work) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        be.close()
        be.close()  # twice is fine
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(self.path + suffix):
                os.remove(self.path + suffix)  # Windows refuses while a connection is still open
        self.assertFalse(os.path.exists(self.path))
        with self.assertRaises(Exception):
            be.count()
        self.assertFalse(be.health())

    def test_a_reader_in_use_when_the_store_closes_is_closed_on_release(self):
        be = self.filled()
        inside, go = threading.Event(), threading.Event()

        def hold():
            with be._read() as db:
                inside.set()
                go.wait(10)
                db.execute("SELECT 1").fetchone()

        thread = threading.Thread(target=hold)
        thread.start()
        self.assertTrue(inside.wait(10))
        be.close()
        go.set()
        thread.join(30)
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(self.path + suffix):
                os.remove(self.path + suffix)
        self.assertFalse(os.path.exists(self.path))


def cut_until_accepted(text, limit, prefix=""):
    """What the backend sends in the end when the service takes at most `limit` characters per input."""
    while len(prefix + text) > limit:
        text = text[:len(text) // 2]
    return text


class RefusedTextTest(EmbeddingTestBase):
    """A text the service refuses is cut and retried; the write does not fail and the full text is stored."""

    LONG = "abcdefghij" * 300  # 3000 characters
    LIMIT = 1000

    def stored_vector(self, be, ref):
        return dict(be._snapshot())[ref]

    def fake(self, text):
        return embedding_module._unit(fake_vector(text))

    def test_constants_and_the_error_class(self):
        self.assertEqual(embedding_module.REFUSAL_STATUSES, (400, 413, 422, 500))
        self.assertEqual(embedding_module.MIN_REFUSED_CHARS, 256)
        self.assertTrue(issubclass(embedding_module.EmbeddingRefused, BackendError))
        error = embedding_module.EmbeddingRefused(413)
        self.assertEqual(error.status, 413)
        self.assertEqual(str(error), "embeddings request failed")

    def test_a_batch_with_one_over_long_text_is_stored_in_full(self):
        be = self.open(document_prefix="doc: ")
        self.server.refuse(400, self.LIMIT)
        texts = ["first short memory", "second short memory", self.LONG, "fourth short memory", "fifth one"]
        refs = be.put_many([(t, "r%d" % i) for i, t in enumerate(texts)])
        self.assertEqual(refs, ["r0", "r1", "r2", "r3", "r4"])
        self.assertEqual(be.count(), 5)
        for ref, text in zip(refs, texts):
            self.assertEqual(be.read(ref), text)
        # the batch (refused), then one request per text; the long one at 3000, 1500 (refused), 750 (taken)
        self.assertEqual(self.server.sizes(), [
            [23, 24, 3005, 24, 14], [23], [24], [3005], [1505], [755], [24], [14]])
        self.assertEqual(be.shortened, 1)
        cut = self.LONG[:750]
        self.assertEqual(self.stored_vector(be, "r2"), self.fake("doc: " + cut))
        for index in (0, 1, 3, 4):
            self.assertEqual(self.stored_vector(be, "r%d" % index), self.fake("doc: " + texts[index]))

    def test_without_a_prefix_the_cut_text_is_the_prefix_of_the_text(self):
        be = self.open()
        self.server.refuse(422, self.LIMIT)
        be.put_many([("short one", "a"), (self.LONG, "b")])
        self.assertEqual(be.read("b"), self.LONG)
        self.assertEqual(self.stored_vector(be, "b"), self.fake(self.LONG[:750]))
        self.assertEqual(be.shortened, 1)

    def test_a_single_put_of_an_over_long_text(self):
        be = self.open()
        self.server.refuse(413, self.LIMIT)
        ref = be.put(self.LONG, ref="only")
        self.assertEqual(be.read(ref), self.LONG)
        self.assertEqual(self.server.sizes(), [[3000], [1500], [750]])  # no batch to split first
        self.assertEqual(be.shortened, 1)

    def test_remember_stores_full_messages(self):
        be = self.open()
        self.server.refuse(400, self.LIMIT)
        messages = [{"role": "user", "content": "a short message"}, {"role": "user", "content": self.LONG},
                    {"role": "user", "content": "another short one"}]
        receipt = be.remember(messages)
        refs = be.receipt_refs(receipt)
        self.assertEqual(len(refs), 3)
        self.assertEqual([be.read(r) for r in refs], ["a short message", self.LONG, "another short one"])
        self.assertEqual(self.stored_vector(be, refs[1]), self.fake(self.LONG[:750]))
        self.assertEqual(be.shortened, 1)

    def test_put_many_dict_items_keep_fields_and_dates(self):
        be = self.open()
        self.server.refuse(400, self.LIMIT)
        refs = be.put_many([{"text": self.LONG, "ref": "x", "date": "2026-01-02", "fields": {"speaker": "ann"}},
                            {"text": "short", "ref": "y"}])
        self.assertEqual(refs, ["x", "y"])
        record = be.record("x")
        self.assertEqual((record["text"], record["date"], record["fields"]["speaker"]), (self.LONG, "2026-01-02", "ann"))

    def test_two_long_texts_in_a_batch_of_four_keep_their_order(self):
        be = self.open()
        self.server.refuse(400, self.LIMIT)
        long_a, long_b = "A" + "x" * 2999, "B" + "y" * 5999
        texts = ["zero", long_a, "two", long_b]
        be.put_many([(t, "r%d" % i) for i, t in enumerate(texts)])
        for index, text in enumerate(texts):
            self.assertEqual(be.read("r%d" % index), text)
            self.assertEqual(self.stored_vector(be, "r%d" % index), self.fake(cut_until_accepted(text, self.LIMIT)))
        self.assertEqual(be.shortened, 2)

    def test_shortened_counts_per_text_across_writes(self):
        be = self.open()
        self.assertEqual(be.shortened, 0)
        self.server.refuse(400, self.LIMIT)
        be.put_many(["small", self.LONG])
        be.put_many([self.LONG + "z", "tiny"])
        be.put("plain")
        self.assertEqual(be.shortened, 2)
        with self.assertRaises(AttributeError):
            be.shortened = 5

    def test_each_refusal_status_triggers_the_retry(self):
        for status in embedding_module.REFUSAL_STATUSES:
            with self.subTest(status=status):
                server = FakeEmbeddingServer()
                self.addCleanup(server.stop)
                server.refuse(status, self.LIMIT)
                be = self.open(os.path.join(self._tmp.name, "s%d.db" % status), url=server.url)
                be.put_many([("small", "a"), (self.LONG, "b")])
                self.assertEqual(be.count(), 2)
                self.assertEqual(server.sizes(), [[5, 3000], [5], [3000], [1500], [750]])

    def test_other_failures_do_not_trigger_the_retry(self):
        for status in (401, 403, 404, 429, 502, 503, 504):
            with self.subTest(status=status):
                server = FakeEmbeddingServer()
                self.addCleanup(server.stop)
                server.refuse(status, self.LIMIT)
                be = self.open(os.path.join(self._tmp.name, "s%d.db" % status), url=server.url)
                with self.assertRaises(BackendError) as cm:
                    be.put_many([("small", "a"), (self.LONG, "b")])
                self.assertNotIsInstance(cm.exception, embedding_module.EmbeddingRefused)
                self.assertEqual(str(cm.exception), "embeddings request failed")
                self.assertEqual(len(server.requests), 1)
                self.assertEqual(be.count(), 0)
                self.assertEqual(be.shortened, 0)

    def test_a_server_that_refuses_everything_fails_the_write(self):
        be = self.open()
        self.server.refuse(400, 0)
        with self.assertRaises(BackendError) as cm:
            be.put_many(["one text", "two text", "three text"])
        self.assertEqual(str(cm.exception), "embeddings request failed")
        self.assertEqual(be.count(), 0)
        self.assertEqual(self.server.sizes(), [[8, 8, 10], [8]])  # the batch, then the first single, then give up
        self.assertEqual(be.shortened, 0)

    def test_a_long_text_is_halved_down_to_the_floor_and_then_given_up(self):
        be = self.open()
        self.server.refuse(500, 0)
        with self.assertRaises(BackendError):
            be.put("q" * 5000)
        self.assertEqual(self.server.sizes(), [[5000], [2500], [1250], [625], [312], [156]])
        self.assertEqual(be.count(), 0)

    def test_a_text_at_the_floor_that_is_refused_fails_without_another_request(self):
        be = self.open(document_prefix="a prefix that does not count: ")
        self.server.refuse(400, 0)
        with self.assertRaises(BackendError):
            be.put("w" * embedding_module.MIN_REFUSED_CHARS)
        self.assertEqual(len(self.server.requests), 1)
        self.server.refuse(None, 0)
        be.put("w" * embedding_module.MIN_REFUSED_CHARS)  # taken once the service takes it

    def test_a_text_just_above_the_floor_gets_one_more_try(self):
        be = self.open()
        self.server.refuse(400, 0)
        with self.assertRaises(BackendError):
            be.put("w" * (embedding_module.MIN_REFUSED_CHARS + 1))
        self.assertEqual(self.server.sizes(), [[257], [128]])

    def test_the_total_budget_covers_the_retries(self):
        be = self.open()
        real = be._http.embed
        calls = []

        def slow_refusal(texts, total, ctl):
            calls.append(total)
            if len(calls) == 1:
                time.sleep(0.08)
                raise embedding_module.EmbeddingRefused(400)
            return real(texts, total, ctl)

        with mock.patch.object(be._http, "embed", side_effect=slow_refusal):
            with self.assertRaises(BackendError) as cm:
                be.put_many(["one", "two"], timeout=0.05)
        self.assertEqual(str(cm.exception), "deadline exceeded")
        self.assertEqual(be.count(), 0)
        self.assertEqual(len(self.server.requests), 0)

    def test_without_a_total_every_request_has_the_default_budget(self):
        be = self.open(timeout=7.0)
        self.server.refuse(400, self.LIMIT)
        seen = []
        real = be._http.embed

        def spy(texts, total, ctl):
            seen.append(total)
            return real(texts, total, ctl)

        with mock.patch.object(be._http, "embed", side_effect=spy):
            be.put_many(["small", self.LONG])
        self.assertEqual(seen, [7.0] * 5)

    def test_a_cancelled_call_stops_between_retries(self):
        server = self.server

        class CancelAfterFirstRequest:
            @property
            def cancelled(self):
                return len(server.requests) >= 1

        be = self.open()
        server.refuse(400, self.LIMIT)
        with self.assertRaises(BackendError) as cm:
            be.put_many(["small", self.LONG], ctl=CancelAfterFirstRequest())
        self.assertEqual(str(cm.exception), "cancelled")
        self.assertEqual(len(server.requests), 1)
        self.assertEqual(be.count(), 0)

    def test_a_ctl_that_is_none_or_has_no_cancelled_never_cancels(self):
        be = self.open()
        self.server.refuse(400, self.LIMIT)
        be.put_many(["small", self.LONG], ctl=None)
        be.put_many(["small two", self.LONG + "!"], ctl=FakeCtl())
        self.assertEqual(be.count(), 4)

    def test_a_refused_over_long_query_still_finds(self):
        be = self.open(floor=0.0, ceil=1.0)
        stored = ("abc" * 100)[:250]
        be.put(stored, ref="m")
        self.server.refuse(400, 300)
        hits = be.find(stored + "q" * 1750, 3)  # 2000, 1000, 500 refused; 250 is taken and is the stored text
        self.assertEqual([h.ref for h in hits], ["m"])
        self.assertEqual(be.shortened, 1)

    def test_the_response_body_never_reaches_the_error(self):
        marker = "SECRET-MARKER-7731"
        body = json.dumps({"error": {"message": "input too long " + marker}}).encode("utf-8")
        be = self.open()
        self.server.refuse(400, 0, body)
        with self.assertRaises(embedding_module.EmbeddingRefused) as cm:
            be._http.embed(["text"], 5.0, None)
        self.assertEqual(cm.exception.status, 400)
        with self.assertRaises(BackendError) as write:
            be.put("a text the service refuses")
        for error in (cm.exception, write.exception):
            self.assertNotIn(marker, str(error))
            self.assertNotIn(marker, repr(error))
            self.assertTrue(all(marker not in str(a) for a in error.args))
            self.assertNotIn(marker, str(vars(error)))
            self.assertIsNone(error.__cause__)


if __name__ == "__main__":
    unittest.main()
