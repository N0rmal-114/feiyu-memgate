"""What the two SQLite-file stores (sqlite and embedding) share. Private to the backends package.

Both keep their memories in a `memories` table and a key-value `info` table of one database file. The
functions here take what they need to read with: `read` is a callable that returns a context manager
yielding a connection (each backend brings its own: a pooled reader, or for a ":memory:" database the one
connection under the writer's lock), so the locking stays with the backend. `Readers` is the bounded pool of
read-only connections both backends use. Standard library only.

Record fields: the `memories` table has a nullable TEXT column for each of model.FIELDS (who said it, the
channel and so on, and `superseded_by`, the mark of a memory that a newer one replaced). A file made before they
existed, or before the last of them was added, is upgraded by `ensure_fields` when it is opened writable and read
with what it has when it is not (a field it lacks reads as not set); the SELECT lists below are built for either
case.

Recall cues: the table `cues` (ref, n, text; the embedding store adds a vector column) holds the cues of a memory
in order. `ensure_cues` creates it when a file is opened writable and finds it missing; a read-only open of a
file without it has no cues. No `info` marker is written, so an older version simply ignores the table.
"""
import os
import sqlite3
import threading
import time

from ..errors import BackendError
from ..model import AUDIENCES, FIELDS

SCAN_BATCH = 500  # rows read per step when walking the whole store

MEMORIES_TABLE = """
CREATE TABLE IF NOT EXISTS memories (
    ref TEXT PRIMARY KEY,
    text TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    date TEXT,
    speaker TEXT,
    about TEXT,
    channel TEXT,
    audience TEXT,
    origin TEXT,
    event_date TEXT,
    kind TEXT,
    mood TEXT,
    superseded_by TEXT%s
);
"""
INFO_TABLE = """CREATE TABLE IF NOT EXISTS info (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


RECORD_VERSION = "2"  # info record_version: the memories table has the FIELDS columns (older stores have none)
FIELD_LIST = ", ".join(FIELDS)  # the field columns, in the order of model.FIELDS
FIELD_MARKS = ", ".join("?" * len(FIELDS))


def memories_table(extra_columns=""):
    """The `memories` table definition, with `extra_columns` (for example ",\n    vector BLOB NOT NULL")
    after the shared ones. It holds a nullable TEXT column for each of model.FIELDS."""
    return MEMORIES_TABLE % extra_columns


def ensure_fields(db, writable):
    """The field names the `memories` table of `db` has afterwards, as a tuple in the order of model.FIELDS; an empty
    tuple (false) when it has none of them.

    A store made before the fields existed, or before the last of them was added, gets the missing columns with
    ALTER TABLE when `writable` (and `info` record_version "2"), and then has all of them; a read-only open changes
    nothing and gets what the file has (a store with none of them is read without fields, one made before
    `superseded_by` keeps all it had). A store that has all the columns is only marked, when writable and not marked
    yet."""
    def present():
        have = {row[1] for row in db.execute("PRAGMA table_info(memories)").fetchall()}
        return tuple(name for name in FIELDS if name in have)

    def missing():
        have = set(present())
        return [name for name in FIELDS if name not in have]

    todo = missing()
    if todo and not writable:
        return present()
    if not todo:
        if writable and db.execute("SELECT 1 FROM info WHERE key = 'record_version'").fetchone() is None:
            with db:
                db.execute("INSERT OR IGNORE INTO info (key, value) VALUES ('record_version', ?)", (RECORD_VERSION,))
        return tuple(FIELDS)
    with db:
        for name in todo:
            try:
                db.execute("ALTER TABLE memories ADD COLUMN %s TEXT" % name)
            except sqlite3.OperationalError:
                if name in missing():  # not a second process that added it first
                    raise
        db.execute("INSERT OR REPLACE INTO info (key, value) VALUES ('record_version', ?)", (RECORD_VERSION,))
    return tuple(FIELDS)


CUES_TABLE = """CREATE TABLE IF NOT EXISTS cues (
    ref TEXT NOT NULL,
    n INTEGER NOT NULL,
    text TEXT NOT NULL%s,
    PRIMARY KEY (ref, n)
) WITHOUT ROWID"""
CUE_VECTOR_COLUMN = ",\n    vector BLOB NOT NULL"  # the embedding store's table holds one vector per cue


def ensure_cues(db, writable, extra_columns=""):
    """True when `db` has the `cues` table afterwards. It is created (with `extra_columns` after the shared
    ones) when `writable` and missing; a read-only open changes nothing and gets False when it is missing."""
    if db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'cues'").fetchone() is not None:
        return True
    if not writable:
        return False
    with db:
        db.execute(CUES_TABLE % extra_columns)
    return True


def replace_cues(db, ref, cues, vectors=None):
    """Make `cues` (texts, in order) the cues of the memory `ref`, in the caller's transaction: the old rows go,
    the new ones come (none given: only the old ones go). `vectors` (float32 arrays, one per cue) for the
    embedding store's table."""
    db.execute("DELETE FROM cues WHERE ref = ?", (ref,))
    if not cues:
        return
    if vectors is None:
        db.executemany("INSERT INTO cues (ref, n, text) VALUES (?, ?, ?)",
                       [(ref, n, text) for n, text in enumerate(cues)])
    else:
        db.executemany("INSERT INTO cues (ref, n, text, vector) VALUES (?, ?, ?, ?)",
                       [(ref, n, text, vec.tobytes()) for n, (text, vec) in enumerate(zip(cues, vectors))])


def field_columns(stored):
    """", speaker, about, ..." for a SELECT list when the table has field columns (`stored` is what ensure_fields
    gave), else "". A field the table lacks is selected as NULL, so that the values always line up with model.FIELDS."""
    if not stored:
        return ""
    return ", " + ", ".join(name if name in stored else "NULL" for name in FIELDS)


def fields_of(values):
    """The fields dict of a row's field columns (in the order of model.FIELDS); None entries are left out."""
    return {name: value for name, value in zip(FIELDS, values) if value is not None}


def update_fields(db, ref, changes):
    """Change the field columns named in `changes` (already checked, see backends.base.field_changes) of the memory
    `ref`, in the caller's transaction, and say whether the memory exists. The caller has checked that the table has
    the columns. Nothing else of the row is written."""
    if not changes:
        return db.execute("SELECT 1 FROM memories WHERE ref = ?", (ref,)).fetchone() is not None
    names = list(changes)
    cursor = db.execute("UPDATE memories SET %s WHERE ref = ?" % ", ".join("%s = ?" % name for name in names),
                        [changes[name] for name in names] + [ref])
    return cursor.rowcount > 0


def field_values(fields):
    """The values for the field columns, in the order of model.FIELDS (None where not set)."""
    return tuple(fields.get(name) for name in FIELDS)


def record_rows(read, stored, ref=None, cued=False):
    """Rows of {"ref", "text", "date", "fields"}: one memory when `ref` is given (empty list when it is not
    stored), else everything, in the order of items(). With `cued` (the file has the `cues` table) a memory
    that has cues also has "cues": [the texts, in order]."""
    sql = "SELECT ref, text, date%s FROM memories" % field_columns(stored)
    args: tuple = ()
    if ref is not None:
        sql += " WHERE ref = ?"
        args = (ref,)
    else:
        sql += " ORDER BY created_at, ref"
    cues: dict[str, list[str]] = {}
    with read() as db:
        rows = db.execute(sql, args).fetchall()
        if cued:
            if ref is not None:
                found = db.execute("SELECT ref, text FROM cues WHERE ref = ? ORDER BY n", (ref,))
            else:
                found = db.execute("SELECT ref, text FROM cues ORDER BY ref, n")
            for owner, text in found:
                cues.setdefault(owner, []).append(text)
    out = []
    for r in rows:
        record = {"ref": r[0], "text": r[1], "date": r[2], "fields": fields_of(r[3:])}
        if r[0] in cues:
            record["cues"] = cues[r[0]]
        out.append(record)
    return out


# A memory's day in SQL, as model.memory_day gives it: the event_date column when it is a real date (SQLite's date()
# gives it back unchanged only for a real YYYY-MM-DD), else the date column when it is one, else NULL.
_DAY_WITH_FIELDS = "CASE WHEN date(event_date) = event_date THEN event_date WHEN date(date) = date THEN date END"
_DAY_WITHOUT_FIELDS = "CASE WHEN date(date) = date THEN date END"


class _Stop:
    """When the SQL of one call has to stop: the deadline passed or the caller gave up (ctl.cancelled / on_cancel)."""

    def __init__(self, deadline, ctl):
        self.deadline = deadline
        self._ctl = ctl
        self._event = threading.Event()
        on_cancel = getattr(ctl, "on_cancel", None)
        if callable(on_cancel):
            on_cancel(self._event.set)

    @property
    def cancelled(self):
        return self._event.is_set() or bool(getattr(self._ctl, "cancelled", False))

    def should_stop(self):
        return self.cancelled or time.monotonic() > self.deadline

    def progress(self):
        return 1 if self.should_stop() else 0  # non-zero makes SQLite abort the statement


def dated_rows(read, stored, start, end, limit, budget, ctl):
    """[(ref, text, date, fields)] of the memories whose day lies in start..end (both "YYYY-MM-DD"), newest day
    first, a tie in the order of the ref, at most `limit`: ONE statement over the day columns, no scan of the texts
    by the caller. `stored` is whether the table has the field columns. BackendError when the call is cancelled, runs
    out of `budget` seconds or the file cannot be read (never a partial answer, never SQL text or memory text)."""
    stop = _Stop(time.monotonic() + budget, ctl)
    # No budget is out of time whatever the clock says: a coarse clock may not have moved past the deadline yet.
    if budget <= 0 or stop.should_stop():
        raise BackendError("cancelled" if stop.cancelled else "timed out before the memories were listed")
    day = _DAY_WITH_FIELDS if stored else _DAY_WITHOUT_FIELDS
    columns = field_columns(stored)
    sql = ("SELECT ref, text, date%s FROM (SELECT ref, text, date%s, %s AS day FROM memories) "
           "WHERE day >= ? AND day <= ? ORDER BY day DESC, ref ASC LIMIT ?" % (columns, columns, day))
    with read(stop.deadline) as db:
        db.set_progress_handler(stop.progress, 1000)
        try:
            rows = db.execute(sql, (start, end, limit)).fetchall()
        except sqlite3.Error:
            if stop.cancelled:
                raise BackendError("cancelled") from None
            if stop.should_stop():
                raise BackendError("timed out before the memories were listed") from None
            raise BackendError("the memories could not be listed") from None
        finally:
            db.set_progress_handler(None, 0)
    if stop.cancelled:
        raise BackendError("cancelled")
    return [(r[0], r[1], r[2], fields_of(r[3:])) for r in rows]


def mood_rows(read, stored, mood, limit, budget, ctl):
    """[(ref, text, date, fields)] of the memories whose `mood` column equals `mood`, newest day first (a memory without
    a day after those with one), a tie in the order of the ref, at most `limit`: ONE statement over the mood and day
    columns. `stored` is what ensure_fields gave: a table without the `mood` column has no memory of a mood, and the
    answer is an empty list without a statement. BackendError as dated_rows() raises it."""
    stop = _Stop(time.monotonic() + budget, ctl)
    if budget <= 0 or stop.should_stop():
        raise BackendError("cancelled" if stop.cancelled else "timed out before the memories were listed")
    if "mood" not in stored:
        return []
    day = _DAY_WITH_FIELDS if "event_date" in stored else _DAY_WITHOUT_FIELDS
    columns = field_columns(stored)
    sql = ("SELECT ref, text, date%s FROM (SELECT ref, text, date%s, %s AS day FROM memories WHERE mood = ?) "
           "ORDER BY day IS NULL, day DESC, ref ASC LIMIT ?" % (columns, columns, day))
    with read(stop.deadline) as db:
        db.set_progress_handler(stop.progress, 1000)
        try:
            rows = db.execute(sql, (mood, limit)).fetchall()
        except sqlite3.Error:
            if stop.cancelled:
                raise BackendError("cancelled") from None
            if stop.should_stop():
                raise BackendError("timed out before the memories were listed") from None
            raise BackendError("the memories could not be listed") from None
        finally:
            db.set_progress_handler(None, 0)
    if stop.cancelled:
        raise BackendError("cancelled")
    return [(r[0], r[1], r[2], fields_of(r[3:])) for r in rows]


STAMP_KEY = "audience_stamp"  # info row: the store was stamped (its value is the level it was stamped with)


def check_level(level):
    """`level` when it is one of model.AUDIENCES, else ValueError."""
    if level not in AUDIENCES:
        raise ValueError("an audience must be one of %s" % ", ".join(AUDIENCES))
    return level


def is_stamped(db):
    """True when the `info` table of `db` has the audience stamp."""
    return db.execute("SELECT 1 FROM info WHERE key = ?", (STAMP_KEY,)).fetchone() is not None


def stamp(db, level):
    """Give every memory without an audience `level` and mark the store stamped, unless it is marked
    already. Returns how many memories got the level (0 when it was stamped before). One write
    transaction takes the file's write lock first, so the check and the update are one step even beside
    another process. The caller holds the store's writer lock and has checked that the table has the field
    columns and that the store is writable."""
    db.execute("BEGIN IMMEDIATE")
    try:
        if is_stamped(db):
            db.rollback()
            return 0
        changed = db.execute("UPDATE memories SET audience = ? WHERE audience IS NULL", (level,)).rowcount
        db.execute("INSERT OR REPLACE INTO info (key, value) VALUES (?, ?)", (STAMP_KEY, level))
        db.commit()
    except BaseException:
        db.rollback()
        raise
    return changed


def restamp(db, level, only_missing):
    """Set the audience of the memories to `level`: only those without one, or every one that has another.
    Marks the store stamped. Returns how many memories changed. Same conditions as stamp()."""
    db.execute("BEGIN IMMEDIATE")
    try:
        if only_missing:
            changed = db.execute("UPDATE memories SET audience = ? WHERE audience IS NULL", (level,)).rowcount
        else:
            changed = db.execute("UPDATE memories SET audience = ? WHERE audience IS NOT ?", (level, level)).rowcount
        db.execute("INSERT OR REPLACE INTO info (key, value) VALUES (?, ?)", (STAMP_KEY, level))
        db.commit()
    except BaseException:
        db.rollback()
        raise
    return changed


def open_store(path, schema):
    """A connection to the database file `path` (parent directories are created; ":memory:" is kept in
    memory) with the `schema` script applied; file databases use WAL. The connection is closed again when
    this fails."""
    if path != ":memory:":
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    db = sqlite3.connect(path, check_same_thread=False, timeout=10.0)
    try:
        if path != ":memory:":
            db.execute("PRAGMA journal_mode=WAL")
        db.executescript(schema)
        db.commit()
    except Exception:
        db.close()
        raise
    return db


def open_reader(path):
    """A read-only connection to the database file `path` (not for ":memory:", which cannot be shared)."""
    conn = sqlite3.connect(path, check_same_thread=False, timeout=10.0)
    try:
        conn.execute("PRAGMA query_only=ON")
    except Exception:
        conn.close()
        raise
    return conn


class Readers:
    """A bounded pool of read-only connections. Many searches run at once; none waits for another
    one's SQL (WAL lets readers run beside the writer). Closed with the backend."""

    def __init__(self, connect, maximum):
        self._connect = connect
        self._max = max(1, int(maximum))
        self._cond = threading.Condition()
        self._free = []
        self._made = 0
        self._closed = False

    def acquire(self, deadline):
        with self._cond:
            while True:
                if self._closed:
                    raise BackendError("the store is closed")
                if self._free:
                    return self._free.pop()
                if self._made < self._max:
                    self._made += 1
                    break
                left = deadline - time.monotonic()
                if left <= 0:
                    raise BackendError("no free read connection in time")
                self._cond.wait(left)
        try:
            return self._connect()
        except Exception:
            with self._cond:
                self._made -= 1
                self._cond.notify()
            raise

    def release(self, conn):
        with self._cond:
            if not self._closed:
                self._free.append(conn)
                self._cond.notify()
                return
            self._made -= 1
        conn.close()  # the store was closed while this one was in use

    def close(self):
        with self._cond:
            self._closed = True
            free, self._free = self._free, []
            self._made -= len(free)
            self._cond.notify_all()
        for conn in free:
            conn.close()


def count(read):
    with read() as db:
        return db.execute("SELECT COUNT(*) FROM memories").fetchone()[0]


def items(read):
    """Iterate (ref, text, date) over everything stored, oldest first."""
    with read() as db:
        rows = db.execute("SELECT ref, text, date FROM memories ORDER BY created_at, ref").fetchall()
    return iter(rows)


def iter_refs(read, batch):
    """Iterate (ref, date or None) over every memory, ordered by ref, without texts, `batch` rows per step.

    Read in batches by key, the connection is released between them, so a big store is never held in
    memory and deleting while iterating is safe."""
    last = None
    while True:
        with read() as db:
            if last is None:
                rows = db.execute("SELECT ref, date FROM memories ORDER BY ref LIMIT ?", (batch,)).fetchall()
            else:
                rows = db.execute(
                    "SELECT ref, date FROM memories WHERE ref > ? ORDER BY ref LIMIT ?", (last, batch)
                ).fetchall()
        for row in rows:
            yield row[0], row[1]
        if len(rows) < batch:
            return
        last = rows[-1][0]


def receipt_refs(read, receipt):
    """The refs remember() stored for `receipt` (it names them "<receipt>-<index>"); a memory deleted
    since is absent. None when `receipt` is not a non-empty string."""
    if not isinstance(receipt, str) or not receipt:
        return None
    prefix = receipt + "-"
    with read() as db:
        rows = db.execute(
            "SELECT ref FROM memories WHERE substr(ref, 1, ?) = ? ORDER BY ref", (len(prefix), prefix)
        ).fetchall()
    return [r[0] for r in rows]
