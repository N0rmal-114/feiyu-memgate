"""The state file of core memory: the owner's hand-made marks, and the selection of the day.

One SQLite file, opened like the forgetting ledger. It holds refs and numbers, never memory text; a ref may
carry a topic name, so protect the file like the memories themselves. A second process (the command line next to
a running gateway) may open the same file and write marks: every change of the marks moves `marks_gen`, which the
running gateway compares with the generation its cached selection was made at.

Standard library only.
"""
import json
import sqlite3
import threading
import time

MARKS = ("add", "remove")

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS marks (
        store TEXT NOT NULL,
        ref   TEXT NOT NULL,
        mark  TEXT NOT NULL,
        at    REAL NOT NULL,
        PRIMARY KEY (store, ref)
    )""",
    """CREATE TABLE IF NOT EXISTS selection (
        key       TEXT PRIMARY KEY,
        day       TEXT NOT NULL,
        refs      TEXT NOT NULL,
        marks_gen INTEGER NOT NULL,
        made_at   REAL NOT NULL
    )""",
    "CREATE TABLE IF NOT EXISTS info (name TEXT PRIMARY KEY, value TEXT NOT NULL)",
)


class State:
    def __init__(self, path, wall=time.time):
        self._wall = wall
        self._lock = threading.Lock()
        self._closed = False
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        with self._lock:
            if str(path) != ":memory:":
                self._db.execute("PRAGMA journal_mode=WAL")
            for statement in _SCHEMA:
                self._db.execute(statement)
            self._db.execute("INSERT OR IGNORE INTO info (name, value) VALUES ('marks_gen', '0')")

    def _generation(self):
        return int(self._db.execute("SELECT value FROM info WHERE name = 'marks_gen'").fetchone()[0])

    def set_marks(self, items):
        """Apply (store, ref, mark) items in one transaction; mark is "add", "remove" or None (delete the
        mark). Returns the number of rows changed; `marks_gen` goes up by one when it is more than none. A mark
        set to the value it already has changes nothing and keeps its time. A bad mark changes nothing (ValueError)."""
        items = list(items)
        for _, _, mark in items:
            if mark is not None and mark not in MARKS:
                raise ValueError("a mark is \"add\", \"remove\" or None")
        if not items:
            return 0
        with self._lock:
            # IMMEDIATE: the write lock is taken first, so two processes cannot both count one change.
            self._db.execute("BEGIN IMMEDIATE")
            try:
                changed, now = 0, self._wall()
                for store, ref, mark in items:
                    row = self._db.execute(
                        "SELECT mark FROM marks WHERE store = ? AND ref = ?", (store, ref)).fetchone()
                    old = None if row is None else row[0]
                    if old == mark:
                        continue
                    if mark is None:
                        self._db.execute("DELETE FROM marks WHERE store = ? AND ref = ?", (store, ref))
                    else:
                        self._db.execute(
                            "INSERT INTO marks (store, ref, mark, at) VALUES (?, ?, ?, ?) "
                            "ON CONFLICT (store, ref) DO UPDATE SET mark = excluded.mark, at = excluded.at",
                            (store, ref, mark, now))
                    changed += 1
                if changed:
                    self._db.execute("UPDATE info SET value = CAST(value AS INTEGER) + 1 WHERE name = 'marks_gen'")
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
        return changed

    def marks(self, stores=None):
        """[(store, ref, mark, at)] ordered by time, then store, then ref; only those of `stores` when given."""
        sql = "SELECT store, ref, mark, at FROM marks"
        args = []
        if stores is not None:
            stores = list(dict.fromkeys(stores))
            if not stores:
                return []
            sql += " WHERE store IN (%s)" % ",".join("?" * len(stores))
            args = stores
        with self._lock:
            return [tuple(row) for row in self._db.execute(sql + " ORDER BY at, store, ref", args).fetchall()]

    def marks_gen(self):
        with self._lock:
            return self._generation()

    def selection(self, key):
        """(day, [(store, ref)], marks_gen) saved under `key`, or None."""
        with self._lock:
            row = self._db.execute("SELECT day, refs, marks_gen FROM selection WHERE key = ?", (key,)).fetchone()
        if row is None:
            return None
        return row[0], [(store, ref) for store, ref in json.loads(row[1])], row[2]

    def save_selection(self, key, day, refs, marks_gen):
        refs = json.dumps([[store, ref] for store, ref in refs], ensure_ascii=False)
        with self._lock:
            self._db.execute(
                "INSERT INTO selection (key, day, refs, marks_gen, made_at) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT (key) DO UPDATE SET day = excluded.day, refs = excluded.refs, "
                "marks_gen = excluded.marks_gen, made_at = excluded.made_at",
                (key, day, refs, marks_gen, self._wall()))

    def close(self):
        with self._lock:
            if not self._closed:
                self._closed = True
                self._db.close()
