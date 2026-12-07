"""Embedding backend: vector search with nothing but an embeddings endpoint. Standard library only.

What it is: every memory is kept verbatim in one SQLite file together with its embedding
(float32, L2-normalised when written). A search embeds the query through any
OpenAI-compatible `POST <url>/embeddings` endpoint (Ollama, vLLM, a hosted API), then ranks
every stored vector by cosine similarity (a dot product of unit vectors, `math.sumprod`
when the interpreter has it). No separate vector server, no extra package.

What it is not: an index. Search compares the query with every stored vector; the vectors are
cached in memory as float32 arrays (4 bytes per dimension: 50 000 memories of 1024 dimensions
take about 200 MB). Measured on one CPU core (CPython 3.14, made-up 1024-d vectors, bench/speed.py, scan
only, query embedding excluded): 10 000 memories take about 0.13 s and 50 000 about 0.67 s per
search, plus about 0.1 s the first time to decode the vectors from the database. That is fine for a personal
store (thousands to a few tens of thousands of memories) and too slow beyond about 100 000;
use a real vector database (the openviking backend) there. Every memory text is sent to the
embeddings endpoint, so pick an endpoint you trust with that text.

The numpy path (`fast_scan`, off unless the store's options turn it on): numpy is not a dependency and nothing
here needs it; a store that asks for it uses it when it is installed. One matrix product in single precision
gives a rough cosine for every memory
(and every recall cue); the few memories that can be among the `limit` best, everything within twice the
rounding error of the rough `limit`-th best, are then scored by the very loop the plain scan runs. So the hits
are the same to the last bit, ties included; only the time differs: about 0.7 ms for 10 000 memories and 5 ms
for 50 000 on the same machine (3 ms and 22 ms when every memory has three cues, where the plain scan takes
0.55 s and 2.8 s). The matrix is a second copy of the vectors in memory (another 200 MB in the example above),
laid out again after every write (7 ms for 10 000 memories, 36 ms for 50 000, as part of the next search).
A store that asks for it without numpy installed says so once in the log and scans the plain way.

Why it has to be asked for: numpy is loaded when the store opens (never during a search), and loading a native
library is not always harmless. On Windows the load blocks for as long as another thread of the process is
waiting to read a piped standard input, and it can hold up every other thread while it does; a gateway started
by a host program that watches it through such a pipe would stop answering. A store that does not ask never
touches numpy.

Scores: raw cosine of unrelated texts is far from 0 for most models (0.2 to 0.4 for bge-m3,
more for others), so the backend maps it to a relevance in 0..1,
`score = clamp((cosine - floor) / (ceil - floor))`, and keeps the raw cosine in `Hit.meta["cosine"]`
when `Hit` has a `meta` field.

Models: the cosine range, the best score line and the prefixes the model's authors ask for differ a lot
from model to model, so the backend carries a small preset table (PRESETS below) keyed by a pattern of the
model name: floor, ceil, default_min_score, default_relative_ratio, query_prefix, document_prefix. The bge-m3
numbers (floor 0.40, ceil 0.80, min_score 0.50 = cosine 0.60, ratio 0.85) were chosen with bge-m3 on the
development sets (examples/eval for floor and ceil, bench/dev for the other two, bench/dev_eval.py); the
other rows come from experiment bench/experiments/light_models (bench/dev only): floor and ceil from a
fixed recipe (floor = mean cosine between stored memories - 0.05, rounded to 0.05; ceil = floor + 2/3 of
the rest of the range), min_score and ratio from the best grid point of bench/dev_eval.py --search. A
model that is not in the table runs with the bge-m3 numbers and ONE warning in the log at startup: the
numbers are then a guess, calibrate them (bench/dev_eval.py --search on your own data). Every preset value
can be overridden by an option of the same name. Each preset also carries the model's recall-leaning score
lines (broad_min_score, broad_ratio) that the `min_score` / `relative_score` stages use for `profile = "broad"`
(rule and numbers: docs/backends.md, bench/results/dev/*-broad.md); they are not options of the backend.

Prefixes: some models want the text wrapped before it is embedded (a query instruction, a document
tag). `query_prefix` is put in front of every query, `document_prefix` in front of every stored text, only
for the embeddings request; stored and returned texts are never changed. The store remembers its
document prefix like its model and refuses to open with another one (the vectors would not be comparable).

HTTP hygiene (same as the openviking backend): http or https only, no environment proxies,
no redirects (any non-2xx answer is a failure), the response size is bounded, one total
deadline per call, the socket is attached to `ctl` so the gateway can cut a late call.
Errors are BackendError and never carry upstream text, memory text or the key.

Refused texts: when the service answers a request with 400, 413, 422 or 500 (what services say to an input
they will not take: too long for the model, too large a body, a validation error) the write does not fail at
once. A refused batch is sent again one text per request, a refused text again cut to half its characters,
until the service takes it; a text of 256 characters or fewer that is still refused fails the write as before.
The stored text is always the full text, only the text sent for its vector is shorter (the vector then stands
for the first part of the text; `shortened` counts such texts). Any other failure (401, 403, 404, 429, 502, 503,
504, no connection, a timeout, an answer that cannot be read) fails the write at once, as it always did.

Thread safety: one writer connection under a lock (`_lock`), and a bounded pool of read-only reader
connections (`max_readers`) for everything that reads, so a search never waits for a write (file
databases use WAL; a ":memory:" database cannot be shared between connections and keeps the one
connection under the lock). The vectors are loaded on a reader connection without the writer's lock; only
the swap of the in-memory cache is guarded (`_cache_lock`), and one search loads while the others wait for
it. HTTP calls use a connection each and run outside every lock. close() closes every connection.

How a change is noticed: the `info` table holds a write counter, `gen`, that every write of this backend
raises by one inside its own transaction (the transaction takes the file's write lock first, so the number
read there is exact). The cache remembers the `gen` it was loaded at, and a load reads it in the same read
transaction as the vectors. A search reads `gen` on a reader connection; the cache is used when it is the
same and reloaded when it is not. A write of this backend applies itself to the cache and moves the cache's
`gen` forward when the cache was current, so a search right after remember() needs no reload; a write of
another backend object or process (to the same file) raises `gen` and is noticed by the next search. (SQLite's
`PRAGMA data_version` is not used: it is per connection and counts every other connection's commits, the
backend's own writer included, so it cannot be compared between pooled readers.)

Record fields: the `memories` table also has a nullable TEXT column for each of model.FIELDS (speaker, about, channel,
audience, origin, event_date, kind, mood, superseded_by). `put`, the dict items of `put_many` ("fields") and the
messages of `remember` (key "fields") may carry them; the hits of `find` and `neighbours` return them in
`Hit.fields`, and `records()` / `record(ref)` return them with the memory. Fields never reach the embeddings
endpoint: only the text is embedded. A store made before they existed gets the columns when it is opened writable
(and `info` record_version "2"); opened read-only it is left alone, answers without fields and `stores_fields`
is False. A file that has the older fields but not `superseded_by` (the last, the ref of the memory that replaced
this one) gets that column the same way; read-only it keeps all it had and has no marks. `set_fields(ref, changes)`
changes named fields of one memory and nothing else (base.py): no vector, no cue, no request to the endpoint. Today's
named-column `INSERT OR REPLACE INTO memories (ref, text, created_at, date, vector) ...` still works on the new table
(the row then has no fields).

Recall cues (`stores_cues`): a memory may carry 1 to 6 short phrases that say when it should come to mind
(`put(..., cues=...)`, a dict item of `put_many` ("cues"), the message key "cues" of `remember`). They are kept in
the table `cues (ref, n, text, vector)`, one row per cue in order, with the cue's vector (embedded with the
document prefix, in the same batched requests as the memory texts and before anything is written, so a write is
still all or nothing; a failing endpoint stores neither the memory nor its cues). The table is made when a file is
opened writable and lacks it, with no `info` marker (an older version ignores it); a read-only open of a file
without it has no cues and `stores_cues` is False. `records()` / `record(ref)` return them as "cues".
In `find`, a memory with cues has the cosine `max(text cosine, cue - cue_margin)`, where `cue` is the mean of its two
highest cue cosines (one cue: that one); everything after that (the score mapping, the lines, the lines of the
presets) is unchanged. A hit that owes its cosine to the cue side has `Hit.meta["via"] = "cue"` (and the cosine in
`Hit.meta["cosine"]` is the one that was used). `cue_margin` (0 to 0.5) comes from the model's preset and can be
set as an option; `use_cues = false` searches as if there were no cues. `neighbours` uses the text vectors only.
The cache of vectors holds the cue vectors too and follows the same generation counter. A store with no cue
anywhere answers exactly as before.

Audiences: `stamp_audience(level)` gives every memory without an audience `level` the first time it is called and
records that in `info` (row `audience_stamp`); `checks_audience` is True from then on, and the `record_audience`
recall stage drops a memory narrower than its client (a memory without an audience counts as "owner").
`set_audience(level, only_missing)` changes it later on purpose (the `restamp` command). Neither touches a vector or
the generation counter.
"""
import array
import collections
import contextlib
import heapq
import http.client
import importlib
import json
import logging
import math
import socket
import ssl
import threading
import time
import urllib.parse
from typing import Any

from ..core.pool import _NoCtl
from ..errors import BackendError
from ..registry import register
from . import _sqlfile
from ._sqlfile import SCAN_BATCH, Readers
from .base import (DEFAULT_BUDGET, MAX_MOOD_SCAN, MemoryBackend, as_roles, clamp01, cue_list,  # noqa: F401
                   dated_args, field_changes, item_cues, kept_messages, make_hit, message_cues, message_fields,
                   mood_args, near_arg, new_receipt, parse_item, parse_record, receipt_ref, require_writable)
from .base import today as _today

PRESETS = (
    # (pattern, values): the first pattern contained in the lower-cased model name wins. "min_score" and
    # "ratio" become default_min_score / default_relative_ratio of the instance. See the docstring above.
    # "cue_margin" is how much lower than a text match a match through a recall cue counts (see the docstring):
    # 0.03 for bge-m3; 0.05 for every other row (and for GENERIC), not measured for that model.
    ("bge-m3", {"floor": 0.40, "ceil": 0.80, "min_score": 0.50, "ratio": 0.85,
                "broad_min_score": 0.30, "broad_ratio": 0.60, "cue_margin": 0.03, "cue_margin_step": 0.01,
                "broad_cued_min_score": 0.40,
                "query_prefix": "", "document_prefix": ""}),
    ("bge-small-zh", {"floor": 0.40, "ceil": 0.80, "min_score": 0.30, "ratio": 0.90,
                      "broad_min_score": 0.10, "broad_ratio": 0.65, "cue_margin": 0.05, "cue_margin_step": 0.01,
                      "query_prefix": "", "document_prefix": ""}),
    # BAAI's retrieval instruction for the v1.5 Chinese models; it helped the base model on bench/dev and not
    # the small one (ranked MRR@10), so only the base preset uses it.
    ("bge-base-zh", {"floor": 0.35, "ceil": 0.80, "min_score": 0.25, "ratio": 0.75,
                     "broad_min_score": 0.05, "broad_ratio": 0.50, "cue_margin": 0.05, "cue_margin_step": 0.01,
                     "query_prefix": "为这个句子生成表示以用于检索相关文章：", "document_prefix": ""}),
    # Google's prompts for embeddinggemma (`task: search result | query: ` and `title: none | text: `) lowered
    # ranked MRR@10 on bench/dev, so the preset sends no prefix.
    ("embeddinggemma", {"floor": 0.30, "ceil": 0.75, "min_score": 0.55, "ratio": 0.85,
                        "broad_min_score": 0.30, "broad_ratio": 0.60, "cue_margin": 0.05, "cue_margin_step": 0.01,
                        "query_prefix": "", "document_prefix": ""}),
    ("qwen3-embedding", {"floor": 0.35, "ceil": 0.80, "min_score": 0.20, "ratio": 0.95,
                         "broad_min_score": 0.15, "broad_ratio": 0.65, "cue_margin": 0.05, "cue_margin_step": 0.01,
                         "query_prefix": "Instruct: Given a web search query, retrieve relevant passages that "
                                         "answer the query\nQuery:", "document_prefix": ""}),
)
# What an unknown model gets: the bge-m3 numbers, without prefixes.
# The broad numbers are the bge-m3 ones too (a guess for an unknown model, like the rest); the cue margin is 0.05,
# not measured.
GENERIC: dict[str, Any] = {"floor": 0.40, "ceil": 0.80, "min_score": 0.50, "ratio": 0.85, "broad_min_score": 0.30,
           "broad_ratio": 0.60, "cue_margin": 0.05, "cue_margin_step": 0.01, "query_prefix": "", "document_prefix": ""}

_log = logging.getLogger("feiyu_memgate.backends.embedding")
_warned: set[str] = set()  # model names already warned about in this process

MAX_RESPONSE = 16 * 1024 * 1024  # a batch of 32 vectors of 3072 floats is about 2 MB of JSON
QUERY_CACHE = 256
MAX_READERS = 8  # read connections of one store (default of the max_readers option)
MAX_PREFIX = 512  # characters; the longest recommended instruction is about 100
SCORE_CHECK_EVERY = 256  # vectors scored between two deadline checks
# The answers a service gives to an input it will not take: too long for the model (400, 422, some answer 500),
# too large a body (413). A refused batch is sent again one text per request, a refused text cut in half.
REFUSAL_STATUSES = (400, 413, 422, 500)
FREE_CUES = 3  # the cue margin grows by cue_margin_step for every cue of a memory beyond this many
MIN_REFUSED_CHARS = 256  # a text this short that is still refused means the service itself is failing

try:
    _sumprod = math.sumprod  # type: ignore[attr-defined]  # Python 3.12+: the dot product in C
except AttributeError:  # pragma: no cover - Python 3.11
    def _sumprod(a, b):
        return sum(x * y for x, y in zip(a, b))



_NUMPY: list[Any] = []  # [the module or None] once the first store with `fast_scan` has looked


def _numpy():
    """The numpy module when it is installed and loads, else None. It is never required: without it every search
    scans the way it always did. Only a store opened with `fast_scan` calls this, once, while it opens (see the
    module docstring for why not later and not for every store)."""
    if not _NUMPY:
        try:
            found = importlib.import_module("numpy")
        except Exception:  # noqa: BLE001 - optional: a missing or broken numpy must not stop the store
            found = None
        _NUMPY.append(found)
    return _NUMPY[0]


_SINGLE = 2.0 ** -24  # the rounding unit of single precision
_SCHEMA = _sqlfile.memories_table(",\n    vector BLOB NOT NULL") + _sqlfile.INFO_TABLE


class _Scan:
    """The cached vectors laid out for numpy: one float32 matrix with a row per memory (in the order of `refs`)
    and one with a row per recall cue. It only picks the memories worth scoring: a dot product in single
    precision is off from the exact one by at most `margin` (rounding, in any order of summation, is bounded by
    dimensions x 2^-24 x the two lengths; `margin` is four times that), so every memory whose rough cosine is
    within 2 x margin of the rough `limit`-th best is scored again the exact way, by the very code the plain scan
    runs, and the hits come out the same to the last bit. Built once per state of the cache; never changed."""

    __slots__ = ("np", "version", "refs", "vectors", "position", "matrix", "cues", "owners", "slots", "held",
                 "counts", "extra", "cue_matrix", "margin")
    np: Any
    matrix: Any
    owners: Any
    slots: Any
    held: Any
    counts: Any
    extra: Any
    cue_matrix: Any

    def __init__(self, np, version, items, cues):
        self.np = np
        self.version = version
        self.refs = [ref for ref, _ in items]
        self.vectors = [vec for _, vec in items]
        self.position = {ref: i for i, ref in enumerate(self.refs)}
        self.cues = cues
        dims = len(self.vectors[0])
        self.matrix = self._rows(np, self.vectors, dims)
        longest = float(np.sqrt(np.einsum("ij,ij->i", self.matrix, self.matrix).max()))
        self.owners = self.cue_matrix = self.slots = self.held = self.counts = self.extra = None
        owners, counts, flat = [], [], []
        for ref, vectors in cues.items():
            at = self.position.get(ref)
            if at is not None and vectors:
                owners.append(at)
                counts.append(len(vectors))
                flat.extend(vectors)
        if owners:
            self.cue_matrix = self._rows(np, flat, dims)
            longest = max(longest, float(np.sqrt(np.einsum("ij,ij->i", self.cue_matrix, self.cue_matrix).max())))
            self.owners = np.array(owners, dtype=np.intp)
            self.counts = np.array(counts, dtype=np.intp)
            self.extra = np.maximum(self.counts - FREE_CUES, 0).astype(np.float64)
            starts = np.cumsum(self.counts) - self.counts
            width = int(self.counts.max())
            column = np.arange(width, dtype=np.intp)
            self.held = column[None, :] < self.counts[:, None]  # which slots of a row hold a cue
            self.slots = np.where(self.held, starts[:, None] + column[None, :], 0)
        self.margin = 4.0 * dims * _SINGLE * max(1.0, longest) + 1e-6

    @staticmethod
    def _rows(np, vectors, dims):
        """`vectors` (float32 arrays of `dims` values each) as one matrix, which is never written to. ValueError
        when one has another length."""
        if any(len(vec) != dims for vec in vectors):
            raise ValueError("vectors of different lengths")
        return np.frombuffer(b"".join(vectors), dtype=np.float32).reshape(len(vectors), dims)

    def rough(self, vec, cue_margin=None, cue_margin_step=0.0):
        """(rough cosines of every memory with `vec`, the margin they are right within). With `cue_margin` the
        cosine of a memory that has cues is the higher of its text's and what its cues give, as in find()."""
        np = self.np
        query = np.frombuffer(vec, dtype=np.float32)
        length = max(1.0, math.sqrt(math.fsum(v * v for v in vec)))
        rough = (self.matrix @ query).astype(np.float64)
        if cue_margin is not None and self.owners is not None:
            near = np.where(self.held, (self.cue_matrix @ query).astype(np.float64)[self.slots], -np.inf)
            near.sort(axis=1)
            best = near[:, -1]
            if near.shape[1] > 1:
                best = np.where(self.counts > 1, (best + near[:, -2]) / 2.0, best)
            by_cue = best - cue_margin - cue_margin_step * self.extra
            rough[self.owners] = np.maximum(rough[self.owners], by_cue)
        return rough, self.margin * length

    def worth_scoring(self, rough, margin, limit, skip=None):
        """The positions of the memories that can be among the `limit` best: everything within 2 x margin of the
        rough `limit`-th best, in the order of the store (`skip`: a position left out)."""
        np = self.np
        if skip is not None:
            rough = rough.copy()
            rough[skip] = -np.inf
        size = rough.shape[0]
        keep = min(limit, size)
        if keep >= size:
            picked = np.arange(size)
        else:
            line = np.partition(rough, size - keep)[size - keep]
            picked = np.nonzero(rough >= line - 2.0 * margin)[0]
        return [int(at) for at in picked if at != skip]


def preset_for(model):
    """(values, known) for a model name: the matching row of PRESETS, or GENERIC with known False."""
    lowered = model.lower()
    for pattern, values in PRESETS:
        if pattern in lowered:
            return values, True
    return GENERIC, False


def _unit(values):
    """`values` (floats) as an L2-normalised float32 array. BackendError for a zero or non-finite vector."""
    norm = math.sqrt(math.fsum(v * v for v in values))
    if not math.isfinite(norm) or norm == 0.0:
        raise BackendError("unusable embedding")
    return array.array("f", [v / norm for v in values])


def _generation(db):
    """The write counter of the store as `db` sees it (0 for a store nothing has written to yet)."""
    row = db.execute("SELECT value FROM info WHERE key = 'gen'").fetchone()
    return int(row[0]) if row else 0


def _blob_to_vector(blob):
    vec = array.array("f")
    vec.frombytes(blob)
    return vec


class EmbeddingRefused(BackendError):
    """The service answered a request with one of REFUSAL_STATUSES. `status` is the integer status; the
    message is the usual public one and the response body is never kept."""

    def __init__(self, status):
        super().__init__("embeddings request failed")
        self.status = status


class _Http:
    """The only network code of this backend: one POST to <url>/embeddings per call."""

    def __init__(self, url, model, key, timeout):
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("url must be http(s)://host[:port][/path]")
        self.https = parts.scheme == "https"
        self.host = parts.hostname
        self.port = parts.port or (443 if self.https else 80)
        self.path = parts.path.rstrip("/") + "/embeddings"
        self.model = model
        self.key = key
        self.timeout = timeout
        self._ssl = ssl.create_default_context() if self.https else None

    def embed(self, texts, total, ctl):
        """Embeddings (lists of floats, in input order) for `texts`, inside `total` seconds. EmbeddingRefused
        when the service answers with one of REFUSAL_STATUSES, BackendError for every other failure."""
        if total <= 0:
            raise BackendError("deadline exceeded")
        ctl = ctl if ctl is not None else _NoCtl()
        attach, detach = getattr(ctl, "attach", None), getattr(ctl, "detach", None)
        deadline = time.monotonic() + total

        def left():
            return max(min(self.timeout, deadline - time.monotonic()), 0.01)

        body = json.dumps({"model": self.model, "input": list(texts)}).encode("utf-8")
        headers = {"Content-Type": "application/json", "Connection": "close"}
        if self.key:
            headers["Authorization"] = "Bearer " + self.key
        raw = sock = conn = resp = None
        try:
            raw = socket.create_connection((self.host, self.port), timeout=left())
            if attach is not None:
                attach(raw)
            sock = raw
            if self.https:
                assert self._ssl is not None  # built in __init__ whenever https is on
                sock = self._ssl.wrap_socket(raw, server_hostname=self.host)
            conn = (http.client.HTTPSConnection if self.https else http.client.HTTPConnection)(self.host, self.port)
            conn.sock = sock
            sock.settimeout(left())
            conn.request("POST", self.path, body=body, headers=headers)
            sock.settimeout(left())
            resp = conn.getresponse()
            if not 200 <= resp.status < 300:  # includes 3xx: redirects are never followed
                if resp.status in REFUSAL_STATUSES:
                    raise EmbeddingRefused(resp.status)  # the body is not read
                raise BackendError("embeddings request failed")
            chunks, size = [], 0
            while not resp.isclosed():  # the response closes the socket itself at the end
                sock.settimeout(left())
                chunk = resp.read(65536)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_RESPONSE or time.monotonic() > deadline:
                    raise BackendError("embeddings response too large or too slow")
                chunks.append(chunk)
            parsed = json.loads(b"".join(chunks).decode("utf-8"))
        except BackendError:
            raise
        except Exception:  # noqa: BLE001 - never leak upstream detail
            raise BackendError("embeddings request failed") from None
        finally:
            if detach is not None:
                detach()
            for thing in (resp, conn, sock, raw):
                try:
                    if thing is not None:
                        thing.close()
                except Exception:  # noqa: BLE001
                    pass
        return self._vectors(parsed, len(texts))

    @staticmethod
    def _vectors(parsed, expected):
        data = parsed.get("data") if isinstance(parsed, dict) else None
        if not isinstance(data, list) or len(data) != expected:
            raise BackendError("unexpected embeddings response")
        rows = []
        for position, item in enumerate(data):
            vec = item.get("embedding") if isinstance(item, dict) else None
            index = item.get("index", position) if isinstance(item, dict) else position
            if (not isinstance(vec, list) or not vec or not isinstance(index, int) or isinstance(index, bool)
                    or any(isinstance(x, bool) or not isinstance(x, (int, float)) for x in vec)):
                raise BackendError("unexpected embeddings response")
            rows.append((index, [float(x) for x in vec]))
        rows.sort(key=lambda r: r[0])
        if [r[0] for r in rows] != list(range(expected)):
            raise BackendError("unexpected embeddings response")
        dims = {len(r[1]) for r in rows}
        if len(dims) != 1:
            raise BackendError("unexpected embeddings response")
        return [r[1] for r in rows]


@register("backend", "embedding")
class EmbeddingBackend(MemoryBackend):
    """Options: path (SQLite file for texts and vectors; parent directories are created;
    ":memory:" for tests), url (base URL of an OpenAI-compatible embeddings API, for example
    http://127.0.0.1:11434/v1), model, key (optional bearer key), writable (default True),
    roles (message roles remember() keeps, default ("user",)), timeout (socket timeout and
    default total budget of one call in seconds, default 10), batch (texts per embeddings
    request, default 32), floor and ceil (the cosine range mapped to scores 0..1), query_prefix and
    document_prefix (text put before every query / every stored text when it is embedded). floor, ceil
    and both prefixes default to the preset of the model (PRESETS), or to 0.40, 0.80 and no prefix with a
    warning for a model that has none. max_readers (read connections, default 8)."""

    tracks_writes = False  # a write is final as soon as remember() returns
    mood_near = True  # by_mood(..., near=text) orders the memories of a mood by their similarity to the text
    # Scores are floor/ceil-mapped relevance: with floor 0.40 and ceil 0.80 a min_score of 0.50 is a cosine
    # of 0.60 (bge-m3, chosen on bench/dev by the balanced rule of bench/dev_eval.py). These two class values
    # are the generic ones; every instance sets its own from the preset of its model (see __init__).
    default_min_score = GENERIC["min_score"]
    # The `relative_score` stage keeps candidates within this share of the best (mapped) score.
    default_relative_ratio = GENERIC["ratio"]
    # The "broad" profile of the `min_score` / `relative_score` stages (recall over precision); per model
    # below, from `bench/dev_eval.py --search --profile broad` (experiments: bench/results/dev/*-broad.md).
    broad_min_score = GENERIC["broad_min_score"]
    broad_relative_ratio = GENERIC["broad_ratio"]
    # Keeps the record fields (see the module docstring); an instance over an old file it may not upgrade
    # (read-only) sets it False.
    stores_fields = True
    # Keeps the recall cues, with a vector each, and searches by them (see the module docstring); an instance over a
    # file without the `cues` table that it may not create (read-only) sets it False.
    stores_cues = True
    cue_search = "vector"  # how this store searches cues (a hybrid store reads it)

    def __init__(self, path, url, model, key=None, writable=True, roles=("user",), timeout=10.0,
                 batch=32, floor=None, ceil=None, query_prefix=None, document_prefix=None,
                 max_readers=MAX_READERS, cue_margin=None, use_cues=True, cue_margin_step=None, fast_scan=False):
        roles = as_roles(roles)
        if not isinstance(model, str) or not model:
            raise ValueError("model must be a non-empty string")
        if key is not None and not isinstance(key, str):
            raise ValueError("key must be a string")
        preset, known = preset_for(model)
        if not known and floor is None and ceil is None:
            self._warn_unknown(model)
        floor = preset["floor"] if floor is None else floor
        ceil = preset["ceil"] if ceil is None else ceil
        query_prefix = preset["query_prefix"] if query_prefix is None else query_prefix
        document_prefix = preset["document_prefix"] if document_prefix is None else document_prefix
        floor, ceil = float(floor), float(ceil)
        if not (math.isfinite(floor) and math.isfinite(ceil) and ceil > floor):
            raise ValueError("ceil must be greater than floor")
        timeout = float(timeout)
        if not timeout > 0:
            raise ValueError("timeout must be positive")
        cue_margin = preset["cue_margin"] if cue_margin is None else cue_margin
        if (isinstance(cue_margin, bool) or not isinstance(cue_margin, (int, float))
                or not 0.0 <= cue_margin <= 0.5):  # NaN fails the comparison too
            raise ValueError("cue_margin must be a number from 0 to 0.5")
        if not isinstance(use_cues, bool):
            raise ValueError("use_cues must be true or false")
        if not isinstance(fast_scan, bool):
            raise ValueError("fast_scan must be true or false")
        for prefix in (query_prefix, document_prefix):
            if not isinstance(prefix, str) or len(prefix) > MAX_PREFIX:
                raise ValueError("a prefix must be a string of at most %d characters" % MAX_PREFIX)
        self.writable = bool(writable)
        self.roles = tuple(roles)
        self.floor, self.ceil = floor, ceil
        # The score lines of this model's scale (the class values are only the generic ones).
        self.default_min_score = preset["min_score"]
        self.default_relative_ratio = preset["ratio"]
        self.broad_min_score = preset["broad_min_score"]
        self.broad_relative_ratio = preset["broad_ratio"]
        self.cue_margin = float(cue_margin)
        step = preset["cue_margin_step"] if cue_margin_step is None else cue_margin_step
        if isinstance(step, bool) or not isinstance(step, (int, float)) or not 0.0 <= step <= 0.1:
            raise ValueError("cue_margin_step must be a number from 0 to 0.1")
        self.cue_margin_step = float(step)
        # The broad line for a memory that has cues (see stages.MinScore); only measured for bge-m3 (bench/chat dev,
        # three and six cues per memory), None for the other presets: they keep their one broad line.
        self.broad_cued_min_score = preset.get("broad_cued_min_score")
        self.use_cues = use_cues
        self.fast_scan = fast_scan
        # numpy, when this store asked for it and it loads; looked for here and never again (module docstring)
        self._np: Any = _numpy() if fast_scan else None
        if fast_scan and self._np is None:
            _log.warning("fast_scan is on but numpy is not installed or does not load: the vectors are scanned "
                         "the plain way")
        self._timeout = timeout
        self._batch = max(1, int(batch))
        self._model = model
        self._query_prefix, self._doc_prefix = query_prefix, document_prefix
        self._http = _Http(url, model, key or None, timeout)
        self._path = str(path)
        self._shared = self._path == ":memory:"  # one connection for everything
        self._lock = threading.Lock()  # the writer (and, for ":memory:", every reader)
        self._closed = False
        self._dim = None
        # Scan cache: ref -> float32 unit vector, loaded on the first search, then kept in step with our
        # own writes. `_cue_vectors` is the same for the cues: ref -> [their vectors, in order], only memories that
        # have some, only held when `use_cues`. `_generation` is the write counter (see the module docstring) the
        # cache is current at. `_cache_lock` guards `_vectors`, `_cue_vectors` and `_generation` (held for a swap
        # or a copy, never for a load); `_load_lock` lets one search load at a time. Order: _lock, then
        # _cache_lock; _load_lock is taken alone (a ":memory:" load takes _lock inside it).
        self._vectors = None
        self._cue_vectors = {}
        self._generation = None
        # The numpy path (`fast_scan`, only when numpy is installed): `_version` counts every change of the cache,
        # `_scan` is the _Scan built from the cache at one version (False: that version cannot be laid out as a
        # matrix), `_scan_version` the version it belongs to. All three are guarded by `_cache_lock`; a _Scan is
        # built outside the lock, from a copy.
        self._version = 0
        self._scan: Any = None
        self._scan_version = -1
        self._cache_lock = threading.Lock()
        self._load_lock = threading.Lock()
        self._qcache = collections.OrderedDict()
        self._qlock = threading.Lock()
        self._shortened = 0  # texts embedded from a cut text; guarded by _count_lock (taken alone, no HTTP in it)
        self._count_lock = threading.Lock()
        self._db = _sqlfile.open_store(self._path, _SCHEMA)
        try:
            self._check_model()
            self._stored = _sqlfile.ensure_fields(self._db, self.writable)  # the field columns the file has
            self.stores_fields = bool(self._stored)
            self.stores_cues = self._cued = _sqlfile.ensure_cues(self._db, self.writable,
                                                                 _sqlfile.CUE_VECTOR_COLUMN)
            self._stamped = bool(self._stored) and _sqlfile.is_stamped(self._db)
        except Exception:
            self._db.close()
            raise
        self._readers = None if self._shared else Readers(lambda: _sqlfile.open_reader(self._path), max_readers)

    @staticmethod
    def _warn_unknown(model):
        """One warning per model name and process: the numbers in use are a guess. No text, no keys."""
        if model in _warned:
            return
        _warned.add(model)
        _log.warning("embedding model %r has no preset: using floor 0.40, ceil 0.80, min_score 0.50 and "
                     "ratio 0.85 (bge-m3 numbers) and no prefixes; these are a guess for this model, calibrate "
                     "them with bench/dev_eval.py --search on your own data (docs/backends.md)", model)

    def _check_model(self):
        """Vectors of two models are not comparable: a store remembers the model that built it."""
        info = dict(self._db.execute("SELECT key, value FROM info").fetchall())
        if "model" in info and info["model"] != self._model:
            raise ValueError("this store was built with another embedding model")
        # The document prefix changes every stored vector too. A store from before this option has no
        # record: if it holds vectors they were made without a prefix. A store without vectors takes the
        # prefix it is opened with.
        if "dim" in info:
            if info.get("document_prefix", "") != self._doc_prefix:
                raise ValueError("this store was built with another document prefix "
                                 "(set document_prefix to the one it was built with)")
        if "dim" in info:
            self._dim = int(info["dim"])
        elif self.writable:
            self._remember_build()
            self._db.commit()

    def _remember_build(self):
        self._db.execute("INSERT OR REPLACE INTO info (key, value) VALUES ('model', ?)", (self._model,))
        self._db.execute("INSERT OR REPLACE INTO info (key, value) VALUES ('document_prefix', ?)", (self._doc_prefix,))

    def _bind_dim(self, dim):
        """Remember the vector size at the first write; a later vector of another size is refused."""
        if self._dim is None:
            self._remember_build()
            self._db.execute("INSERT OR REPLACE INTO info (key, value) VALUES ('dim', ?)", (str(dim),))
            self._dim = dim
        elif self._dim != dim:
            raise BackendError("embedding size differs from the store")

    # ------------------------------------------------------------ embedding

    def _embed(self, texts, total, ctl, prefix=""):
        """Unit vectors for `prefix + text` of each text, in input order. `total` is the whole budget in
        seconds, retries included; None gives every request the default budget (for writes, where the batch
        count is the caller's choice).

        When the service refuses a request (EmbeddingRefused: one of REFUSAL_STATUSES) the texts are not
        failed with it: a refused batch is sent again one text per request, and a refused text again cut to half
        its characters (`text[:len(text) // 2]`), until the service takes it. A text of at most
        MIN_REFUSED_CHARS characters (the prefix not counted) that is still refused means the service itself is
        failing, and the plain BackendError is raised (the write fails, nothing was stored). The caller keeps
        the full text; only what is sent is shorter, so the vector of a cut text stands for its first part
        (`shortened` counts those). Any other failure raises at once, as does a `ctl` that was cancelled
        between two requests ("cancelled") and a budget that ran out ("deadline exceeded")."""
        end = None if total is None else time.monotonic() + total

        def send(group):
            if getattr(ctl, "cancelled", False):
                raise BackendError("cancelled")
            budget = self._timeout if end is None else end - time.monotonic()
            return [_unit(v) for v in self._http.embed([prefix + t for t in group], budget, ctl)]

        def send_one(text, refused):
            """The vector of one text; `refused` when this very text was already refused at full length."""
            cut = False
            while True:
                if refused:
                    if len(text) <= MIN_REFUSED_CHARS:
                        raise BackendError("embeddings request failed")
                    text, cut = text[:len(text) // 2], True
                try:
                    vec = send([text])[0]
                except EmbeddingRefused:
                    refused = True
                    continue
                if cut:
                    with self._count_lock:
                        self._shortened += 1
                return vec

        out: list[Any] = []
        for start in range(0, len(texts), self._batch):
            chunk = texts[start:start + self._batch]
            try:
                out.extend(send(chunk))
            except EmbeddingRefused:
                if len(chunk) == 1:
                    out.append(send_one(chunk[0], True))
                else:
                    out.extend(send_one(t, False) for t in chunk)
        return out

    @property
    def shortened(self):
        """How many texts were embedded from a cut text since this backend was opened (see `_embed`)."""
        with self._count_lock:
            return self._shortened

    def _query_vector(self, query, total, ctl):
        with self._qlock:
            cached = self._qcache.get(query)
            if cached is not None:
                self._qcache.move_to_end(query)
                return cached
        vec = self._embed([query], total, ctl, self._query_prefix)[0]
        with self._qlock:
            self._qcache[query] = vec
            while len(self._qcache) > QUERY_CACHE:
                self._qcache.popitem(last=False)
        return vec

    # ------------------------------------------------------------ writing

    def put(self, text, ref=None, date=None, timeout=None, ctl=None, fields=None, cues=None):
        """Store one memory text as it is and return its ref (an existing ref is replaced, its fields and cues
        too: a put without fields or cues clears them)."""
        item = {"text": text, "ref": ref, "date": date, "fields": fields, "cues": cues}
        return self.put_many([item], timeout=timeout, ctl=ctl)[0]

    def put_many(self, items, timeout=None, ctl=None):
        """Store several memories with batched embedding requests and return their refs.

        Each item is a text, a (text, ref, date) tuple (ref and date optional) or a dict with
        "text" and optionally "ref", "date", "fields" (a dict of model.FIELDS) and "cues" (1 to 6 short strings,
        model.clean_cues; text and tuple items have neither). All embeddings, the cues' too, are fetched before
        anything is written, so a failing endpoint leaves the store unchanged. A text the endpoint refuses is
        embedded from a shorter beginning of it and stored in full (see `_embed`); only a text it keeps refusing
        fails the write."""
        require_writable(self)
        rows = [parse_record(i) for i in items]
        if not rows:
            return []
        cues = [item_cues(i) for i in items]
        vectors, cue_vectors = self._embed_with_cues([r[0] for r in rows], cues, timeout, ctl)
        self._store([(ref, text, date, vec, fields, own, own_vectors)
                     for (text, ref, date, fields), vec, own, own_vectors in zip(rows, vectors, cues, cue_vectors)])
        return [r[1] for r in rows]

    def _embed_with_cues(self, texts, cues, timeout, ctl):
        """(vectors of the texts, [vectors of the cues of each text]) with the document prefix: the cue texts
        follow the memory texts in the same batched requests."""
        flat = list(texts) + [cue for group in cues for cue in group]
        vectors = self._embed(flat, timeout, ctl, self._doc_prefix)
        rest = iter(vectors[len(texts):])
        return vectors[:len(texts)], [[next(rest) for _ in group] for group in cues]

    def set_cues(self, ref, cues, timeout=None, ctl=None):
        """Replace the recall cues of the stored memory `ref` with `cues` (an empty list or None removes them).
        Only the new cues are embedded (one request, before anything is written, so a failing endpoint leaves the
        store unchanged); the text, its vector, date and fields stay. True when the memory exists, False (nothing
        embedded, nothing changed) when it does not."""
        require_writable(self)
        if not self.stores_cues:
            raise PermissionError("this store keeps no recall cues")
        cues = cue_list(cues)
        with self._read() as db:
            if db.execute("SELECT 1 FROM memories WHERE ref = ?", (ref,)).fetchone() is None:
                return False
        vectors = self._embed(cues, timeout, ctl, self._doc_prefix) if cues else []
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")  # the file's write lock: the counter read below is exact
            try:
                if self._db.execute("SELECT 1 FROM memories WHERE ref = ?", (ref,)).fetchone() is None:
                    self._db.rollback()
                    return False  # deleted while the cues were being embedded
                if vectors:
                    self._bind_dim(len(vectors[0]))
                    if any(len(vec) != self._dim for vec in vectors):
                        raise BackendError("embedding size differs from the store")
                before = _generation(self._db)
                self._db.execute("INSERT OR REPLACE INTO info (key, value) VALUES ('gen', ?)", (str(before + 1),))
                _sqlfile.replace_cues(self._db, ref, cues, vectors)
                self._db.commit()
            except BaseException:
                self._db.rollback()
                raise
            self._apply(before, (), (), [(ref, vectors)])
        return True

    def set_fields(self, ref, changes, timeout=None, ctl=None):
        """Change the named record fields of the stored memory `ref`: a string sets one, None removes it (see
        base.py). The text, vector, date and cues stay, and the embeddings endpoint is not called (no vector depends
        on a field, so the scan cache stays as it is). True when the memory exists, False (nothing changed) when it
        does not. PermissionError on a read-only store or one whose file has no field columns."""
        require_writable(self)
        if not self.stores_fields:
            raise PermissionError("this store keeps no record fields")
        changes = field_changes(changes)
        with self._lock:
            with self._db:
                return _sqlfile.update_fields(self._db, ref, changes)

    def _store(self, rows):
        """Write `rows` ((ref, text, date, vector, fields, cues, cue vectors), at least one) in one transaction
        and bring the cache along."""
        now = int(time.time())
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")  # the file's write lock: the counter read below is exact
            try:
                self._bind_dim(len(rows[0][3]))
                if any(len(vec) != self._dim for row in rows for vec in row[6]):
                    raise BackendError("embedding size differs from the store")
                before = _generation(self._db)
                self._db.execute("INSERT OR REPLACE INTO info (key, value) VALUES ('gen', ?)", (str(before + 1),))
                for ref, text, date, vec, fields, cues, cue_vecs in rows:
                    self._db.execute(
                        "INSERT OR REPLACE INTO memories (ref, text, created_at, date, vector, %s) "
                        "VALUES (?, ?, ?, ?, ?, %s)" % (_sqlfile.FIELD_LIST, _sqlfile.FIELD_MARKS),
                        (ref, text, now, date, vec.tobytes()) + _sqlfile.field_values(fields),
                    )
                    _sqlfile.replace_cues(self._db, ref, cues, cue_vecs)
                self._db.commit()
            except BaseException:
                self._db.rollback()
                raise
            self._apply(before, [(row[0], row[3]) for row in rows], (), [(row[0], row[6]) for row in rows])

    def _apply(self, before, upserts, removed, cue_upserts=()):
        """Bring the cache along with a write that took the counter from `before` to `before + 1`. A cache
        that was not at `before` (not loaded, or behind another writer) is left for the next search to reload.
        `cue_upserts` is [(ref, [cue vectors])] for every memory written, an empty list clearing the old ones."""
        with self._cache_lock:
            if self._vectors is not None and self._generation == before:
                for ref, vec in upserts:
                    self._vectors[ref] = vec
                if self.use_cues:
                    for ref, vecs in cue_upserts:
                        if vecs:
                            self._cue_vectors[ref] = list(vecs)
                        else:
                            self._cue_vectors.pop(ref, None)
                for ref in removed:
                    self._vectors.pop(ref, None)
                    self._cue_vectors.pop(ref, None)
                self._generation = before + 1
                self._changed()

    def delete(self, ref):
        """Remove one memory and its cues. True when it existed."""
        require_writable(self)
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                before = _generation(self._db)
                self._db.execute("DELETE FROM cues WHERE ref = ?", (ref,))
                cur = self._db.execute("DELETE FROM memories WHERE ref = ?", (ref,))
                deleted = cur.rowcount > 0
                if deleted:
                    self._db.execute("INSERT OR REPLACE INTO info (key, value) VALUES ('gen', ?)", (str(before + 1),))
                self._db.commit()
            except BaseException:
                self._db.rollback()
                raise
            if deleted:
                self._apply(before, (), (ref,))
            return deleted

    def remember(self, messages, timeout=None, ctl=None):
        """Keep the messages whose role is in `roles`. Returns a receipt id, or None when
        nothing matched (nothing was embedded or stored). Like put_many, it stores every message in full even
        when the endpoint made it embed a shorter beginning of one."""
        require_writable(self)
        today = _today()
        kept = kept_messages(messages, self.roles, today)
        if not kept:
            return None
        receipt = new_receipt()
        texts = [content for _, content, _ in kept]
        if any(not isinstance(t, str) or not t.strip() for t in texts):
            raise ValueError("a memory text must be a non-empty string")
        kept_fields = [message_fields(messages[index]) for index, _, _ in kept]
        kept_cues = [message_cues(messages[index]) for index, _, _ in kept]
        vectors, cue_vectors = self._embed_with_cues(texts, kept_cues, timeout, ctl)
        self._store([(receipt_ref(receipt, index), content, date, vec, fields, cues, cue_vecs)
                     for (index, content, date), vec, fields, cues, cue_vecs
                     in zip(kept, vectors, kept_fields, kept_cues, cue_vectors)])
        return receipt

    # ------------------------------------------------------------ reading

    @contextlib.contextmanager
    def _read(self, deadline=None):
        """A connection to read with, used by this thread alone until the block ends: a pooled reader, or
        for ":memory:" the one connection under the lock. Never waits for a write on a file database."""
        if deadline is None:
            deadline = time.monotonic() + DEFAULT_BUDGET
        if self._closed:
            raise BackendError("the store is closed")
        if self._shared:
            if not self._lock.acquire(timeout=max(0.0, deadline - time.monotonic())):
                raise BackendError("the store is busy")
            try:
                yield self._db
            finally:
                self._lock.release()
            return
        assert self._readers is not None  # None only for the shared in-memory store, handled above
        conn = self._readers.acquire(deadline)
        try:
            yield conn
        finally:
            self._readers.release(conn)

    def count(self):
        return _sqlfile.count(self._read)

    def items(self):
        """Iterate (ref, text, date) over everything stored, oldest first."""
        return _sqlfile.items(self._read)

    # ------------------------------------------------------------ audiences

    @property
    def checks_audience(self):
        """True once the store was stamped (stamp_audience, set_audience): the recall stage
        `record_audience` then reads the audience of each record. A record without one counts as "owner"."""
        return self._stamped

    def stamp_audience(self, level):
        """The first time it is called on a store: give every memory without an audience `level` and
        remember that the store was stamped (info row `audience_stamp`). Later calls do nothing. Only a
        writable store that has the field columns can be stamped; on any other this does nothing. Returns
        how many memories got the level."""
        _sqlfile.check_level(level)
        if self._stamped or not (self.writable and self._stored):
            return 0
        with self._lock:
            if self._stamped:
                return 0
            changed = _sqlfile.stamp(self._db, level)
            self._stamped = True
        return changed

    def set_audience(self, level, only_missing=True):
        """Give the memories `level` as their audience: only those without one (`only_missing`), or every
        memory. Also marks the store stamped. Returns how many memories changed; 0, and nothing done, on a
        store that is read-only or has no field columns."""
        _sqlfile.check_level(level)
        if not (self.writable and self._stored):
            return 0
        with self._lock:
            changed = _sqlfile.restamp(self._db, level, only_missing)
            self._stamped = True
        return changed

    def records(self):
        """Iterate {"ref", "text", "date", "fields"} over everything stored, in the order of items(); a memory
        that has recall cues also has "cues": [the texts, in order]."""
        return iter(_sqlfile.record_rows(self._read, self._stored, cued=self._cued))

    def record(self, ref):
        """{"ref", "text", "date", "fields"} of one memory (and "cues" when it has some); KeyError when it is
        not stored."""
        rows = _sqlfile.record_rows(self._read, self._stored, ref, self._cued)
        if not rows:
            raise KeyError(ref)
        return rows[0]

    def refs(self):
        """Iterate (ref, date or None) over every memory, ordered by ref, without texts or vectors.
        Read in batches by key with the connection released in between, so deleting while iterating is safe."""
        yield from _sqlfile.iter_refs(self._read, SCAN_BATCH)

    def receipt_refs(self, receipt):
        """The refs remember() stored for `receipt` (named "<receipt>-<index>"); a memory deleted since is absent."""
        return _sqlfile.receipt_refs(self._read, receipt)

    def dated(self, start, end, limit, timeout=None, ctl=None):
        """The memories whose day lies in `start`..`end` ("YYYY-MM-DD", both included), newest day first, a tie in
        the order of the ref, at most `limit` (1 to 50), as Hit objects with a score of 0.0 (see base.py). One SQL
        statement over the day columns of the memories table; no vector is read and the embeddings endpoint is not
        called. BackendError when out of time or cancelled."""
        start, end, limit = dated_args(start, end, limit)
        budget = self._timeout if timeout is None else max(0.0, float(timeout))
        rows = _sqlfile.dated_rows(self._read, self._stored, start, end, limit, budget, ctl)
        return [make_hit(ref, 0.0, text, date, {}, fields) for ref, text, date, fields in rows]

    def by_mood(self, mood, limit, timeout=None, ctl=None, near=None):
        """The memories whose field `mood` equals `mood`, newest day first (a memory without a day after those with
        one), a tie in the order of the ref, at most `limit` (1 to 50), as Hit objects with a score of 0.0 (see
        base.py). One SQL statement over the mood and day columns; no vector is read and the embeddings endpoint is
        not called. A file without the `mood` column answers []. BackendError when out of time or cancelled.

        With `near` (a text of 1 to MAX_NEAR characters; `mood_near` is True) the memories of the mood come in the
        order of their similarity to it, highest first, a tie newest day first and then the ref, and the Hit.score
        is that similarity: what find(near) would score the memory (the same query vector, from the query cache, so
        a text that was just searched for costs no second embeddings request, and the memory's vector and cue
        vectors scored by `_cosine`, the rule find() uses; the order is that of the cosine itself, so it holds below
        `floor` too, where every score is 0.0). ONE statement lists the newest MAX_MOOD_SCAN memories of
        the mood, the vectors come from the cache as find() gets them; a memory whose vector is missing comes last
        with a score of 0.0. BackendError when `near` cannot be embedded, its vector is not of the store's size,
        time runs out or the call is cancelled: never a partial or differently ordered answer. A text of blanks
        only has nothing to be close to: it is answered as no `near` is, and a mood with no memory is answered []
        without an embeddings request."""
        mood, limit = mood_args(mood, limit)
        near = near_arg(near)
        budget = self._timeout if timeout is None else max(0.0, float(timeout))
        if near is None or not near.strip():
            rows = _sqlfile.mood_rows(self._read, self._stored, mood, limit, budget, ctl)
            return [make_hit(ref, 0.0, text, date, {}, fields) for ref, text, date, fields in rows]
        deadline = time.monotonic() + budget
        rows = _sqlfile.mood_rows(self._read, self._stored, mood, MAX_MOOD_SCAN, budget, ctl)
        if not rows:
            return []
        left = deadline - time.monotonic()
        if left <= 0:
            raise BackendError("deadline exceeded")
        qvec = self._query_vector(near, left, ctl)
        snapshot, cues, _version = self._loaded(deadline, self.use_cues)
        vectors = dict(snapshot)
        # (memory has no vector, minus the cosine, position in the listing: its own order is the tie order). The order
        # is the cosine itself, not the score: below `floor` every score is 0.0, and the closest is still the closest.
        scored = []
        for at, (ref, _text, _date, _fields) in enumerate(rows):
            if time.monotonic() > deadline:
                raise BackendError("deadline exceeded")
            if getattr(ctl, "cancelled", False):
                raise BackendError("cancelled")
            vec = vectors.get(ref)
            if vec is None:
                scored.append((True, 0.0, at))
                continue
            if len(vec) != len(qvec):
                raise BackendError("embedding size differs from the store")
            scored.append((False, -self._cosine(qvec, vec, cues.get(ref))[0], at))
        scored.sort()
        return [make_hit(rows[at][0], 0.0 if missing else self._score(-rest), rows[at][1], rows[at][2], {},
                         rows[at][3])
                for missing, rest, at in scored[:limit]]

    def read(self, ref, timeout=None, ctl=None):
        with self._read() as db:
            row = db.execute("SELECT text FROM memories WHERE ref = ?", (ref,)).fetchone()
        if row is None:
            raise KeyError(ref)
        return row[0]

    def _changed(self):
        """The cache is no longer what it was (call with `_cache_lock` held): a _Scan built from it is dropped."""
        self._version += 1
        self._scan = None

    def _current(self, generation, cues):
        """([(ref, vector)], {ref: [cue vectors]}, version) from the cache when it is at `generation` or newer,
        else None. The cue vectors are only copied out when `cues` is true (else {}). `version` names this state
        of the cache (see `_fast`)."""
        with self._cache_lock:
            if self._vectors is not None and self._generation >= generation:
                return list(self._vectors.items()), (dict(self._cue_vectors) if cues else {}), self._version
        return None

    def _fast(self, snapshot, cues, version):
        """The _Scan for the copy of the cache (`snapshot`, `cues`, taken at `version` with the cue vectors when
        the store searches by cues), or None when the search has to scan the plain way: the store did not ask
        for numpy (`fast_scan`) or it is not installed, the store is empty, or its vectors do not all have one
        length. Built once per version
        and kept; a search that finds the cache has moved on builds one for its own copy and does not keep it."""
        if self._np is None or not snapshot:
            return None
        with self._cache_lock:
            if self._scan_version == version and self._scan is not None:
                return self._scan or None
        try:
            scan: Any = _Scan(self._np, version, snapshot, cues)
        except (ValueError, MemoryError):
            scan = False
        with self._cache_lock:
            if self._version == version and not self._closed:
                self._scan, self._scan_version = scan, version
        return scan or None

    def _snapshot(self, deadline=None):
        """[(ref, vector)] of the whole store (the text vectors only)."""
        return self._loaded(deadline, False)[0]

    def _loaded(self, deadline, cues):
        """([(ref, vector)], {ref: [cue vectors, in order]}, version) of the whole store; the second is {} unless
        `cues` (and the store was opened with use_cues), the third names this state of the cache (see `_fast`).
        Loads the cache on first use and again when another writer
        has written since (see the module docstring); the load runs on a reader connection, without the
        writer's lock, and one search loads while the others wait for it."""
        with self._read(deadline) as db:
            generation = _generation(db)
        found = self._current(generation, cues)
        if found is not None:
            return found
        with self._load_lock:
            found = self._current(generation, cues)  # the search that held the load lock did it
            if found is not None:
                return found
            loaded_cues: dict[str, list[Any]] = {}
            with self._read(deadline) as db:
                db.execute("BEGIN")  # one snapshot for the counter and the vectors
                try:
                    loaded_at = _generation(db)
                    loaded = {ref: _blob_to_vector(blob)
                              for ref, blob in db.execute("SELECT ref, vector FROM memories")}
                    if self._cued and self.use_cues:
                        for ref, blob in db.execute("SELECT ref, vector FROM cues ORDER BY ref, n"):
                            loaded_cues.setdefault(ref, []).append(_blob_to_vector(blob))
                finally:
                    db.rollback()
            with self._cache_lock:
                if self._closed:
                    raise BackendError("the store is closed")
                if self._vectors is None or loaded_at > self._generation:
                    self._vectors, self._cue_vectors, self._generation = loaded, loaded_cues, loaded_at
                    self._changed()
                return list(self._vectors.items()), (dict(self._cue_vectors) if cues else {}), self._version

    def _score(self, cosine):
        return clamp01((cosine - self.floor) / (self.ceil - self.floor))

    @staticmethod
    def _cue_cosine(qvec, vectors):
        """The mean of the two highest cosines between the query and the cue vectors of one memory (one cue:
        that one)."""
        best = heapq.nlargest(2, (_sumprod(qvec, vec) for vec in vectors))
        return sum(best) / len(best)

    def _cosine(self, qvec, vec, owned):
        """(cosine, through_a_cue) of one memory for the query vector `qvec`: the cosine of its text vector `vec`, or
        the cosine of its cues (`owned`, its cue vectors, or nothing) when that is higher. The one rule of find()
        and of by_mood() with `near`."""
        cosine = _sumprod(qvec, vec)
        if owned:
            # more cues, more chances that two of them match by accident: the bar rises with each
            # cue beyond the third
            cue = (self._cue_cosine(qvec, owned) - self.cue_margin
                   - self.cue_margin_step * max(0, len(owned) - FREE_CUES))
            if cue > cosine:
                return cue, True
        return cosine, False

    def find(self, query, limit, timeout=None, ctl=None):
        """Up to `limit` hits, best first; memories at or below `floor` cosine are left out.
        BackendError when the endpoint fails or the budget runs out (never a partial ranking)."""
        total = self._timeout if timeout is None else max(0.0, float(timeout))
        deadline = time.monotonic() + total
        if not isinstance(query, str) or not query.strip() or limit < 1:
            return []
        qvec = self._query_vector(query, total, ctl)
        snapshot, cues, version = self._loaded(deadline, self.use_cues)
        if snapshot and len(snapshot[0][1]) != len(qvec):
            raise BackendError("embedding size differs from the store")
        scan = self._fast(snapshot, cues, version)
        if scan is not None:
            # numpy picks the few memories that can be among the best; the loop below scores those, the same way
            if time.monotonic() > deadline:
                raise BackendError("deadline exceeded")
            rough, margin = scan.rough(qvec, self.cue_margin, self.cue_margin_step)
            snapshot = [(scan.refs[at], scan.vectors[at]) for at in scan.worth_scoring(rough, margin, limit)]
            cues = scan.cues
        scored = []
        via = set()  # the memories whose cosine comes from their cues
        for start in range(0, len(snapshot), SCORE_CHECK_EVERY):
            if time.monotonic() > deadline:
                raise BackendError("deadline exceeded")
            for ref, vec in snapshot[start:start + SCORE_CHECK_EVERY]:
                cosine, through = self._cosine(qvec, vec, cues.get(ref))
                if through:
                    via.add(ref)
                scored.append((cosine, ref))
        return self._top_hits(scored, limit, deadline, via, cues)

    def neighbours(self, ref, limit, timeout=None, ctl=None):
        """Up to `limit` memories most similar to the stored memory `ref`, best first, never `ref` itself.

        Works on the stored vectors only (no embeddings request): the same cosine and the same score mapping
        as find(), so a score here means what it means there; memories at or below `floor` cosine are left
        out. [] for a ref that is not stored. BackendError when the budget runs out or `ctl` was cancelled
        (never a partial ranking). Costs one pass over the stored vectors."""
        total = self._timeout if timeout is None else max(0.0, float(timeout))
        deadline = time.monotonic() + total
        if not isinstance(ref, str) or limit < 1:
            return []

        def check():
            if time.monotonic() >= deadline:
                raise BackendError("deadline exceeded")
            if getattr(ctl, "cancelled", False):
                raise BackendError("cancelled")

        check()
        fast = self._np is not None
        snapshot, cues, version = self._loaded(deadline, fast and self.use_cues)
        scan = self._fast(snapshot, cues, version)
        if scan is not None:
            # numpy picks the few memories that can be among the nearest; the loop below scores those, the same way
            at = scan.position.get(ref)
            if at is None:
                return []
            own = scan.vectors[at]
            rough, margin = scan.rough(own)
            check()
            picked = scan.worth_scoring(rough, margin, limit, skip=at)
            snapshot = [(scan.refs[i], scan.vectors[i]) for i in picked]
        else:
            own = next((vec for key, vec in snapshot if key == ref), None)
            if own is None:
                return []
        scored = []
        for start in range(0, len(snapshot), SCORE_CHECK_EVERY):
            check()
            for key, vec in snapshot[start:start + SCORE_CHECK_EVERY]:
                if key != ref and len(vec) == len(own):
                    scored.append((_sumprod(own, vec), key))
        return self._top_hits(scored, limit, deadline)

    def _top_hits(self, scored, limit, deadline=None, via=(), cued=()):
        """The `limit` best of `scored` ([(cosine, ref)]) above the floor, as hits with their text. A ref in `via`
        owes its cosine to a recall cue: its hit has meta "via" = "cue"."""
        best = [(c, r) for c, r in heapq.nlargest(limit, scored) if self._score(c) > 0.0]
        texts = self._texts([r for _, r in best], deadline)
        hits = []
        for cosine, ref in best:
            if ref in texts:  # deleted by another connection between scan and fetch: skip
                text, date, fields = texts[ref]
                meta = {"cosine": cosine, "via": "cue"} if ref in via else {"cosine": cosine}
                if ref in cued:  # a memory that has cues (searched by them): see broad_cued_min_score
                    meta["cued"] = True
                hits.append(make_hit(ref, self._score(cosine), text, date, meta, fields))
        return hits

    def _texts(self, refs, deadline=None):
        out = {}
        with self._read(deadline) as db:
            for start in range(0, len(refs), SCAN_BATCH):
                chunk = refs[start:start + SCAN_BATCH]
                for ref, text, date, *values in db.execute(
                    "SELECT ref, text, date%s FROM memories WHERE ref IN (%s)"
                    % (_sqlfile.field_columns(self._stored), ",".join("?" * len(chunk))), chunk
                ):
                    out[ref] = (text, date, _sqlfile.fields_of(values))
        return out

    # ------------------------------------------------------------ lifecycle

    def health(self, timeout=2.0):
        """True when the store is open and readable. The embeddings endpoint is not called."""
        try:
            with self._read(time.monotonic() + max(0.0, float(timeout))) as db:
                return not self._closed and db.execute("SELECT 1").fetchone()[0] == 1
        except Exception:  # noqa: BLE001 - health never raises
            return False

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._db.close()
        with self._cache_lock:
            self._vectors = None
            self._cue_vectors = {}
            self._changed()
        if self._readers is not None:
            self._readers.close()
