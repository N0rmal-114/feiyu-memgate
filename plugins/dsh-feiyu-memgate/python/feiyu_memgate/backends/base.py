"""The backend slot: where memories live and how they are searched.

A backend is one store of memories (one account, one database file, one index).
The gateway never assumes how it searches: a vector index, a keyword index and a
plain list are all fine, as long as find() returns scores in 0..1.

Standard library only.
"""
import abc
import collections.abc
import datetime
import uuid

from ..model import (FIELDS, MAX_FIELD, MOODS, Hit, clean_cues, clean_fields, memory_day,  # noqa: F401 - memory_day for the stores
                     valid_event_date, valid_mood)

DEFAULT_BUDGET = 10.0  # seconds for one find() when the caller gives none (the backends that use it)

HAS_META = "meta" in getattr(Hit, "__dataclass_fields__", {})


def message_date(message, default=None):
    """The date ("YYYY-MM-DD") a message says it was written, else `default`.

    Taken from the optional `time` field when it is a string that starts with a real calendar date
    in YYYY-MM-DD form, followed by nothing, "T" or a space ("2026-11-17", "2026-11-17T08:30:00+08:00",
    "2026-11-17 08:30"). Anything else gives `default`. Never raises.
    """
    if not isinstance(message, dict):
        return default
    value = message.get("time")
    if not isinstance(value, str) or len(value) < 10 or (len(value) > 10 and value[10] not in "T "):
        return default
    head = value[:10]
    if not (head[:4].isdigit() and head[4] == "-" and head[5:7].isdigit() and head[7] == "-" and head[8:].isdigit()):
        return default
    try:
        datetime.date.fromisoformat(head)
    except ValueError:
        return default
    return head


def today():
    """Today's date in UTC as "YYYY-MM-DD"."""
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")


MAX_DATED = 50  # the most memories one dated() call lists
MAX_NEAR = 2000  # the most characters of the `near` text of a by_mood() call
MAX_MOOD_SCAN = 1000  # the most memories of one mood a by_mood() call with `near` scores (the newest ones)


def dated_args(start, end, limit):
    """(start, end, limit) of a dated() call, checked: two real days written YYYY-MM-DD and a whole number of
    memories from 1 to MAX_DATED. ValueError (never carrying the values) when one is not."""
    if not (valid_event_date(start) and valid_event_date(end)):
        raise ValueError("start and end must be real days written YYYY-MM-DD")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_DATED:
        raise ValueError("limit must be a whole number from 1 to %d" % MAX_DATED)
    return start, end, limit


def mood_args(mood, limit):
    """(mood, limit) of a by_mood() call, checked: one of model.MOODS and a whole number of memories from 1 to
    MAX_DATED. ValueError (never carrying the values) when one is not."""
    if not valid_mood(mood):
        raise ValueError("mood must be one of %s" % ", ".join(MOODS))
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_DATED:
        raise ValueError("limit must be a whole number from 1 to %d" % MAX_DATED)
    return mood, limit


def near_arg(near):
    """`near` of a by_mood() call, checked: None or a string of 1 to MAX_NEAR characters. ValueError (never carrying
    the value) when it is neither."""
    if near is not None and (not isinstance(near, str) or not 1 <= len(near) <= MAX_NEAR):
        raise ValueError("near must be None or a string of 1 to %d characters" % MAX_NEAR)
    return near


def make_hit(ref, score, text, date, meta, fields=None):
    """A Hit, with `meta` (a dict) when this version of Hit has a meta field, and with a copy of `fields`
    (the memory's recorded facts) when there are any."""
    extra = {"fields": dict(fields)} if fields else {}
    if HAS_META:
        try:
            return Hit(ref=ref, score=score, text=text, date=date, meta=meta, **extra)
        except TypeError:  # pragma: no cover - a Hit whose meta has another shape
            pass
    return Hit(ref=ref, score=score, text=text, date=date, **extra)


def require_writable(backend):
    """PermissionError unless `backend.writable` is true."""
    if not backend.writable:
        raise PermissionError("this backend is read-only")


def as_roles(roles):
    """`roles` as given, except that one role name (a string) becomes a one-element tuple."""
    if isinstance(roles, str):
        roles = (roles,)
    return roles


def clamp01(value):
    """`value` held to the range 0..1."""
    return min(1.0, max(0.0, value))


def new_ref():
    """A fresh ref for a memory stored without one."""
    return "mem-" + uuid.uuid4().hex


def new_receipt():
    """A fresh receipt id for one write."""
    return "w-" + uuid.uuid4().hex


def receipt_ref(receipt, index):
    """The ref of message number `index` of the write `receipt`."""
    return "%s-%d" % (receipt, index)


def kept_messages(messages, roles, today):
    """[(index, content, date)] of the messages whose role is in `roles`; a message without a date of
    its own is dated `today`."""
    return [(i, m["content"], message_date(m, today)) for i, m in enumerate(messages) if m["role"] in roles]


def field_changes(changes):
    """`changes` of a set_fields() call as a new dict, checked: a mapping from names of model.FIELDS to a non-empty
    string of at most MAX_FIELD characters (set) or None (remove). ValueError, never carrying a value, when it is
    not a mapping, names a field that is not in FIELDS or gives a bad value; nothing has changed then."""
    if not isinstance(changes, collections.abc.Mapping):
        raise ValueError("changes must be a mapping of field names to a string or None")
    clean = {}
    for name, value in changes.items():
        if not isinstance(name, str) or name not in FIELDS:
            raise ValueError("unknown field name")
        if value is not None and (not isinstance(value, str) or not value or len(value) > MAX_FIELD):
            raise ValueError("field %s must be a non-empty string of at most %d characters or None" % (name, MAX_FIELD))
        clean[name] = value
    return clean


def message_fields(message):
    """The cleaned `fields` of a message (ValueError when they are not valid); {} when it has none."""
    return clean_fields(message.get("fields")) if isinstance(message, dict) else {}


def cue_list(cues):
    """The recall cues of one memory as a new list (model.clean_cues: stripped, repeats dropped); [] for none
    (None or an empty list). ValueError when they break the rules (not a list of at most 6 strings of 1 to 60
    characters without a line break)."""
    if cues is None or (isinstance(cues, list) and not cues):
        return []
    clean = clean_cues(cues)
    if clean is None:
        raise ValueError("cues must be a list of 1 to 6 strings of 1 to 60 characters without line breaks")
    return clean


def cue_search_options(cue_margin, use_cues):
    """(cue_margin as a float, use_cues) of a keyword store, checked: the margin is a number from 0 to 0.5 (how
    much lower than a text match a match through a recall cue counts) and use_cues is a bool. ValueError else."""
    if isinstance(cue_margin, bool) or not isinstance(cue_margin, (int, float)) or not 0.0 <= cue_margin <= 0.5:
        raise ValueError("cue_margin must be a number from 0 to 0.5")  # NaN fails the comparison too
    if not isinstance(use_cues, bool):
        raise ValueError("use_cues must be true or false")
    return float(cue_margin), use_cues


def message_cues(message):
    """The cleaned `cues` of a message (ValueError when they are not valid); [] when it has none."""
    return cue_list(message.get("cues")) if isinstance(message, dict) else []


def item_cues(item):
    """The cleaned cues of one item given to put_many(): only a dict item can carry them ("cues"); [] otherwise."""
    return cue_list(item.get("cues")) if isinstance(item, dict) else []


def parse_record(item):
    """(text, ref, date, fields) of one item given to put_many(): a text, a (text, ref, date) tuple (ref
    and date optional) or a dict with "text" and optionally "ref", "date" and "fields" (a dict, see
    model.FIELDS). The ref is made when missing; only a dict item can carry fields. ValueError when the
    text is not a non-empty string or the fields are not valid."""
    if isinstance(item, str):
        item = (item,)
    fields = {}
    if isinstance(item, dict):
        text, ref, date = item.get("text"), item.get("ref"), item.get("date")
        fields = clean_fields(item.get("fields"))
    else:
        text, ref, date = (tuple(item) + (None, None))[:3]
    if not isinstance(text, str) or not text.strip():
        raise ValueError("a memory text must be a non-empty string")
    return text, ref or new_ref(), date, fields


def parse_item(item):
    """(text, ref, date) of one item given to put_many(): see parse_record, which also gives the fields."""
    text, ref, date, _ = parse_record(item)
    return text, ref, date


class MemoryBackend(abc.ABC):
    """Subclass this (or just provide the same methods) and register it:

        @register("backend", "mine")
        class MyBackend(MemoryBackend):
            ...

    Every call takes `timeout` (seconds, the total budget for the call; None means
    the backend's own default) and `ctl`. `ctl` is a cancellation handle: a backend
    that opens a socket calls ctl.attach(sock) right after connecting and
    ctl.detach() when done, so the gateway can cut a call that ran out of time.
    ctl also has `cancelled` (bool, True once the caller gave up) and `on_cancel(fn)` (calls fn
    from the cancelling thread); a backend that works in-process (a database query) checks them
    to stop early. Read them with getattr: ctl may be None or lack them. A backend without
    sockets and without long work ignores ctl.

    Score lines: `default_min_score` and `default_relative_ratio` (optional) are the lines of the "precise"
    profile; the `default_` prefix is historical, it does not mean the default profile. `broad_min_score` and
    `broad_relative_ratio` are those of "broad", which is the default profile of the stages. A backend that
    declares no broad line keeps its `default_` line under either profile. `excerpt_min_score` (optional) is
    what a memory longer than the whole character budget has to score before the `budget` stage delivers an
    excerpt of it; a backend that declares none is held to its `default_` line there.

    Failures raise BackendError (or any exception): the gateway counts the store
    as failed for this request and goes on with the others. Error messages must not
    contain memory text or keys.

    Optional capabilities (not abstract; a backend without them simply cannot be managed
    by forgetting, and the caller checks with hasattr):

        refs()                          -> iterable of (ref, date or None) for EVERY memory
                                           in the store; date is "YYYY-MM-DD" when known.
                                           Must not load all texts into memory.
        delete(ref)                     -> True when the memory existed and is gone now.
                                           Needs writable=True (PermissionError otherwise).
        put(text, ref=None, date=None)  -> ref. Stores one memory text as it is (creates or
                                           replaces). Needs writable=True. A backend with
                                           `stores_fields` True also takes `fields=None` (see below), and
                                           `stores_cues` True also takes `cues=None` (see below).
        records()                       -> iterable of {"ref", "text", "date", "fields"} dicts for every
                                           memory, in the order of items() (only backends that keep fields
                                           and have items() offer it). A backend that keeps cues adds
                                           "cues": [the texts, in order] to the record of a memory that has some.
        record(ref)                     -> that dict for one memory; KeyError when it does not exist.
        set_fields(ref, changes, timeout=None, ctl=None)
                                        -> True when the memory exists, False (nothing changed) when it does not.
                                           `changes` maps names of model.FIELDS to a string (set the field) or None
                                           (remove it); only the named fields change, the text, date, cues, vectors
                                           and index stay as they are. PermissionError on a read-only store (or one
                                           that keeps no fields), ValueError, before anything changes, for a name
                                           that is not in model.FIELDS or a value that is not a non-empty string of
                                           at most MAX_FIELD characters (`field_changes` checks both). Offered by the
                                           stores that keep fields; the gateway uses it for `superseded_by` only
                                           (a client's `replaces`, the owner's /v1/memories/replaced).
        stamp_audience(level)           -> how many memories got `level`. Only for backends that keep
                                           fields. The first call gives every memory without an audience
                                           `level` and remembers that the store was stamped; later calls do
                                           nothing; a read-only store is not stamped. The gateway calls it
                                           with the store's declared level when it is built (a tenant's
                                           store each time the provider hands it out).
        checks_audience                 -> read-only property, True once the store was stamped. The
                                           `record_audience` recall stage then drops a memory whose
                                           audience is narrower than the client's (none counts as "owner").
        set_audience(level, only_missing=True)
                                        -> how many memories changed: give the memories `level`, only the
                                           ones without an audience or all of them (the `restamp` command).
                                           Also marks the store stamped.
        receipt_refs(receipt)           -> list of the refs the write `receipt` produced,
                                           or None when not known (yet) or not supported.
        neighbours(ref, limit, timeout=None, ctl=None)
                                        -> the `limit` memories most similar to the stored memory
                                           `ref`, best first, as Hit objects whose `score` is on the
                                           backend's own 0..1 relevance scale (the scale find() uses),
                                           never including `ref` itself; [] when `ref` is unknown.
                                           It takes the same `timeout` and `ctl` as find() and raises
                                           (BackendError) rather than answer partly. The `linked` recall
                                           stage uses it to bring back the memories connected with the
                                           best ones; a backend without it is simply left out of that.
        dated(start, end, limit, timeout=None, ctl=None)
                                        -> the memories whose day lies in `start`..`end` ("YYYY-MM-DD", both
                                           ends included), newest day first, a tie in the order of the ref, at
                                           most `limit` (1 to 50; ValueError outside it, and for a `start` or
                                           `end` that is not a real day). A memory's day is the `event_date` of
                                           its fields when that is a real date, else its `date`; a memory with
                                           neither is never returned (model.memory_day). The Hits carry ref, text,
                                           date and fields as find() gives them, a score of 0.0 and no meta:
                                           there is no similarity. It takes the same `timeout` and `ctl` as find()
                                           and raises (BackendError) rather than answer partly; it works on a
                                           read-only store. The `date_range` recall stage uses it to list the
                                           memories of a period; a backend without it is simply left out of that.
        by_mood(mood, limit, timeout=None, ctl=None, near=None)
                                        -> the memories whose field `mood` equals `mood` (one of model.MOODS;
                                           ValueError for any other value), newest day first (model.memory_day),
                                           a memory without a day after those with one, a tie in the order of the
                                           ref, at most `limit` (1 to 50; ValueError outside it). The Hits carry
                                           ref, text, date and fields as find() gives them, a score of 0.0 and
                                           no meta: there is no similarity. A store whose file has no `mood`
                                           column yet answers with an empty list. It takes the same `timeout` and
                                           `ctl` as find() and raises (BackendError) rather than answer partly;
                                           it works on a read-only store. The `mood` recall stage uses it to list
                                           the memories for the owner's mood; a backend without it is simply left
                                           out of that.
                                           `near` is None (the answer above, exactly) or a string of 1 to MAX_NEAR
                                           (2000) characters (ValueError otherwise, never carrying the value; see
                                           `near_arg`). A store with `mood_near` True orders the memories of the mood by
                                           how close they are to that text instead: the similarity find(near) would give
                                           each (the same query vector, the memory's vector and its cue vectors as
                                           find() uses them), highest first, a tie newest day first and then the ref
                                           (the order is the cosine itself, so it holds below the store's floor, where
                                           every score is 0.0); the Hit.score is that similarity (0..1; without `near`
                                           it stays 0.0). Up to the newest MAX_MOOD_SCAN (1000) memories of the mood are
                                           scored, then the best `limit` of them are answered; one whose vector is
                                           missing comes last. When `near` cannot be embedded, or time runs out, or the
                                           call is cancelled, BackendError: never a partial or differently ordered
                                           answer. A store without `mood_near` accepts `near`, checks it and ignores it
                                           (newest day first, score 0.0).
    """

    # True when the backend keeps the `fields` of a memory (put(..., fields=...), a dict item of put_many(), a
    # message key "fields" of remember(); see model.FIELDS) and returns them in the Hit.fields of find() and
    # neighbours() and in records() / record(). A backend without it is never given fields.
    stores_fields = False
    # True when the backend keeps the recall `cues` of a memory: 1 to 6 short phrases that say when the memory
    # should come to mind (put(..., cues=...), a dict item of put_many() with "cues", a message key "cues" of
    # remember(); at most 6 strings of 1 to 60 characters, see model.clean_cues), returns them in records() /
    # record(), and may search by them. The gateway hands the message key "cues" only to a backend that says
    # True; for any other the cues are dropped and the write goes on. A backend without it is never given cues.
    stores_cues = False
    # True when by_mood(..., near=text) orders the memories of a mood by how close they are to `text` (see
    # by_mood above); False when it takes `near` and ignores it. The `mood` recall stage with `pick = "similar"`
    # only passes `near` to a store that says True.
    mood_near = False
    # False makes remember() refuse; the gateway also checks it before writing.
    writable = False
    # True when write_state() can tell what became of a write. The gateway then
    # follows each write for a few minutes and reports the outcome in /healthz?deep=1.
    tracks_writes = False
    # The min_score a recall should use for this backend when the policy names none (the gateway's
    # `min_score` stage reads it). The `default_` prefix is historical: it names the line of the "precise"
    # profile, not the default profile (the default profile is "broad", see broad_* below). Scores of different
    # backends mean different things (keyword overlap, semantic similarity), so a backend states a sensible floor
    # for its own scale.
    # Optional: a backend that does not set it gets the gateway's own default.
    default_min_score: float | None = None
    # The recall-leaning counterparts, used by the `min_score` / `relative_score` stages when their option
    # `profile` is "broad", which is the stages' default (they trade precision and silence for more answered
    # questions). None means this backend has no distinct broad setting: the stages then use the default_ line
    # above under either profile.
    broad_min_score: float | None = None
    broad_relative_ratio: float | None = None

    @abc.abstractmethod
    def find(self, query, limit, timeout=None, ctl=None):
        """Up to `limit` Hit objects for `query`, any order."""

    def read(self, ref, timeout=None, ctl=None):
        """The full text of one memory. Only called for a hit whose text was empty."""
        raise NotImplementedError

    def remember(self, messages, timeout=None, ctl=None):
        """Store `messages` ([{"role": "user" | "assistant", "content": str}]).

        Returns a receipt id (a string) for this write. What "store" means is up to
        the backend: keep the text as it is, or hand it to a model that extracts facts.
        Returns None when nothing was kept (no message matched the roles it keeps).
        """
        raise PermissionError("this backend is read-only")

    def health(self, timeout=2.0):
        """True when the backend can answer. Never raises."""
        return True

    def write_state(self, receipt, timeout=None):
        """What became of the write `receipt`: "saved", "empty" (processed, nothing
        kept) or None (not finished yet). Only used when tracks_writes is True."""
        return "saved"

    def close(self):
        """Release what the backend holds (files, connections)."""
