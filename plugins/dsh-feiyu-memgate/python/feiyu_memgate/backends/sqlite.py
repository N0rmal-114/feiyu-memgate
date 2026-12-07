"""SQLite backend: a model-free store in one file, searched by shared wording.

What it is: every memory is kept verbatim in a `memories` table, and an inverted index
of terms (`tidy.terms`, scheme 3: a run of Latin letters, digits or another alphabet is one whole word;
Chinese, Japanese and Korean text is cut into every pair of adjacent characters plus every single Han
ideograph, so it needs no word segmentation) finds the memories that share wording with a query.
Candidates are scored by IDF-weighted containment: the weight of the query's terms
the memory holds divided by the weight of all the query's terms, 0..1, where a term's weight is
its BM25 inverse document frequency in this store (`tidy.idf_weight`; the index itself says how
many memories hold each term), and a whole word counts once for each pair of adjacent characters in it
(`tidy.term_factor`). A term that most memories contain counts for little, a rare one
for a lot. Nothing but the standard library: no vector model, no service.

What it is not: it does not understand meaning. A paraphrase that shares no wording
with the query is not found, and scores are keyword overlap, not semantic similarity,
so the backend declares its own `default_min_score` (0.30, chosen on the development set in
bench/dev with bench/dev_eval.py). It is a good fit for small and medium personal stores (thousands
of memories); at most `max_candidates` memories are scored per query.

Concurrency: one guarded writer connection (writes are serialised by a lock) and a bounded
pool of reader connections (`max_readers`, default 16), so searches run in parallel and do not
queue behind each other or behind a write (file databases use WAL). A ":memory:" database cannot
be shared between connections, so it falls back to the one connection under the lock. close()
closes every connection (Windows cannot delete a database file that is still open).

Deadlines: find() stops its SQL when the time is up or the call is cancelled (a progress handler
checks both), it does not just notice afterwards. What comes back after running out of time:
- out of time while collecting candidates: nothing was scored, so BackendError is raised;
- out of time while scoring: the best hits scored so far are returned (candidates are scored
  best-first, so this is the best of what was reachable);
- cancelled (ctl.cancelled, or ctl.on_cancel fired): BackendError, the caller is gone anyway.

Work per find is bounded whatever the query length: the query is cut once, candidates are
collected from the rarest of its terms first (document frequency comes from the index itself),
at most `max_postings` index rows are read and at most `max_candidates` memories are scored. The
document frequency of a term is counted exactly up to DF_PROBE memories and a more common term
counts as DF_PROBE (its weight is then a little too high, which only matters for stores far
above DF_PROBE memories); the store size N in the weights is the exact row count.

Scoring from the index: the index rows of a memory are the terms of its text, so the rows read to collect the
candidates already say which of the query's terms each candidate holds. A candidate's score is computed from
them and its text is not cut again; its cues are read and cut only when a cue's index row led to it (a memory
no such row led to has no cue sharing a term with the query). The rows of a term that did not fit in
`max_postings` (a large store and a common word) say nothing about the candidates they did not reach, so for
those terms the index is asked about the candidates alone, `SCORE_BATCH` of them at a time: one seek per term
and candidate, far fewer rows than the term has. Only when more than INDEX_LOOKUP_TERMS terms are left like
that are the texts and cues of every candidate cut, as they always were; so are those of a read-only store of
an older index scheme. The hits are the same either way, to the last bit: same terms, same weights, same sum.
The index rows and the texts are read by separate statements, so another connection may write in between: the
search reads the connection's `PRAGMA data_version` before the first index row and again after the last read
of each batch, and a batch read after a change (and every later one) is scored by cutting what it read, the
way it always was. A score therefore always belongs to the text and cues it is returned with.

Index versions (info row `gram_scheme`): "1" bigrams only and "2" bigrams plus single Han ideographs, both in
the table `grams`; "3" the terms of `tidy.terms`, in the table `terms`. A writable open of an older store
migrates it once, in one transaction: `grams` is replaced by a tombstone, a table with the single column
`moved_to_terms`, so that an older version opening the file fails instead of finding nothing; then the `terms`
table is built from the stored texts (read in batches, never all at once) on the pages the old index gave
back, and the marker is set to "3". A migration that fails leaves the store as it was. After it the store
can no longer be opened by an older version. A read-only open does not migrate: it searches the old `grams`
table with the cut of its own scheme (2 or 1). A marker newer than this code knows is refused with a
BackendError.

Record fields: the `memories` table also has a nullable TEXT column for each of model.FIELDS (speaker,
about, channel, audience, origin, event_date, kind, mood, superseded_by). `put` and the messages of `remember` (key
"fields") may carry them; `find` returns them in `Hit.fields`, `records()` / `record(ref)` return them with
the memory. A store made before they existed gets the columns when it is opened writable (and `info`
record_version "2"); opened read-only it is left alone, answers without fields and `stores_fields` is
False. The last field, `superseded_by` (the ref of the memory that replaced this one), was added later: a file
without that column gets it the same way, and a read-only one keeps all the fields it had and has no marks.
`set_fields(ref, changes)` changes named fields of one memory and nothing else (base.py). Today's
`INSERT OR REPLACE INTO memories (ref, text, created_at, date) ...` still works on the new table (the row then has
no fields).

Recall cues (`stores_cues`): the table `cues (ref, n, text)`, one row per cue in order, made when a file is opened
writable and lacks it (no `info` marker changes: an older version ignores the table). `put` (cues=...) and the
messages of `remember` (key "cues") keep it in step inside the transaction they already use; replacing a ref
replaces its cues (none given: the old ones go) and `delete` removes them. `records()` / `record(ref)` return them
as "cues". A read-only open of a file without the table has no cues and `stores_cues` is False.

Searching by cues: the terms of every cue are indexed apart from the text's, in the table `cue_terms (term, ref, n)`
(n is the cue's place in its memory) with an index by ref, created together with `cues` by a writable open that
finds it missing. A file written before it existed (it has cues and no `cue_terms` rows) gets them filled in on the
next writable open, in one transaction; `put`, `remember` and `delete` keep the table in step. A read-only open of
a file without `cue_terms`, and a read-only store of an index scheme older than 3, search the text alone. The
document frequency of a query term counts the memories whose text holds it plus the cues that hold it (each table
counted up to DF_PROBE, the sum capped at DF_PROBE), out of memories plus cues; with no cue in the store this is
the number described above. The postings of a term come from both tables (a cue posting leads to its memory) and
`max_postings`, `max_candidates` and the deadline hold for the two together. A memory with cues scores
`max(text score, best cue score - cue_margin)`, a cue's score being the same containment as a text's; a hit that
owes its score to a cue has `Hit.meta["via"] = "cue"`. Options: `cue_margin` (0 to 0.5, default 0.0) and
`use_cues` (default True; False searches the text alone).

Audiences: `stamp_audience(level)` gives every memory without an audience `level` the first time it is called
and records that in `info` (row `audience_stamp`); from then on `checks_audience` is True and the `record_audience`
recall stage drops a memory narrower than its client, a memory without an audience counting as "owner".
`set_audience(level, only_missing)` is the deliberate way to change it later (the `restamp` command).
"""
import contextlib
import json
import sqlite3
import threading
import time
from typing import Any

from ..core.tidy import PreparedQuery, gram_weights, terms
from ..errors import BackendError
from ..model import Hit, clean_fields
from ..registry import register
from . import _sqlfile
from ._sqlfile import SCAN_BATCH
from ._sqlfile import Readers as _Readers  # noqa: F401 - the pool lives in _sqlfile, shared with the embedding backend
from .base import (DEFAULT_BUDGET, MemoryBackend, as_roles, cue_list, cue_search_options, dated_args, field_changes,
                   make_hit, message_cues, message_date, message_fields, new_receipt, new_ref, receipt_ref,
                   mood_args, near_arg, require_writable)
from .base import today as _today

MAX_QUERY_GRAMS = 600  # distinct query grams looked at (their document frequency is probed)
DF_PROBE = 500  # document frequency is counted up to this many postings per gram
SCORE_BATCH = 200  # memories fetched per step while scoring (the deadline is checked between steps)
# Query terms whose index rows were not read to the end are looked up in the index for the candidates alone,
# one seek per term and candidate, when there are at most this many of them (texts and cues counted apart);
# with more, cutting the candidates' texts costs about the same and that is what the store does.
INDEX_LOOKUP_TERMS = 32
PROGRESS_OPS = 20000  # SQLite virtual-machine steps between two looks at the deadline

# The index tables are not part of this script: which one a file has depends on its marker (see _open_scheme).
_SCHEMA = _sqlfile.memories_table() + """CREATE INDEX IF NOT EXISTS memories_by_created ON memories (created_at);
""" + _sqlfile.INFO_TABLE
# The index of scheme 3, one statement each (a transaction may not run a script).
_TERMS_TABLE = ("""CREATE TABLE IF NOT EXISTS terms (
    term TEXT NOT NULL,
    ref TEXT NOT NULL,
    PRIMARY KEY (term, ref)
) WITHOUT ROWID""", "CREATE INDEX IF NOT EXISTS terms_by_ref ON terms (ref)")
# The terms of the recall cues (scheme 3 only), one row per cue that holds the term (n: the cue's place).
_CUE_TERMS_TABLE = ("""CREATE TABLE IF NOT EXISTS cue_terms (
    term TEXT NOT NULL,
    ref TEXT NOT NULL,
    n INTEGER NOT NULL,
    PRIMARY KEY (term, ref, n)
) WITHOUT ROWID""", "CREATE INDEX IF NOT EXISTS cue_terms_by_ref ON cue_terms (ref)")
# What the index holds (info row gram_scheme): "1" bigrams only and "2" bigrams and Han unigrams, both in the
# table `grams` (stores of older versions); "3" the terms of tidy.terms, in the table `terms`.
GRAM_SCHEME = "3"
_OLD_SCHEMES = ("1", "2")


# Why the rows come back as one JSON value: the sqlite3 module lets go of the GIL at every row it steps,
# and with several threads searching at once each of those hand-overs can wait a whole GIL switch
# interval. One row per statement keeps parallel searches parallel.


class _Run:
    """The deadline and cancellation of one find(), as the SQL progress handler and the scoring
    loop see them."""

    def __init__(self, deadline, ctl):
        self.deadline = deadline
        self._ctl = ctl
        self._stop = threading.Event()
        on_cancel = getattr(ctl, "on_cancel", None)
        if callable(on_cancel):
            on_cancel(self._stop.set)

    @property
    def cancelled(self):
        return self._stop.is_set() or bool(getattr(self._ctl, "cancelled", False))

    def time_up(self):
        return time.monotonic() > self.deadline

    def should_stop(self):
        return self.cancelled or self.time_up()

    def progress(self):
        return 1 if self.should_stop() else 0  # non-zero makes SQLite abort the statement


@register("backend", "sqlite")
class SQLiteBackend(MemoryBackend):
    """Options: path (the database file; parent directories are created; ":memory:" for
    tests), writable (default True), roles (message roles remember() keeps, default
    ("user",)), max_candidates (memories scored per query, default 2000), max_postings
    (index rows read per query, default 20000), max_readers (read connections, default 16), cue_margin (how much
    lower than a text match a match through a recall cue counts, 0 to 0.5, default 0.0), use_cues (search by the
    recall cues, default True)."""

    # A write is final as soon as remember() returns.
    tracks_writes = False
    # Scores are IDF-weighted keyword overlap: the gateway's min_score stage starts from this. Both numbers
    # were chosen on bench/dev (160 memories, 110 questions) by the fixed balanced rule of bench/dev_eval.py.
    default_min_score = 0.30
    # Score a candidate from the index rows read for the query when all of them were read (see `_candidates`).
    # False cuts every candidate's text again, as the store did before: the tests compare the two.
    _index_scores = True
    # The `relative_score` stage keeps candidates within this share of the best score. On the development
    # set every ratio from 0.75 to 0.95 gave the same deployed hit and precision at min_score 0.30
    # (the lowest tied ratio is taken).
    default_relative_ratio = 0.75
    # The "broad" profile (recall over precision), chosen on bench/dev by the rule in bench/dev_eval.py
    # (--search --profile broad): precision >= 50 % and half of the default's quiet rate, best deployed hit.
    broad_min_score = 0.25
    broad_relative_ratio = 0.70
    # What a memory longer than the whole budget has to score to be delivered as an excerpt (the `budget` stage
    # reads it). Chosen on bench/long/dev: the lowest line at which at least half of the excerpts delivered are
    # the evidence of their question and no question without an answer gets one.
    excerpt_min_score = 0.50
    # Keeps the record fields (see the module docstring); an instance over an old file it may not upgrade
    # (read-only) sets it False.
    stores_fields = True
    # Keeps the recall cues (see the module docstring); an instance over a file without the `cues` table that it
    # may not create (read-only) sets it False.
    stores_cues = True
    cue_search = "keyword"  # how this store searches cues (a hybrid store reads it)

    def __init__(self, path, writable=True, roles=("user",), max_candidates=2000, max_postings=20000,
                 max_readers=16, cue_margin=0.0, use_cues=True):
        self.cue_margin, self.use_cues = cue_search_options(cue_margin, use_cues)
        roles = as_roles(roles)
        self.writable = bool(writable)
        self.roles = tuple(roles)
        self.max_candidates = max(1, int(max_candidates))
        self.max_postings = max(1, int(max_postings))
        self._path = str(path)
        self._shared = self._path == ":memory:"  # one connection for everything
        self._lock = threading.Lock()  # the writer (and, for ":memory:", every reader)
        self._closed = False
        self._db = _sqlfile.open_store(self._path, _SCHEMA)
        try:
            self._scheme, self._table, self._column = 3, "terms", "term"  # until _open_scheme has looked at the file
            self._open_scheme()
            self._stored = _sqlfile.ensure_fields(self._db, self.writable)  # the field columns the file has
            self.stores_fields = bool(self._stored)
            self.stores_cues = self._cued = _sqlfile.ensure_cues(self._db, self.writable)
            # the cue terms exist (and can be searched) for a file of scheme 3 that has the cues table
            self._cue_index = self._cued and self._scheme == 3 and self._ensure_cue_terms()
            self._by_cues = self._cue_index and self.use_cues  # find() looks at the cues
            self._stamped = bool(self._stored) and _sqlfile.is_stamped(self._db)
        except Exception:
            self._db.close()
            raise
        self._readers = None if self._shared else _Readers(self._open_reader, max_readers)

    def _marker(self):
        """The index scheme the file says it has (info row gram_scheme), None when it has none."""
        row = self._db.execute("SELECT value FROM info WHERE key = 'gram_scheme'").fetchone()
        return None if row is None else row[0]

    @staticmethod
    def _refuse_newer(marker):
        raise BackendError("this store was written by a newer version of feiyu-memgate (index scheme %r): "
                           "open it with that version or a later one" % marker)

    def _open_scheme(self):
        """Decide which index this file has and make it the current one: a store with the current marker is
        used as it is; an older one (marker "2", "1" or none) is migrated when it is writable and searched
        with its own cut when it is not; a marker this code does not know is refused."""
        marker = self._marker()
        if marker is not None and marker not in _OLD_SCHEMES and marker != GRAM_SCHEME:
            self._refuse_newer(marker)
        if marker == GRAM_SCHEME:
            return
        if self.writable:
            self._migrate()
            return
        empty = self._db.execute("SELECT 1 FROM memories LIMIT 1").fetchone() is None
        has_grams = self._db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'grams'"
                                     ).fetchone() is not None
        if marker is None and not has_grams:
            with self._db:  # a file this backend never indexed: it gets the (empty) table to search, nothing else
                for statement in _TERMS_TABLE:
                    self._db.execute(statement)
        elif marker == "2" or (marker is None and empty):
            self._scheme, self._table, self._column = 2, "grams", "gram"
        else:
            self._scheme, self._table, self._column = 1, "grams", "gram"

    def _migrate(self):
        """Give an older store the index of the current scheme, once, in ONE transaction that takes the file's
        write lock first (another process may be doing the same: the marker is read again under the lock).
        The memories are read in batches through a cursor. The old `grams` table is replaced by a tombstone.
        Anything that goes wrong rolls the whole transaction back."""
        db = self._db
        db.execute("BEGIN IMMEDIATE")
        try:
            marker = self._marker()
            if marker is not None and marker not in _OLD_SCHEMES and marker != GRAM_SCHEME:
                self._refuse_newer(marker)
            if marker != GRAM_SCHEME:
                # the old index goes first: its pages are free for the new one, so the file does not have to
                # hold both (a failure still rolls all of it back)
                db.execute("DROP TABLE IF EXISTS grams")
                db.execute("CREATE TABLE grams (moved_to_terms INTEGER)")
                db.execute(_TERMS_TABLE[0])
                db.execute("DELETE FROM terms")
                cursor = db.execute("SELECT ref, text FROM memories")
                try:
                    while True:
                        rows = cursor.fetchmany(SCAN_BATCH)
                        if not rows:
                            break
                        # in key order, so the rows of a batch go into the table's B-tree in one sweep
                        db.executemany("INSERT OR IGNORE INTO terms (term, ref) VALUES (?, ?)",
                                       sorted((t, ref) for ref, text in rows for t in terms(text)))
                finally:
                    cursor.close()
                db.execute(_TERMS_TABLE[1])  # the index by ref is built once the rows are in, which is cheaper
                db.execute("INSERT OR REPLACE INTO info (key, value) VALUES ('gram_scheme', ?)", (GRAM_SCHEME,))
            db.commit()
        except BaseException:
            db.rollback()
            raise

    def _ensure_cue_terms(self):
        """True when the file has the `cue_terms` table afterwards. A writable open makes it when it is missing,
        and fills it in from the `cues` table when there are cues and no cue term (a file written before the
        table existed), all in ONE transaction that takes the write lock first. A read-only open changes nothing
        and gets False when the table is missing."""
        db = self._db
        found = db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'cue_terms'").fetchone()
        if found is None and not self.writable:
            return False
        # nothing to do (and no write lock taken) when the table is there and either holds rows or has no cue to
        # hold rows for
        todo = found is None or (db.execute("SELECT 1 FROM cue_terms LIMIT 1").fetchone() is None
                                 and db.execute("SELECT 1 FROM cues LIMIT 1").fetchone() is not None)
        if self.writable and todo:
            db.execute("BEGIN IMMEDIATE")
            try:
                for statement in _CUE_TERMS_TABLE:
                    db.execute(statement)
                if (db.execute("SELECT 1 FROM cue_terms LIMIT 1").fetchone() is None
                        and db.execute("SELECT 1 FROM cues LIMIT 1").fetchone() is not None):
                    cursor = db.execute("SELECT ref, n, text FROM cues")
                    try:
                        while True:
                            rows = cursor.fetchmany(SCAN_BATCH)
                            if not rows:
                                break
                            db.executemany("INSERT OR IGNORE INTO cue_terms (term, ref, n) VALUES (?, ?, ?)",
                                           sorted((t, ref, n) for ref, n, text in rows for t in terms(text)))
                    finally:
                        cursor.close()
                db.commit()
            except BaseException:
                db.rollback()
                raise
        return True

    @staticmethod
    def _cue_rows(ref, cues):
        """The `cue_terms` rows of the cues of one memory."""
        return [(t, ref, n) for n, cue in enumerate(cues) for t in terms(cue)]

    def _replace_cue_terms(self, ref, rows):
        """Make `rows` the cue terms of `ref` (inside the caller's transaction and lock)."""
        self._db.execute("DELETE FROM cue_terms WHERE ref = ?", (ref,))
        if rows:
            self._db.executemany("INSERT OR IGNORE INTO cue_terms (term, ref, n) VALUES (?, ?, ?)", rows)

    def _open_reader(self):
        return _sqlfile.open_reader(self._path)

    @contextlib.contextmanager
    def _read(self, deadline=None):
        """A connection to read with, used by this thread alone until the block ends."""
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

    # ------------------------------------------------------------ writing

    def put(self, text, ref=None, date=None, fields=None, cues=None):
        """Store one memory text as it is and return its ref. An existing ref is replaced
        together with its index rows, its fields and its cues (a put without fields or cues clears them)."""
        require_writable(self)
        fields = clean_fields(fields)
        cues = cue_list(cues)
        ref = ref or new_ref()
        rows = [(t, ref) for t in terms(text, self._scheme)]
        with self._lock:
            with self._db:  # one transaction: a memory, its index rows and its cues go together
                self._db.execute("DELETE FROM terms WHERE ref = ?", (ref,))
                self._insert(ref, text, int(time.time()), date, fields)
                self._db.executemany("INSERT OR IGNORE INTO terms (term, ref) VALUES (?, ?)", rows)
                _sqlfile.replace_cues(self._db, ref, cues)
                self._replace_cue_terms(ref, self._cue_rows(ref, cues))
        return ref

    def set_cues(self, ref, cues):
        """Replace the recall cues of the stored memory `ref` with `cues` (an empty list or None removes them);
        the text, date and fields stay as they are. True when the memory exists, False (nothing changed) when it
        does not. The cue rows and cue terms end as a `put` of the same memory would leave them."""
        require_writable(self)
        if not self.stores_cues:
            raise PermissionError("this store keeps no recall cues")
        cues = cue_list(cues)
        with self._lock:
            with self._db:
                if self._db.execute("SELECT 1 FROM memories WHERE ref = ?", (ref,)).fetchone() is None:
                    return False
                _sqlfile.replace_cues(self._db, ref, cues)
                self._replace_cue_terms(ref, self._cue_rows(ref, cues))
        return True

    def set_fields(self, ref, changes, timeout=None, ctl=None):
        """Change the named record fields of the stored memory `ref`: a string sets one, None removes it (see
        base.py). The text, date, cues and index rows stay as they are. True when the memory exists, False (nothing
        changed) when it does not. PermissionError on a read-only store or one whose file has no field columns."""
        require_writable(self)
        if not self.stores_fields:
            raise PermissionError("this store keeps no record fields")
        changes = field_changes(changes)
        with self._lock:
            with self._db:
                return _sqlfile.update_fields(self._db, ref, changes)

    def _insert(self, ref, text, created_at, date, fields):
        """Write one memory row, with its fields (inside the caller's transaction and lock)."""
        self._db.execute(
            "INSERT OR REPLACE INTO memories (ref, text, created_at, date, %s) VALUES (?, ?, ?, ?, %s)"
            % (_sqlfile.FIELD_LIST, _sqlfile.FIELD_MARKS),
            (ref, text, created_at, date) + _sqlfile.field_values(fields),
        )

    def delete(self, ref):
        """Remove one memory, its index rows and its cues. True when it existed."""
        require_writable(self)
        with self._lock:
            with self._db:
                self._db.execute("DELETE FROM terms WHERE ref = ?", (ref,))
                self._db.execute("DELETE FROM cues WHERE ref = ?", (ref,))
                self._db.execute("DELETE FROM cue_terms WHERE ref = ?", (ref,))
                cur = self._db.execute("DELETE FROM memories WHERE ref = ?", (ref,))
                return cur.rowcount > 0

    def remember(self, messages, timeout=None, ctl=None):
        """Keep the messages whose role is in `roles`; returns the receipt id, or None when
        no message qualified (nothing was kept, so there is no receipt for it).

        All or nothing: every row is prepared first, then one transaction stores them all. A failure,
        or a caller that has given up (`ctl.cancelled`) when the write is about to commit, leaves
        the store exactly as it was (BackendError for the cancelled call)."""
        require_writable(self)
        receipt = new_receipt()
        today = _today()
        rows = []  # (ref, text, date, index rows, fields, cues)
        for index, message in enumerate(messages):
            if message["role"] in self.roles:
                ref = receipt_ref(receipt, index)
                text = message["content"]
                index_rows = [(t, ref) for t in terms(text, self._scheme)]
                rows.append((ref, text, message_date(message, today), index_rows, message_fields(message),
                             message_cues(message)))
        if not rows:
            return None
        now = int(time.time())
        with self._lock:
            with self._db:  # one transaction for every memory, its index rows and its cues
                for ref, text, date, index_rows, fields, cues in rows:
                    self._db.execute("DELETE FROM terms WHERE ref = ?", (ref,))
                    self._insert(ref, text, now, date, fields)
                    self._db.executemany("INSERT OR IGNORE INTO terms (term, ref) VALUES (?, ?)", index_rows)
                    _sqlfile.replace_cues(self._db, ref, cues)
                    self._replace_cue_terms(ref, self._cue_rows(ref, cues))
                if ctl is not None and ctl.cancelled:
                    raise BackendError("cancelled")  # leaving the block rolls everything back
        return receipt

    # ------------------------------------------------------------ reading

    def search_by_cues(self, on):
        """Switch searching by cues on or off after opening (a hybrid store does it for its keyword child). Off
        searches the text alone, as `use_cues = false` does; the cues stay stored."""
        self.use_cues = bool(on)
        self._by_cues = self._cue_index and self.use_cues

    def count(self):
        return _sqlfile.count(self._read)

    def items(self):
        """Iterate (ref, text, date) over everything stored, oldest first."""
        return _sqlfile.items(self._read)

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
        """Iterate (ref, date or None) over every memory, ordered by ref, without texts.

        Read in batches by key, the connection is released between them, so a big store is never
        held in memory and deleting while iterating is safe."""
        yield from _sqlfile.iter_refs(self._read, SCAN_BATCH)

    def receipt_refs(self, receipt):
        """The refs remember() stored for `receipt` (it names them "<receipt>-<index>").
        Only the messages it kept have one; a memory deleted since is absent."""
        return _sqlfile.receipt_refs(self._read, receipt)

    def dated(self, start, end, limit, timeout=None, ctl=None):
        """The memories whose day lies in `start`..`end` ("YYYY-MM-DD", both included), newest day first, a tie in
        the order of the ref, at most `limit` (1 to 50), as Hit objects with a score of 0.0 (see base.py). One SQL
        statement over the day columns: no text is scanned. BackendError when out of time or cancelled."""
        start, end, limit = dated_args(start, end, limit)
        budget = DEFAULT_BUDGET if timeout is None else max(0.0, float(timeout))
        rows = _sqlfile.dated_rows(self._read, self._stored, start, end, limit, budget, ctl)
        return [make_hit(ref, 0.0, text, date, {}, fields) for ref, text, date, fields in rows]

    def by_mood(self, mood, limit, timeout=None, ctl=None, near=None):
        """The memories whose field `mood` equals `mood`, newest day first (a memory without a day after those with
        one), a tie in the order of the ref, at most `limit` (1 to 50), as Hit objects with a score of 0.0 (see
        base.py). One SQL statement over the mood and day columns: no text is scanned. A file without the `mood`
        column answers []. BackendError when out of time or cancelled. `near` is checked and ignored: there is no
        similarity here (`mood_near` is False)."""
        mood, limit = mood_args(mood, limit)
        near_arg(near)
        budget = DEFAULT_BUDGET if timeout is None else max(0.0, float(timeout))
        rows = _sqlfile.mood_rows(self._read, self._stored, mood, limit, budget, ctl)
        return [make_hit(ref, 0.0, text, date, {}, fields) for ref, text, date, fields in rows]

    def read(self, ref, timeout=None, ctl=None):
        with self._read() as db:
            row = db.execute("SELECT text FROM memories WHERE ref = ?", (ref,)).fetchone()
        if row is None:
            raise KeyError(ref)
        return row[0]

    def find(self, query, limit, timeout=None, ctl=None):
        """Up to `limit` hits, best first. Out of time: see the module docstring (BackendError
        when nothing was scored yet, the best hits so far otherwise)."""
        budget = DEFAULT_BUDGET if timeout is None else max(0.0, float(timeout))
        run = _Run(time.monotonic() + budget, ctl)
        if run.cancelled:
            raise BackendError("cancelled")
        prepared = PreparedQuery(query, scheme=self._scheme)  # normalised once for every candidate
        with self._read(run.deadline) as db:
            db.set_progress_handler(run.progress, PROGRESS_OPS)
            try:
                try:
                    held = None
                    if len(prepared.norm) < 2:
                        refs = self._newest(db, run)
                    else:
                        frequency, size = self._frequencies(db, query, run)
                        weights = gram_weights(query, frequency.get, size, self._scheme, MAX_QUERY_GRAMS)
                        prepared = PreparedQuery(query, weights, self._scheme)
                        refs, held = self._candidates(db, prepared, run)
                except sqlite3.OperationalError:
                    self._interrupted(run)  # our own stop becomes a BackendError
                    raise
                hits = self._score(db, refs, prepared, run, held)
            finally:
                db.set_progress_handler(None, 0)
        hits.sort(key=lambda h: -h.score)
        return hits[:limit]

    def _frequencies(self, db, query, run):
        """({term: how many memories hold it, up to DF_PROBE} for the query's terms that any memory
        holds, number of memories). When the cues are searched too, a term's number also counts the cues that
        hold it (each table up to DF_PROBE, the sum capped at DF_PROBE) and the size is memories plus cues."""
        frequency = {}
        for term in terms(query, self._scheme)[:MAX_QUERY_GRAMS]:
            n = db.execute(
                "SELECT COUNT(*) FROM (SELECT 1 FROM %s WHERE %s = ? LIMIT ?)" % (self._table, self._column),
                (term, DF_PROBE)
            ).fetchone()[0]
            if self._by_cues:
                n = min(DF_PROBE, n + db.execute(
                    "SELECT COUNT(*) FROM (SELECT 1 FROM cue_terms WHERE term = ? LIMIT ?)", (term, DF_PROBE)
                ).fetchone()[0])
            if n:
                frequency[term] = n
        self._check(run)
        size = db.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
        if self._by_cues:
            size += db.execute("SELECT COUNT(*) FROM cues").fetchone()[0]
        return frequency, size

    def _candidates(self, db, prepared, run):
        """(refs, held). Refs of the memories sharing a term with the query, the likeliest first, at most
        max_candidates. Reads the postings of the rarest terms first and at most max_postings rows
        in all, so a long query over a big store costs no more than a short one. "Likeliest" is the
        weight of the shared terms, the same thing the score is made of. The rarest term is the one
        with the greatest weight.

        `held` is what the postings say about the candidates: ({ref: the query terms its text holds}, the refs
        a cue posting led to, the terms whose text posting was not read to its end, the terms whose cue posting
        was not). The index rows of a memory are the terms of its text, so its score follows from them and
        `_score` does not cut the text again; a memory no cue posting led to has no cue that shares a term with
        the query. About the terms in the two lists the first two say only what was read; `_score` asks the
        index for the rest, for the candidates alone. The fifth item is the connection's `data_version` from
        before the first row was read: `_score` trusts all this only while it has not moved. None when those
        lists are longer than INDEX_LOOKUP_TERMS together (and for a store of an older index scheme): the
        texts are then cut, as they always were."""
        weights = prepared.weights
        shared: dict[Any, float] = {}
        budget = self.max_postings
        in_text: dict[Any, set[str]] = {}
        by_cue: set[Any] = set()
        text_unread: list[str] = []
        cue_unread: list[str] = []
        version = db.execute("PRAGMA data_version").fetchone()[0]  # moves when another connection commits
        sql = "SELECT json_group_array(ref) FROM (SELECT ref FROM %s WHERE %s = ? LIMIT ?)" % (
            self._table, self._column)
        cue_sql = "SELECT json_group_array(ref) FROM (SELECT DISTINCT ref FROM cue_terms WHERE term = ? LIMIT ?)"
        ranked = sorted(weights, key=lambda g: (-weights[g], g))
        for at, gram in enumerate(ranked):
            if budget <= 0 or run.should_stop():
                text_unread.extend(ranked[at:])
                if self._by_cues:
                    cue_unread.extend(ranked[at:])
                break
            posting = json.loads(db.execute(sql, (gram, budget)).fetchone()[0])
            if len(posting) >= budget:  # as many rows as were asked for: there may be more
                text_unread.append(gram)
            budget -= len(posting)
            for ref in posting:
                in_text.setdefault(ref, set()).add(gram)
            if self._by_cues and budget > 0:  # a cue posting leads to its memory; the budget is for both tables
                cue_posting = json.loads(db.execute(cue_sql, (gram, budget)).fetchone()[0])
                if len(cue_posting) >= budget:
                    cue_unread.append(gram)
                budget -= len(cue_posting)
                by_cue.update(cue_posting)
                posting = list(dict.fromkeys(posting + cue_posting))  # a memory counts once for a term
            elif self._by_cues:
                cue_unread.append(gram)
            weight = weights[gram]
            for ref in posting:
                shared[ref] = shared.get(ref, 0.0) + weight
        self._check(run)
        best = sorted(shared, key=lambda r: (-shared[r], r))
        known = (self._index_scores and self._scheme == 3
                 and len(text_unread) + len(cue_unread) <= INDEX_LOOKUP_TERMS)
        return best[:self.max_candidates], ((in_text, by_cue, text_unread, cue_unread, version) if known else None)

    def _newest(self, db, run):
        """The newest memories, for a query too short to have a bigram. Bounded by max_candidates."""
        rows = db.execute(
            "SELECT ref FROM memories ORDER BY created_at DESC, rowid DESC LIMIT ?", (self.max_candidates,)
        ).fetchall()
        self._check(run)
        return [r[0] for r in rows]

    def _interrupted(self, run):
        """An SQL error while a find runs: if it was our own stop, say so (no SQL text, no memory text)."""
        if run.cancelled:
            raise BackendError("cancelled") from None
        if run.time_up():
            raise BackendError("timed out before any memory was scored") from None

    def _check(self, run):
        if run.cancelled:
            raise BackendError("cancelled")
        if run.time_up():
            raise BackendError("timed out before any memory was scored")

    def _score(self, db, refs, prepared, run, held=None):
        """Score the candidates in the order given; stop at the deadline with what is scored. With `held` (see
        `_candidates`) a text's score comes from the query terms the index says it holds, and only the cues of
        the memories a cue posting led to are read and cut; the index is asked first about the terms whose
        postings were not read to the end, for each batch of candidates. The scores are the same either way.
        Once another connection has written since the index rows were read, the batch just read and all later
        ones are scored by cutting their texts and cues."""
        hits = []
        in_text, by_cue, text_unread, cue_unread, version = held if held is not None else ({}, None, (), (), None)
        nothing: frozenset[str] = frozenset()
        cue_sql = "SELECT json_group_array(json_array(ref, text)) FROM cues WHERE ref IN (%s)"
        for start in range(0, len(refs), SCORE_BATCH):
            if run.should_stop():
                break
            chunk = refs[start:start + SCORE_BATCH]
            try:
                rows = json.loads(db.execute(
                    "SELECT json_group_array(json_array(ref, text, date%s)) FROM memories WHERE ref IN (%s)"
                    % (_sqlfile.field_columns(self._stored), ",".join("?" * len(chunk))), chunk
                ).fetchone()[0])
                marks = ",".join("?" * len(chunk))
                if held is not None and text_unread:
                    for ref, term in json.loads(db.execute(
                        "SELECT json_group_array(json_array(ref, term)) FROM terms WHERE term IN (%s) AND ref IN (%s)"
                        % (",".join("?" * len(text_unread)), marks), [*text_unread, *chunk]
                    ).fetchone()[0]):
                        in_text.setdefault(ref, set()).add(term)
                if held is not None and cue_unread:
                    by_cue.update(json.loads(db.execute(
                        "SELECT json_group_array(ref) FROM (SELECT DISTINCT ref FROM cue_terms"
                        " WHERE term IN (%s) AND ref IN (%s))" % (",".join("?" * len(cue_unread)), marks),
                        [*cue_unread, *chunk]
                    ).fetchone()[0]))
                cues: dict[str, list[str]] = {}
                cued = chunk if held is None else [ref for ref in chunk if ref in by_cue]
                if self._by_cues and cued:
                    for owner, cue in json.loads(db.execute(cue_sql % ",".join("?" * len(cued)), cued).fetchone()[0]):
                        cues.setdefault(owner, []).append(cue)
                if held is not None and db.execute("PRAGMA data_version").fetchone()[0] != version:
                    # another connection has written since the index rows were read: they may no longer be the
                    # rows of these texts, so this batch and the rest are scored from what is read, as before
                    held = None
                    cues = {}
                    if self._by_cues:
                        for owner, cue in json.loads(db.execute(cue_sql % marks, chunk).fetchone()[0]):
                            cues.setdefault(owner, []).append(cue)
            except sqlite3.OperationalError:
                if run.cancelled:
                    raise BackendError("cancelled") from None
                if run.time_up():
                    break
                raise
            for ref, text, date, *values in rows:
                score = prepared.score(text) if held is None else prepared.held_score(in_text.get(ref, nothing))
                via = False
                for cue in cues.get(ref, ()):  # the best cue, less the margin, may beat the text
                    cue_score = prepared.score(cue) - self.cue_margin
                    if cue_score > score:
                        score, via = cue_score, True
                if score > 0:
                    hit = Hit(ref=ref, score=score, text=text, date=date)
                    if via:
                        hit.meta["via"] = "cue"
                    if values:
                        hit.fields = _sqlfile.fields_of(values)
                    hits.append(hit)
                if run.should_stop():
                    break
        if run.cancelled:
            raise BackendError("cancelled")
        return hits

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

    # ------------------------------------------------------------ lifecycle

    def health(self, timeout=2.0):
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
        if self._readers is not None:
            self._readers.close()
