"""In-memory backend: a list in this process, searched by shared characters.

No model, no files, nothing kept after the process ends. It exists for tests,
demos and as the smallest example of a backend. Standard library only.

Scoring is the same as the sqlite backend's: IDF-weighted containment of the query's terms (`tidy.terms`,
scheme 3: whole words for Latin text, digits and other alphabets; character bigrams and single Han ideographs
for Chinese, Japanese and Korean text), where a term's weight comes from how many of the memories held here
contain it (the counts are kept up to date by put and delete) and a whole word counts once for each pair
of adjacent characters in it (`tidy.term_factor`).

The record fields of a memory (model.FIELDS) are kept in a second mapping beside `_items`, which keeps its
(text, date) shape; `find` returns them in `Hit.fields` and `records()` / `record(ref)` with the memory.
`set_fields(ref, changes)` changes named fields of one memory and nothing else (base.py).

Recall cues (`stores_cues`): the cues of a memory (put(..., cues=...), a message key "cues") are kept in a third
mapping and come back as "cues" in `records()` / `record(ref)`. Replacing a ref replaces its cues (none given:
the old ones go); deleting a memory deletes them.

Searching by cues: the terms of every cue are counted apart from the text's terms, and the weight of a query term
counts the memories whose text holds it plus the cues that hold it, out of memories plus cues (with no cue in
the store: exactly the number above). A memory with cues scores `max(text score, best cue score - cue_margin)`,
a cue's score being the same containment as a text's; a hit that owes its score to a cue has
`Hit.meta["via"] = "cue"`. Options: `cue_margin` (0 to 0.5, default 0.0) and `use_cues` (default True; False
searches the text alone). A store with no cue answers as it did before cues were searched.

Audiences: `stamp_audience(level)` gives every memory without an audience `level` the first time it is called
and sets a flag; `checks_audience` is True from then on (the `record_audience` recall stage then reads each
memory's audience, one without counting as "owner"). `set_audience(level, only_missing)` changes it later on
purpose. Memories put without an audience after the stamp stay without one.
"""
import collections
import threading

from ..core.tidy import PreparedQuery, gram_weights, terms
from ..errors import BackendError
from ..registry import register
from ..model import AUDIENCES, Hit, clean_fields
from .base import (MemoryBackend, cue_list, cue_search_options, dated_args, field_changes, make_hit, memory_day,
                   message_cues, message_date, message_fields, mood_args, near_arg, new_receipt, new_ref, receipt_ref,
                   require_writable)


@register("backend", "inmemory")
class InMemoryBackend(MemoryBackend):
    """Options: writable (default True), memories (texts to start with), cue_margin (0 to 0.5, default 0.0),
    use_cues (default True)."""

    # Scores are IDF-weighted keyword overlap: the gateway's min_score stage starts from this
    # (the same scoring as the sqlite backend, chosen on the development set bench/dev).
    default_min_score = 0.30
    default_relative_ratio = 0.75  # see the sqlite backend
    broad_min_score = 0.25  # the "broad" profile, same numbers and rule as the sqlite backend
    broad_relative_ratio = 0.70
    excerpt_min_score = 0.50  # the line for delivering an excerpt of a long memory, see the sqlite backend
    stores_fields = True  # the record fields (model.FIELDS) are kept beside text and date
    stores_cues = True  # the recall cues are kept too, and searched (see the module docstring)
    cue_search = "keyword"  # how this store searches cues (a hybrid store reads it)

    def __init__(self, writable=True, memories=(), cue_margin=0.0, use_cues=True):
        self.cue_margin, self.use_cues = cue_search_options(cue_margin, use_cues)
        self.writable = bool(writable)
        self._lock = threading.Lock()
        self._items = {}  # ref -> (text, date or None)
        self._fields = {}  # ref -> the record fields of that memory (only memories that have some)
        self._cues = {}  # ref -> the recall cues of that memory, in order (only memories that have some)
        self._frequency: collections.Counter[str] = collections.Counter()  # gram -> how many memories hold it
        # term -> how many cues hold it (a cue counts once per term), kept up to date with `_cues`
        self._cue_frequency: collections.Counter[str] = collections.Counter()
        self._stamped = False  # stamp_audience() has run (see checks_audience)
        for text in memories:
            self._store(text)  # seeding works for a read-only store too

    def put(self, text, ref=None, date=None, fields=None, cues=None):
        """Store one memory text as it is and return its ref (an existing ref is replaced, fields and cues
        included: a put without them clears the old ones)."""
        require_writable(self)
        return self._store(text, ref, date, clean_fields(fields), cue_list(cues))

    def _store(self, text, ref=None, date=None, fields=None, cues=()):
        ref = ref or new_ref()
        grams = terms(text)
        with self._lock:
            self._forget_grams(ref)  # replacing a ref must not count its old text twice
            self._set(ref, text, date, fields, cues)
            self._frequency.update(grams)
        return ref

    def _set(self, ref, text, date, fields, cues=()):
        """Keep one memory with its fields and cues (a replaced memory loses the old ones). Under the lock."""
        self._items[ref] = (text, date)
        if fields:
            self._fields[ref] = dict(fields)
        else:
            self._fields.pop(ref, None)
        self._forget_cues(ref)
        if cues:
            self._cues[ref] = list(cues)
            for cue in cues:
                self._cue_frequency.update(terms(cue))

    def set_cues(self, ref, cues):
        """Replace the recall cues of the stored memory `ref` with `cues` (an empty list or None removes them);
        everything else about the memory stays. True when the memory exists, False (nothing changed) when not."""
        require_writable(self)
        if not self.stores_cues:
            raise PermissionError("this store keeps no recall cues")
        cues = cue_list(cues)
        with self._lock:
            if ref not in self._items:
                return False
            self._forget_cues(ref)
            if cues:
                self._cues[ref] = list(cues)
                for cue in cues:
                    self._cue_frequency.update(terms(cue))
            return True

    def set_fields(self, ref, changes, timeout=None, ctl=None):
        """Change the named record fields of the stored memory `ref`: a string sets one, None removes it (see
        base.py); the text, date and cues stay. True when the memory exists, False (nothing changed) when not."""
        require_writable(self)
        changes = field_changes(changes)
        with self._lock:
            if ref not in self._items:
                return False
            fields = dict(self._fields.get(ref, {}))
            for name, value in changes.items():
                if value is None:
                    fields.pop(name, None)
                else:
                    fields[name] = value
            if fields:
                self._fields[ref] = fields
            else:
                self._fields.pop(ref, None)
            return True

    def _forget_cues(self, ref):
        """Take the cues of the memory `ref` (if any) away and out of the counts. Under the lock."""
        for cue in self._cues.pop(ref, ()):
            for term in terms(cue):
                if self._cue_frequency[term] <= 1:
                    del self._cue_frequency[term]
                else:
                    self._cue_frequency[term] -= 1

    def _forget_grams(self, ref):
        """Take the grams of the memory stored under `ref` (if any) out of the counts. Under the lock."""
        old = self._items.get(ref)
        if old is None:
            return
        for gram in terms(old[0]):
            if self._frequency[gram] <= 1:
                del self._frequency[gram]
            else:
                self._frequency[gram] -= 1

    def refs(self):
        """[(ref, date or None)] for every memory (a snapshot, safe to delete while walking it)."""
        with self._lock:
            return [(ref, date) for ref, (_text, date) in self._items.items()]

    def delete(self, ref):
        """True when the memory existed and is gone now."""
        require_writable(self)
        with self._lock:
            if ref not in self._items:
                return False
            self._forget_grams(ref)
            del self._items[ref]
            self._fields.pop(ref, None)
            self._forget_cues(ref)
            return True

    def receipt_refs(self, receipt):
        """The refs remember() made for `receipt` ("<receipt>-<index>"); a write is final at once.
        Messages that were not kept leave no ref, so a deleted one is simply absent."""
        prefix = receipt + "-" if isinstance(receipt, str) and receipt else None
        if prefix is None:
            return None
        with self._lock:
            return [ref for ref in self._items if ref.startswith(prefix)]

    def dated(self, start, end, limit, timeout=None, ctl=None):
        """The memories whose day lies in `start`..`end` ("YYYY-MM-DD", both included), newest day first, a tie in
        the order of the ref, at most `limit` (1 to 50), as Hit objects with a score of 0.0 (see base.py). Nothing
        here can run out of time, so `timeout` and `ctl` are not used."""
        start, end, limit = dated_args(start, end, limit)
        with self._lock:
            found = []
            for ref, (text, date) in self._items.items():
                fields = self._fields.get(ref)
                day = memory_day(date, fields)
                if day is not None and start <= day <= end:
                    found.append((day, ref, text, date, dict(fields or {})))
        found.sort(key=lambda row: row[1])  # the ref order first; the sort by day below is stable
        found.sort(key=lambda row: row[0], reverse=True)
        return [make_hit(ref, 0.0, text, date, {}, fields) for _day, ref, text, date, fields in found[:limit]]

    def by_mood(self, mood, limit, timeout=None, ctl=None, near=None):
        """The memories whose field `mood` equals `mood`, newest day first (a memory without a day after those with
        one), a tie in the order of the ref, at most `limit` (1 to 50), as Hit objects with a score of 0.0 (see
        base.py). Nothing here can run out of time, so `timeout` and `ctl` are not used. `near` is checked and
        ignored: there is no similarity here (`mood_near` is False)."""
        mood, limit = mood_args(mood, limit)
        near_arg(near)
        with self._lock:
            found = []
            for ref, (text, date) in self._items.items():
                fields = self._fields.get(ref)
                if fields and fields.get("mood") == mood:
                    found.append((memory_day(date, fields) or "", ref, text, date, dict(fields)))
        found.sort(key=lambda row: row[1])  # the ref order first; the sorts below are stable
        found.sort(key=lambda row: row[0], reverse=True)  # "" (no day) sorts last when newest first
        return [make_hit(ref, 0.0, text, date, {}, fields) for _day, ref, text, date, fields in found[:limit]]

    def search_by_cues(self, on):
        """Switch searching by cues on or off (a hybrid store does it for its keyword child). Off searches the
        text alone, as `use_cues = false` does; the cues stay stored."""
        self.use_cues = bool(on)

    def find(self, query, limit, timeout=None, ctl=None):
        prepared = PreparedQuery(query)  # normalised once, not once per memory
        with self._lock:
            items = [(ref, text, date, self._fields.get(ref), self._cues.get(ref) if self.use_cues else None)
                     for ref, (text, date) in self._items.items()]
            n_cues = sum(len(cues) for *_rest, cues in items if cues)
            if len(prepared.norm) >= 2:  # the weights are read under the lock: they match `items`
                if n_cues:  # texts and cues count together, out of memories plus cues
                    def frequency(term):
                        return self._frequency.get(term, 0) + self._cue_frequency.get(term, 0)
                    prepared = PreparedQuery(query, gram_weights(query, frequency, len(items) + n_cues))
                else:
                    prepared = PreparedQuery(query, gram_weights(query, self._frequency.get, len(items)))
        hits = []
        for ref, text, date, fields, cues in items:
            score, via = prepared.score(text), False
            for cue in cues or ():
                cue_score = prepared.score(cue) - self.cue_margin
                if cue_score > score:
                    score, via = cue_score, True
            if score > 0:
                hit = Hit(ref=ref, score=score, text=text, date=date, fields=dict(fields or {}))
                if via:
                    hit.meta["via"] = "cue"
                hits.append(hit)
        hits.sort(key=lambda h: -h.score)
        return hits[:limit]

    def read(self, ref, timeout=None, ctl=None):
        with self._lock:
            return self._items[ref][0]

    def records(self):
        """[{"ref", "text", "date", "fields"}] of every memory, in the order they were stored (a snapshot);
        a memory that has recall cues also has "cues": [the texts, in order]."""
        with self._lock:
            return iter([self._record(ref, text, date) for ref, (text, date) in self._items.items()])

    def _record(self, ref, text, date):
        """The record dict of one memory. Under the lock."""
        record = {"ref": ref, "text": text, "date": date, "fields": dict(self._fields.get(ref, {}))}
        if ref in self._cues:
            record["cues"] = list(self._cues[ref])
        return record

    @property
    def checks_audience(self):
        """True once the store was stamped (stamp_audience, set_audience)."""
        return self._stamped

    @staticmethod
    def _level(level):
        if level not in AUDIENCES:
            raise ValueError("an audience must be one of %s" % ", ".join(AUDIENCES))
        return level

    def stamp_audience(self, level):
        """The first time it is called: give every memory without an audience `level` and remember that the
        store was stamped. Later calls do nothing, and a read-only store is not stamped. Returns how many
        memories got the level."""
        self._level(level)
        if self._stamped or not self.writable:
            return 0
        with self._lock:
            if self._stamped:
                return 0
            changed = self._set_audience(level, True)
            self._stamped = True
        return changed

    def set_audience(self, level, only_missing=True):
        """Give the memories `level` as their audience: only those without one (`only_missing`), or every
        memory. Also marks the store stamped. Returns how many memories changed (0 on a read-only store)."""
        self._level(level)
        if not self.writable:
            return 0
        with self._lock:
            changed = self._set_audience(level, only_missing)
            self._stamped = True
        return changed

    def _set_audience(self, level, only_missing):
        """Under the lock: set the audience of the memories and count the ones that changed."""
        changed = 0
        for ref in self._items:
            fields = self._fields.setdefault(ref, {})
            current = fields.get("audience")
            if current == level or (only_missing and current is not None):
                continue
            fields["audience"] = level
            changed += 1
        return changed

    def record(self, ref):
        """{"ref", "text", "date", "fields"} of one memory (and "cues" when it has some); KeyError when it is
        not stored."""
        with self._lock:
            text, date = self._items[ref]
            return self._record(ref, text, date)

    def remember(self, messages, timeout=None, ctl=None):
        """All or nothing: every row is prepared first, then all are stored under one hold of the
        lock. A failure while preparing, or a caller that has given up (`ctl.cancelled`) when the
        write is about to be applied, stores nothing (BackendError for the cancelled call)."""
        require_writable(self)
        receipt = new_receipt()
        rows = []  # (ref, text, date, grams, fields, cues)
        for index, message in enumerate(messages):
            if message["role"] == "user":
                text = message["content"]
                rows.append((receipt_ref(receipt, index), text, message_date(message),
                             terms(text), message_fields(message), message_cues(message)))
        if not rows:
            return None  # nothing kept: no receipt for nothing
        with self._lock:
            if ctl is not None and ctl.cancelled:
                raise BackendError("cancelled")
            for ref, text, date, grams, fields, cues in rows:
                self._forget_grams(ref)  # replacing a ref must not count its old text twice
                self._set(ref, text, date, fields, cues)
                self._frequency.update(grams)
        return receipt
