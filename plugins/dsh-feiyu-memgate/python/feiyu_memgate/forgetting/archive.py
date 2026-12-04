"""The archive: the full text of forgotten memories, kept for a while so they can be restored.

It holds memory content: protect the file like the memories themselves. A memory's record fields (who said
it, the channel and so on, see model.FIELDS) are archived with it as one JSON object in the `fields` column,
NULL for a memory without any and for rows written before the column existed. Its recall cues (the short
phrases it can be found by) are archived the same way, as a JSON list in the `cues` column.
Standard library only.
"""
import json
import sqlite3
import threading
from dataclasses import dataclass, field

_SCHEMA = """
CREATE TABLE IF NOT EXISTS archive (
    store        TEXT NOT NULL,
    ref          TEXT NOT NULL,
    text         TEXT NOT NULL,
    date         TEXT,
    uses         INTEGER NOT NULL DEFAULT 0,
    forgotten_at REAL NOT NULL,
    expires_at   REAL NOT NULL,
    fields       TEXT,
    cues         TEXT,
    PRIMARY KEY (store, ref)
)
"""


@dataclass
class Record:
    store: str
    ref: str
    text: str | None
    date: str | None
    uses: int
    forgotten_at: float
    expires_at: float
    fields: dict = field(default_factory=dict)
    cues: list = field(default_factory=list)


def _record(row):
    """A Record from a row of the columns store .. expires_at plus the `fields` and `cues` JSON (or NULL)."""
    fields = json.loads(row[7]) if row[7] else {}
    cues = json.loads(row[8]) if row[8] else []
    return Record(row[0], row[1], row[2], row[3], row[4], row[5], row[6],
                  fields=fields if isinstance(fields, dict) else {},
                  cues=[cue for cue in cues if isinstance(cue, str)] if isinstance(cues, list) else [])


class Archive:
    def __init__(self, path):
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        with self._lock:
            if str(path) != ":memory:":
                self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute(_SCHEMA)
            self._migrate()

    def _columns(self):
        return [r[1] for r in self._db.execute("PRAGMA table_info(archive)").fetchall()]

    def _migrate(self):
        """An archive file from before the record fields, or from before the recall cues, gets the column (its
        rows have none)."""
        for column in ("fields", "cues"):
            if column in self._columns():
                continue
            try:
                self._db.execute("ALTER TABLE archive ADD COLUMN %s TEXT" % column)
            except sqlite3.OperationalError:
                # Another process (a command next to a running gateway) migrated first.
                if column not in self._columns():
                    raise

    def add(self, store, ref, text, date, uses, forgotten_at, expires_at, fields=None, cues=None):
        """Archive one memory; `fields` is its record fields (a dict, none when empty) and `cues` its recall cues
        (a list of strings in their order, none when empty)."""
        encoded = json.dumps(fields, sort_keys=True, ensure_ascii=False) if fields else None
        phrases = json.dumps(list(cues), ensure_ascii=False) if cues else None
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO archive (store, ref, text, date, uses, forgotten_at, expires_at, fields, "
                "cues) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (store, ref, text, date, uses, forgotten_at, expires_at, encoded, phrases))

    def get(self, store, ref):
        with self._lock:
            row = self._db.execute(
                "SELECT store, ref, text, date, uses, forgotten_at, expires_at, fields, cues FROM archive "
                "WHERE store = ? AND ref = ?", (store, ref)).fetchone()
        return _record(row) if row else None

    def list(self, store=None):
        """Records without their text, oldest forgotten first."""
        sql = "SELECT store, ref, NULL, date, uses, forgotten_at, expires_at, NULL, NULL FROM archive"
        args: tuple[str, ...] = ()
        if store is not None:
            sql += " WHERE store = ?"
            args = (store,)
        with self._lock:
            rows = self._db.execute(sql + " ORDER BY forgotten_at, store, ref", args).fetchall()
        return [_record(r) for r in rows]

    def remove(self, store, ref):
        with self._lock:
            self._db.execute("DELETE FROM archive WHERE store = ? AND ref = ?", (store, ref))

    def purge(self, now):
        """Delete what has expired; returns how many."""
        with self._lock:
            return self._db.execute("DELETE FROM archive WHERE expires_at <= ?", (now,)).rowcount

    def count(self):
        with self._lock:
            return self._db.execute("SELECT COUNT(*) FROM archive").fetchone()[0]

    def close(self):
        with self._lock:
            self._db.close()
