"""How long the one-time index migration of a `sqlite` store takes (scheme 2 -> scheme 3), and what it does to the file.

    python -B bench/long/reindex_timing.py --shape short --n 50000
    python -B bench/long/reindex_timing.py --shape long --n 5000
    python -B bench/long/reindex_timing.py --shape long --n 30000

Builds a scheme-2 store of N synthetic memories in a temporary folder (the index of the previous version: letter pairs
and single Han ideographs in the `grams` table, marker "2"), then opens it writable, which migrates it, and prints the
seconds that took and the size of the file before and after. Nothing here is a test and nothing is kept.

`--shape short`: 40-character Chinese sentences. `--shape long`: English paragraphs of about 1,500 characters. The
text is made up: a seeded word list (Zipf-weighted, so some words are common and most are rare, like real text), no
real data. The same `--seed` gives the same store.
"""
import argparse
import itertools
import os
import random
import sqlite3
import sys
import tempfile
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, "..", "..", "src"))

from feiyu_memgate.backends.sqlite import SQLiteBackend  # noqa: E402
from feiyu_memgate.core.tidy import index_grams, normalize  # noqa: E402

OLD_SCHEMA = """
CREATE TABLE memories (
    ref TEXT PRIMARY KEY, text TEXT NOT NULL, created_at INTEGER NOT NULL, date TEXT,
    speaker TEXT, about TEXT, channel TEXT, audience TEXT, origin TEXT, event_date TEXT, kind TEXT
);
CREATE TABLE grams (gram TEXT NOT NULL, ref TEXT NOT NULL, PRIMARY KEY (gram, ref)) WITHOUT ROWID;
CREATE INDEX grams_by_ref ON grams (ref);
CREATE INDEX memories_by_created ON memories (created_at);
CREATE TABLE info (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
BATCH = 500


class Zipf:
    """Draws from a word list with weight 1/(rank + 1): a few words are common, most are rare."""

    def __init__(self, rng, vocabulary):
        self._rng = rng
        self._words = vocabulary
        self._cumulative = list(itertools.accumulate(1.0 / (i + 1) for i in range(len(vocabulary))))

    def __call__(self):
        return self._rng.choices(self._words, cum_weights=self._cumulative)[0]


def chinese_texts(rng, n):
    """n sentences of exactly 40 characters from a list of 3,000 two-character words."""
    han = [chr(0x4E00 + i) for i in range(3000)]
    draw = Zipf(rng, ["".join(rng.sample(han, 2)) for _ in range(3000)])
    for _ in range(n):
        text = ""
        while len(text) < 40:
            text += draw()
        yield text[:40]


def english_texts(rng, n):
    """n paragraphs of about 1,500 characters from a list of 6,000 made-up words."""
    syllables = ["ba", "ke", "mi", "to", "ru", "sa", "len", "dor", "an", "el", "in", "or", "ta", "ven", "mar", "the"]
    draw = Zipf(rng, ["".join(rng.choice(syllables) for _ in range(rng.randint(1, 4))) for _ in range(6000)])
    for _ in range(n):
        parts = []
        size = 0
        while size < 1500:
            sentence = " ".join(draw() for _ in range(rng.randint(8, 16)))
            sentence = sentence.capitalize() + "."
            parts.append(sentence)
            size += len(sentence) + 1
        yield " ".join(parts)


def build_old_store(path, texts):
    db = sqlite3.connect(path)
    try:
        db.executescript(OLD_SCHEMA)
        memories, grams = [], []
        for i, text in enumerate(texts):
            ref = "m%d" % i
            memories.append((ref, text, i))
            grams.extend((g, ref) for g in index_grams(normalize(text), True))
            if len(memories) == BATCH:
                flush(db, memories, grams)
                memories, grams = [], []
        flush(db, memories, grams)
        db.execute("INSERT INTO info VALUES ('gram_scheme', '2')")
        db.commit()
    finally:
        db.close()


def flush(db, memories, grams):
    db.executemany("INSERT INTO memories (ref, text, created_at) VALUES (?, ?, ?)", memories)
    db.executemany("INSERT OR IGNORE INTO grams (gram, ref) VALUES (?, ?)", grams)


def file_size(path):
    return sum(os.path.getsize(p) for p in (path, path + "-wal", path + "-shm") if os.path.exists(p))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--shape", choices=("short", "long"), required=True)
    parser.add_argument("--n", type=int, required=True, help="number of memories")
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args(argv)
    rng = random.Random(args.seed)
    texts = chinese_texts(rng, args.n) if args.shape == "short" else english_texts(rng, args.n)
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "timing.db")
        started = time.perf_counter()
        build_old_store(path, texts)
        built = time.perf_counter() - started
        before = file_size(path)
        started = time.perf_counter()
        store = SQLiteBackend(path)  # a writable open: this is the migration
        migrated = time.perf_counter() - started
        found = store.count()
        store.close()
        after = file_size(path)
    print("shape %s, n %d, memories %d" % (args.shape, args.n, found))
    print("built the scheme-2 store in %.1f s" % built)
    print("migration: %.2f s" % migrated)
    print("file before %.1f MB, after %.1f MB (x%.2f)" % (before / 1e6, after / 1e6, after / before))


if __name__ == "__main__":
    main()
