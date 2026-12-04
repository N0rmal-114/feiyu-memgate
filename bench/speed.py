"""How long one search takes in the stores that scan: synthetic data, standard library only.

    python -B bench/speed.py                          # 1 000 and 10 000 memories, both stores
    python -B bench/speed.py --sizes 50000 --store embedding
    python -B bench/speed.py --fast off               # the vector store without its numpy path

What is timed is the store's own work for one search, in this process, on synthetic memories:

- vector store (`embedding`): `find` with the query's vector already in the store's query cache (so no
  embeddings request is in the number), `neighbours`, and the first `find` after a write (median of five);
  with `--cues N` every memory has N recall cues.
  The vectors come from a throwaway endpoint on 127.0.0.1 that makes them up: 50 "topics", a memory is its
  topic's direction plus noise, so a search has real neighbours above the score floor.
- keyword store (`sqlite`): `find` for a query of six words over memories of 20 to 40 words drawn from a
  fixed vocabulary of 2 000 made-up Chinese and English words, a few of them common and most of them rare
  (the n-th most common word is drawn with a weight of 1 / (n + 3), so the commonest is about one word in
  twenty). The last column says for how many of the queries the store could score from its index alone:
  it can when the index rows of the query's terms fit in `max_postings`.

Each number is the median over `--queries` different queries (default 30), in milliseconds, after one search
that loads the store's caches. It says nothing about retrieval quality, and a real embedding endpoint adds its
own time for the query (tens of milliseconds for a local model).
"""
import argparse
import http.server
import inspect
import itertools
import json
import os
import random
import statistics
import sys
import tempfile
import threading
import time
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from feiyu_memgate.backends import embedding as embedding_module  # noqa: E402
from feiyu_memgate.backends.embedding import EmbeddingBackend  # noqa: E402
from feiyu_memgate.backends.sqlite import SQLiteBackend  # noqa: E402

TOPICS = 50
DIMS = 1024


def _noise(seed, dims):
    return [b - 127.5 for b in random.Random(seed).randbytes(dims)]


def made_up_vector(text, dims):
    """A vector for `text`: the direction of its topic (the number after the first "t") plus noise of its own."""
    topic = int(text.split("t", 1)[1].split()[0]) if "t" in text else 0
    base = _noise(1_000_003 * (topic + 1), dims)
    own = _noise(zlib.crc32(text.encode("utf-8")), dims)
    return [3.0 * b + o for b, o in zip(base, own)]


class _Endpoint(http.server.BaseHTTPRequestHandler):
    dims = DIMS

    def do_POST(self):  # noqa: N802 - the name http.server asks for
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        data = [{"index": i, "embedding": made_up_vector(text, self.dims)} for i, text in enumerate(body["input"])]
        raw = json.dumps({"data": data}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args):
        pass


def endpoint(dims):
    handler = type("Endpoint", (_Endpoint,), {"dims": dims})
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, "http://127.0.0.1:%d/v1" % server.server_address[1]


def median_ms(calls):
    spent = []
    for call in calls:
        started = time.perf_counter()
        call()
        spent.append((time.perf_counter() - started) * 1000.0)
    return statistics.median(spent)


def time_embedding(folder, url, size, dims, cues, fast, queries):
    options = {}
    if "fast_scan" in inspect.signature(EmbeddingBackend.__init__).parameters:
        options["fast_scan"] = fast
    elif fast:
        return None  # this version of the store has no numpy path
    store = EmbeddingBackend(os.path.join(folder, "v-%d-%d-%d.db" % (size, cues, fast)), url, "bge-m3",
                             timeout=600.0, batch=64, **options)
    try:
        items = []
        for i in range(size):
            item = {"text": "t%d memory %d" % (i % TOPICS, i), "ref": "m%d" % i}
            if cues:
                item["cues"] = ["t%d cue %d of %d" % (i % TOPICS, k, i) for k in range(cues)]
            items.append(item)
        for start in range(0, size, 512):
            store.put_many(items[start:start + 512], timeout=600.0)
        asked = ["t%d question %d" % (q % TOPICS, q) for q in range(queries)]
        for text in asked:
            store.find(text, 8)  # loads the cache, and puts the query's vector into the query cache
        find = median_ms([lambda t=text: store.find(t, 8) for text in asked])
        near = median_ms([lambda r="m%d" % (q * 7 % size): store.neighbours(r, 8) for q in range(queries)])
        after = []
        for n in range(5):  # the first search after a write: the store brings its cache up to date first
            store.put("t%d written later %d" % (n, n), ref="late%d" % n, timeout=600.0)
            after.append(median_ms([lambda: store.find(asked[n], 8)]))
        return find, near, statistics.median(after)
    finally:
        store.close()


CJK = [chr(0x4E00 + 7 * i % 3000) + chr(0x4E00 + (11 * i + 5) % 3000) for i in range(1500)]
LATIN = ["w%s%d" % ("abcdefghij"[i % 10], i) for i in range(500)]
WORDS = [word for group in zip(CJK[0::3], CJK[1::3], CJK[2::3], LATIN) for word in group]
COMMON_FIRST = list(itertools.accumulate(1.0 / (rank + 3) for rank in range(len(WORDS))))


def sentence(rng, low, high):
    words = rng.choices(WORDS, cum_weights=COMMON_FIRST, k=rng.randint(low, high))
    return " ".join(words) if rng.random() < 0.3 else "".join(w if w[0] > "z" else " %s " % w for w in words)


def time_sqlite(folder, size, cues, queries):
    store = SQLiteBackend(os.path.join(folder, "k-%d-%d.db" % (size, cues)))
    try:
        rng = random.Random(size)
        for i in range(size):
            own = [sentence(rng, 2, 4) for _ in range(cues)] or None
            store.put(sentence(rng, 20, 40), ref="m%d" % i, cues=own)
        asked = [sentence(rng, 6, 6) for _ in range(queries)]
        store.find(asked[0], 8)
        from_index = []
        candidates = store._candidates

        def watched(*args):
            got = candidates(*args)
            from_index.append(isinstance(got, tuple) and got[1] is not None)
            return got

        store._candidates = watched
        return median_ms([lambda t=text: store.find(t, 8) for text in asked]), sum(from_index)
    finally:
        store.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--sizes", default="1000,10000", help="memories per store, comma separated")
    parser.add_argument("--dims", type=int, default=DIMS, help="dimensions of the made-up vectors")
    parser.add_argument("--cues", default="0,3", help="recall cues per memory, comma separated")
    parser.add_argument("--store", choices=("embedding", "sqlite", "all"), default="all")
    parser.add_argument("--fast", choices=("on", "off", "both"), default="both",
                        help="the vector store's numpy path (used only when numpy is installed)")
    parser.add_argument("--queries", type=int, default=30)
    args = parser.parse_args()
    sizes = [int(s) for s in args.sizes.split(",")]
    cue_counts = [int(c) for c in args.cues.split(",")]
    numpy = embedding_module._numpy() if hasattr(embedding_module, "_numpy") else None
    print("Python %s, numpy %s, %d dimensions, median of %d queries, milliseconds" % (
        sys.version.split()[0], getattr(numpy, "__version__", "not used"), args.dims, args.queries))
    print("| store | memories | cues each | numpy path | find | neighbours | find after a write | from the index |")
    print("|---|---|---|---|---|---|---|---|")
    with tempfile.TemporaryDirectory() as folder:
        if args.store in ("embedding", "all"):
            server, url = endpoint(args.dims)
            try:
                for size in sizes:
                    for cues in cue_counts:
                        for fast in {"on": (True,), "off": (False,), "both": (False, True)}[args.fast]:
                            got = time_embedding(folder, url, size, args.dims, cues, fast, args.queries)
                            if got is not None:
                                print("| embedding | %d | %d | %s | %.2f | %.2f | %.2f | |" % (
                                    size, cues, "on" if fast and numpy is not None else "off", *got))
                                sys.stdout.flush()
            finally:
                server.shutdown()
                server.server_close()
        if args.store in ("sqlite", "all"):
            for size in sizes:
                for cues in cue_counts:
                    spent, from_index = time_sqlite(folder, size, cues, args.queries)
                    print("| sqlite | %d | %d | | %.2f | | | %d of %d |" % (
                        size, cues, spent, from_index, args.queries))
                    sys.stdout.flush()


if __name__ == "__main__":
    main()
