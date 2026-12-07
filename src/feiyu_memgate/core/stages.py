"""The built-in recall stages. Each one is small on purpose: take the ones you want,
order them in the configuration, and write your own next to them (docs/pieces.md).

Standard library only.
"""
import datetime
import math
import sys
from typing import Any

from ..errors import ConfigError
from ..model import AUDIENCES, MARK_FIELD, Candidate, memory_day, valid_event_date, valid_mood
from ..registry import register
from . import dates, tidy
from .recall import DEFER, DROP, KEEP, RecallStage, _hits

PROBE_MARKER = "FEIYU-PROBE-"
MAX_ITEM_CHARS = 64 * 1024
MAX_OUTPUT_CHARS = 1500
EXCERPT_CHARS = 600
EXCERPT_ROOM = 200
MAX_READS = 3
MIN_SCORE = 0.5
RELATIVE_RATIO = 0.6


# "broad" is the default of the stages that take a profile; "precise" is the profile a user switches to.
PROFILES = ("precise", "broad")
DEFAULT_PROFILE = "broad"


def _fraction(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 1


def check_profile(stage, profile):
    """The profile name, or a ConfigError naming `stage` when it is not one of PROFILES."""
    if profile not in PROFILES:
        raise ConfigError("%s: profile must be one of %s" % (stage, ", ".join(PROFILES)))
    return profile


def _declared(store, profile, default_attr, broad_attr, valid, fallback):
    """The score line a store declares for `profile`: its broad value when the profile is "broad" and the
    store has one (a valid, non-None attribute), else its default value, else `fallback`."""
    if profile == "broad":
        broad = getattr(store, broad_attr, None)
        if valid(broad):
            return broad
    declared = getattr(store, default_attr, fallback)
    return declared if valid(declared) else fallback


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


@register("recall_stage", "min_score")
class MinScore(RecallStage):
    """Drop candidates under a similarity threshold.

    The threshold of a candidate is per_store[its source], else value when set, else the
    store's own default_min_score (a keyword backend declares a lower one than a vector
    backend, whose scores live on another scale), else 0.5.
    Options: value (default None: each store's own default), per_store ({store name: threshold}),
    profile ("broad", the default: the store's `broad_min_score`, a lower line that answers more questions
    and lets more noise through; or "precise": the store's `default_min_score`, about one memory per question).
    A store that declares no broad line keeps its `default_` line under either profile.
    An explicit value or per_store entry wins over the profile.
    """

    def __init__(self, value=None, per_store=None, profile="broad"):
        self.value = value
        self.per_store = dict(per_store or {})
        self.profile = check_profile("min_score", profile)

    def threshold(self, candidate):
        if candidate.source in self.per_store:
            return self.per_store[candidate.source]
        if self.value is not None:
            return self.value
        if self.profile == "broad" and (getattr(candidate, "meta", None) or {}).get("cued") is True:
            cued = getattr(candidate.store, "broad_cued_min_score", None)
            if _number(cued):  # a memory with recall cues can be found two ways: its match has to be stronger
                return cued
        return _declared(candidate.store, self.profile, "default_min_score", "broad_min_score", _number, MIN_SCORE)

    def prepare(self, candidates, ctx):
        return [c for c in candidates if c.score >= self.threshold(c)]


@register("recall_stage", "relative_score")
class RelativeScore(RecallStage):
    """Drop candidates that score far below the best one of this request.

    The best candidate is the top-scoring one that reached this stage (so, after `min_score`, one
    that passed the threshold). A candidate stays when its score is at least `ratio` x the best
    score and, when `gap` is set, at least best - gap. Where one memory stands clear of the rest
    (the usual case in vector search) this removes the noise behind it without a global threshold;
    where several memories score alike they all stay. It only compares candidates with each other:
    a request whose best score is poor still keeps that best one, so `min_score` stays the stage
    that decides whether anything is worth saying.

    Scores of different backends spread differently (keyword scores of the right memory are often
    close to those of a wrong one, vector scores usually are not), so like `min_score` the ratio
    defaults to the store's own `default_relative_ratio`, else 0.6.

    Put it after every stage that changes scores (`min_score`, `source_weight`, `freshness`): it
    then compares the scores that decide the order. Options: ratio (0..1; default None: each
    store's own; 0 keeps everything), gap (a score difference, default None: no gap rule), profile
    ("broad", the default: the store's `broad_relative_ratio`, which keeps more candidates; or "precise": the
    store's `default_relative_ratio`; a store that declares no broad line keeps its `default_` line under
    either profile). An explicit ratio wins over the profile.
    """

    cheap = True

    def __init__(self, ratio=None, gap=None, profile="broad"):
        self.profile = check_profile("relative_score", profile)
        if ratio is not None and not _fraction(ratio):
            raise ConfigError("relative_score: ratio must be a number between 0 and 1")
        if gap is not None and (isinstance(gap, bool) or not isinstance(gap, (int, float))
                                or not math.isfinite(gap) or gap < 0):
            raise ConfigError("relative_score: gap must be a number >= 0 or absent")
        self.ratio = None if ratio is None else float(ratio)
        self.gap = None if gap is None else float(gap)

    def ratio_of(self, candidate):
        if self.ratio is not None:
            return self.ratio
        return float(_declared(candidate.store, self.profile, "default_relative_ratio", "broad_relative_ratio",
                               _fraction, RELATIVE_RATIO))

    def cutoff(self, candidate, best):
        """The lowest score that stays for `candidate` when the best score is `best`."""
        line = self.ratio_of(candidate) * best
        if self.gap is not None:
            line = max(line, best - self.gap)
        return line

    def prepare(self, candidates, ctx):
        if not candidates:
            return candidates
        best = max(c.score for c in candidates)
        return [c for c in candidates if c.score >= self.cutoff(c, best)]


@register("recall_stage", "source_weight")
class SourceWeight(RecallStage):
    """Multiply the score by a weight per store, so one source ranks before another.

    Put it after min_score: the threshold then looks at similarity only.
    Options: weights ({store name: weight}), default (weight of unnamed stores, 1.0).
    """

    def __init__(self, weights=None, default=1.0):
        self.weights = dict(weights or {})
        self.default = default

    def prepare(self, candidates, ctx):
        for c in candidates:
            c.meta.setdefault("similarity", c.score)
            c.score = c.score * self.weights.get(c.source, self.default)
        return candidates


@register("recall_stage", "drop_marker")
class DropMarker(RecallStage):
    """Leave out memories that hold a marker string, such as the one a write test leaves behind.

    Options: markers (default ["FEIYU-PROBE-"]). Not in the default stages: nothing in this
    repository writes such markers.
    """

    cheap = True

    def __init__(self, markers=(PROBE_MARKER,)):
        self.markers = tuple(markers)

    def _marked(self, text):
        return any(marker in text for marker in self.markers)

    def prepare(self, candidates, ctx):
        return [c for c in candidates if not self._marked(c.text)]

    def admit(self, candidate, ctx):
        return DROP if self._marked(candidate.text) else KEEP


@register("recall_stage", "fill_text")
class FillText(RecallStage):
    """Read the full text of a candidate whose search result came without one.

    Reads are the only slow step after the search: at most max_reads per request, and
    none once the deadline has passed. Options: max_reads (default 3).
    """

    def __init__(self, max_reads=MAX_READS):
        self.max_reads = max_reads

    def admit(self, candidate, ctx):
        if candidate.text.strip():
            return KEEP
        reads = ctx.state.get(self, 0)
        if reads >= self.max_reads or ctx.expired():
            return DROP
        ctx.state[self] = reads + 1
        ok, text = ctx.run(lambda t: candidate.store.read(candidate.ref, max(ctx.time_left(), 0.05), t),
                           store=candidate.store)
        if not ok or not isinstance(text, str):
            return DROP
        candidate.text = text
        return KEEP


@register("recall_stage", "drop_oversize")
class DropOversize(RecallStage):
    """Drop a memory that is too long, whole (the 64 KiB guard against absurd texts; a memory only longer than the
    character budget is not dropped here: `budget` delivers it as a marked excerpt). Only the reason is noted.
    Options: max_chars (default 65536)."""

    cheap = True

    def __init__(self, max_chars=MAX_ITEM_CHARS):
        self.max_chars = max_chars

    def admit(self, candidate, ctx):
        if len(candidate.text) > self.max_chars:
            ctx.notes.append("oversize-dropped")
            return DROP
        return KEEP


@register("recall_stage", "redact")
class Redact(RecallStage):
    """Clean the whole text with the redactor chosen for this client; drop what ends up empty."""

    enforces = ("redaction",)

    def admit(self, candidate, ctx):
        candidate.text = ctx.redact(candidate.text).strip()
        return KEEP if candidate.text else DROP


@register("recall_stage", "dedupe")
class Dedupe(RecallStage):
    """Keep only the best of several near-identical memories.

    Two texts are near-identical when one contains the other, or when enough of their
    character pairs are the same. Options: overlap (default 0.8).
    """

    cheap = True

    def __init__(self, overlap=0.8):
        self.overlap = overlap

    def admit(self, candidate, ctx):
        if any(tidy.near_duplicate(candidate.text, kept.text, self.overlap) for kept in ctx.accepted):
            return DROP
        return KEEP


@register("recall_stage", "budget")
class Budget(RecallStage):
    """Cap the total characters returned. A memory that fits the room left is delivered whole. One that
    does not is left out whole and counted in "more" (a shorter one further down may still fit), unless it is
    longer than the whole budget and so could never be delivered whole: then it is delivered as one excerpt,
    at most `excerpt_chars` characters (and at most the room left), chosen by word overlap with the request's
    query and cut at sentence boundaries (`tidy.excerpt_span`). The candidate's text becomes the excerpt and
    it remembers {"start", "end", "of"} (the answer item's "excerpt"). A memory that fits the whole budget
    is never cut, in any request; the total never exceeds max_chars.
    An excerpt is only cut for a candidate whose score reaches the excerpt line: a long text holds some of the
    words of almost any question, so the line every memory has to pass (`min_score`) lets too many long ones
    through. The line is the option `excerpt_min_score` when set, else the store's own `excerpt_min_score`,
    else the store's line of the "precise" profile (`default_min_score`), else 0.5. A long memory under it is
    left out as before. A memory that fits is never held to this line.
    Options: max_chars (default 1500), excerpt (default true; false: nothing is ever cut, a memory that does
    not fit is left out whole), excerpt_chars (default 600, at least 100), excerpt_room (default 200, at least
    50: with less room left than this a long memory is left out rather than delivered as a stub),
    excerpt_min_score (default None: each store's own line; a number from 0 to 1 for every store)."""

    def __init__(self, max_chars=MAX_OUTPUT_CHARS, excerpt=True, excerpt_chars=EXCERPT_CHARS,
                 excerpt_room=EXCERPT_ROOM, excerpt_min_score=None):
        if excerpt_min_score is not None and not _fraction(excerpt_min_score):
            raise ConfigError("budget: excerpt_min_score must be a number from 0 to 1")
        if not isinstance(excerpt, bool):
            raise ConfigError("budget: excerpt must be true or false")
        if not _whole(excerpt_chars, 100, sys.maxsize):
            raise ConfigError("budget: excerpt_chars must be a whole number, at least 100")
        if not _whole(excerpt_room, 50, sys.maxsize):
            raise ConfigError("budget: excerpt_room must be a whole number, at least 50")
        self.max_chars = max_chars
        self.excerpt = excerpt
        self.excerpt_chars = excerpt_chars
        self.excerpt_room = excerpt_room
        self.excerpt_min_score = excerpt_min_score

    def excerpt_line(self, candidate):
        """The score a candidate has to reach to be delivered as an excerpt (see the class)."""
        if self.excerpt_min_score is not None:
            return self.excerpt_min_score
        for name in ("excerpt_min_score", "default_min_score"):
            declared = getattr(candidate.store, name, None)
            if _number(declared):
                return declared
        return MIN_SCORE

    def admit(self, candidate, ctx):
        room = self.max_chars - sum(len(kept.text) for kept in ctx.accepted)
        whole = candidate.text
        if len(whole) <= room:
            return KEEP
        if not self.excerpt or len(whole) <= self.max_chars or room < self.excerpt_room:
            return DEFER
        if candidate.score < self.excerpt_line(candidate):
            return DEFER
        start, end = tidy.excerpt_span(whole, ctx.query, min(self.excerpt_chars, room))
        if end <= start:
            return DEFER
        candidate.text = whole[start:end]
        candidate.excerpt = {"start": start, "end": end, "of": len(whole)}
        return KEEP


NEWER_FIRST_BAND = 0.85


def _day(date):
    """An ISO date (or date-time) string as a datetime.date; None when it is not one."""
    if not isinstance(date, str):
        return None
    try:
        return datetime.date.fromisoformat(date)
    except ValueError:
        pass
    try:
        return datetime.datetime.fromisoformat(date).date()
    except ValueError:
        return None


@register("recall_stage", "newer_first")
class NewerFirst(RecallStage):
    """Rank the newer of two competing memories first, among candidates that score alike.

    Two memories about the same thing ("lives in A", later "moved to B") often score almost the same
    for one question, so which one comes first is a coin toss; `freshness` cannot help when both are old
    (both sit at its floor). This stage compares the candidates of ONE request with each other. The
    candidates whose score is at least `band` x the best score form the band. Among the band's candidates
    with a valid ISO date, scores are exchanged so that they appear newest first. The multiset of scores
    is unchanged (thresholds after this stage, the budget and the scores the caller sees stay in the
    same range); undated candidates and candidates outside the band keep their score. The similarity
    is kept in meta["similarity"].

    It never drops anything. Which candidates are delivered changes only where the limit or the budget
    cuts the list. Cost: a newer but less relevant memory inside the band can now outrank the right
    older one.

    Put it after `min_score` and `relative_score`, so thresholds only ever see similarity
    (misplaced() reports the opposite order).

    Options:
    band      (default 0.85) in (0, 1]; 1 means only candidates tied with the best one are exchanged.
    related   (default 0 = off) in [0, 1]; when > 0 two candidates are only exchanged if the character-pair
              overlap (Jaccard of bigrams, as `dedupe` measures it) of their texts is at least this.
    min_days  (default 1) dates closer than this many days count as the same age and keep their order.
    """

    after = ("min_score", "relative_score")

    def __init__(self, band=NEWER_FIRST_BAND, related=0, min_days=1):
        if isinstance(band, bool) or not isinstance(band, (int, float)) or not 0 < band <= 1:
            raise ConfigError("newer_first: band must be above 0 and at most 1")
        if not _fraction(related):
            raise ConfigError("newer_first: related must be a number between 0 and 1")
        if (isinstance(min_days, bool) or not isinstance(min_days, (int, float))
                or not math.isfinite(min_days) or min_days < 0):
            raise ConfigError("newer_first: min_days must be a number >= 0")
        self.band = float(band)
        self.related = float(related)
        self.min_days = float(min_days)

    def _overlap(self, a, b):
        a, b = tidy.normalize(a), tidy.normalize(b)
        if len(a) < 2 or len(b) < 2:
            return 1.0 if a == b else 0.0
        ga, gb = tidy.bigrams(a), tidy.bigrams(b)
        return len(ga & gb) / len(ga | gb)

    def _newer(self, later, earlier):
        """True when `later` (ranked lower) should take the place of `earlier` (ranked higher)."""
        gap = (later[1] - earlier[1]).days
        if gap <= 0 or gap < self.min_days:
            return False
        return self.related <= 0 or self._overlap(later[0].text, earlier[0].text) >= self.related

    def prepare(self, candidates, ctx):
        if len(candidates) < 2:
            return candidates
        best = max(c.score for c in candidates)
        if best <= 0:
            return candidates
        line = self.band * best
        dated = []
        for c in sorted((c for c in candidates if c.score >= line), key=lambda c: -c.score):
            day = _day(c.date)
            if day is not None:
                dated.append((c, day))
        if len(dated) < 2:
            return candidates
        slots = [c.score for c, _ in dated]
        # Bubble the newer ones up past older, higher-scored ones. Each swap removes one inversion of
        # the real dates, so this ends; with `related` a pair that is not related simply stays.
        order = list(dated)
        moved = True
        while moved:
            moved = False
            for i in range(len(order) - 1):
                if self._newer(order[i + 1], order[i]):
                    order[i], order[i + 1] = order[i + 1], order[i]
                    moved = True
        # Equal scores stay equal after an exchange, and the recall sort is stable: the list order then
        # decides, so the band's dated candidates also take each other's places in the list, in the
        # same order (identical scores: newer first; the candidates' other places are not touched).
        places = sorted(i for i, c in enumerate(candidates) if any(c is d for d, _ in dated))
        out = list(candidates)
        for place, (c, _), score in zip(places, order, slots):
            c.meta.setdefault("similarity", c.score)
            c.score = score
            out[place] = c
        return out


LINKED_TOP = 2
LINKED_MAX_ADDED = 2
LINKED_MINIMUM = 0.60
LINKED_WAIT = 1.0  # seconds all the lookups of one request may take together at most
MIN_LOOKUP = 0.05  # seconds a lookup of `linked`, `date_range` or `superseded` is given at least


def _time_gone(ctx, until):
    """True when the time the lookups of one stage share (it ends at `until`) is used up: less than MIN_LOOKUP is
    left. Not `clock() >= until`: a timed wait may return a few milliseconds early (on Windows by up to one timer
    tick), and the stage would start one more lookup only to give it up at once."""
    return until - ctx.clock() < MIN_LOOKUP


def _whole(value, low, high):
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


@register("recall_stage", "linked")
class Linked(RecallStage):
    """Add the memories linked to the best ones: one step from what the lines let through.

    A casual remark ("最近天气有点热") is close to one memory ("主人喜欢吃冰淇淋"), and a second one
    ("上次冰淇淋掉在了地上") is close to that memory but not to the remark. After the score lines have
    decided what is delivered, this stage takes the first `top` candidates (in the order the recall will
    deliver them), asks their store for the memories most similar to each (the backend method
    `neighbours`, docs/pieces.md) and appends at most `max_added` of those whose similarity is at least
    `minimum`. It acts after the lines, so it never changes whether the gateway stays quiet: with no
    candidate it does nothing.

    Rules: only while the number of candidates is below the request's limit (the limit keeps meaning "at
    most this many memories"); a memory that is a candidate already (same store and ref) is not added; a
    memory found from two candidates counts once with its higher similarity; the best similarity first.
    An appended candidate keeps the source and store of the memory it was found from, scores
    `parent score x similarity` (never above the lowest first-hop score, so it stays behind every first-hop
    candidate in the recall's score sort and keeps its own order), and has `meta["linked_from"]` = that
    memory's ref. It then goes through the later stages like any other: texts are read by `fill_text`,
    cleaned by `redact`, and counted by `dedupe` and `budget`. The HTTP answer does not change (no field is
    added). A store without `neighbours`, a timeout or an error in it means nothing is added and one note
    "linked-failed" for the access log (no note for a store that simply has no such method). The lookups go
    through ctx.run like the reads of `fill_text`; together they wait at most 1 second and at most half of the
    time left, so a store that hangs costs the request that much and not the answer it already has.

    Put it after `min_score`, `relative_score` and `newer_first` (misplaced() reports the opposite order)
    and before `fill_text`. Options: top (default 2, 1..5), max_added (0..5; 0 switches the stage off; not
    given: 2, or 0 when `profile` is "precise"; one that is given wins under any profile), minimum (default
    0.60, 0..1; on the store's own 0..1 score scale: 0.60 was measured with bge-m3 on the embedding backend,
    other models use it unmeasured), profile (None, "precise" or "broad": the recall profile this stage follows,
    which `[recall] profile` sets like it does for the score lines; it only decides the default of max_added).
    Why: the stage was measured only with the broad profile; under precise it would add to an answer that is
    meant to be short, so there it adds nothing unless `max_added` is written.
    """

    after = ("min_score", "relative_score", "newer_first")

    def __init__(self, top=LINKED_TOP, max_added=None, minimum=LINKED_MINIMUM, profile=None):
        if not _whole(top, 1, 5):
            raise ConfigError("linked: top must be a whole number from 1 to 5")
        if profile is not None:
            check_profile("linked", profile)
        self.max_added_given = max_added is not None  # describe() tells "precise holds it back" from "written 0"
        if max_added is None:
            max_added = 0 if profile == "precise" else LINKED_MAX_ADDED
        if not _whole(max_added, 0, 5):
            raise ConfigError("linked: max_added must be a whole number from 0 to 5")
        if not _fraction(minimum):
            raise ConfigError("linked: minimum must be a number between 0 and 1")
        self.top = top
        self.max_added = max_added
        self.minimum = float(minimum)
        self.follows = profile  # not named `profile`: that name marks a score line (cli.describe)

    def prepare(self, candidates, ctx):
        room = min(self.max_added, ctx.limit - len(candidates))
        if room <= 0 or not candidates:
            return candidates
        try:
            added = self._added(candidates, room, ctx)
        except Exception as error:  # noqa: BLE001 - this stage never fails a recall
            ctx.fault("linked-failed", "stage=linked where=prepare error=%s" % type(error).__name__)
            return candidates
        return list(candidates) + added

    def _added(self, candidates, room, ctx):
        # the order the recall delivers in: best score first, a tie keeps the list order (a stable sort)
        first = sorted(candidates, key=lambda c: -c.score)[:self.top]
        taken = {(id(c.store), c.ref) for c in candidates}
        ask = room + len(candidates)  # enough that the memories already taken cannot crowd the others out
        # All the lookups together wait at most this long, and never more than half of what is left: a store
        # that hangs must not take the time the stages after this one (and the first-hop answer) need.
        until = ctx.clock() + min(LINKED_WAIT, max(ctx.time_left(), 0.0) / 2)
        found: dict[Any, list[Any]] = {}  # (id of store, ref) -> [similarity, order met, parent, hit]
        for parent in first:
            if _time_gone(ctx, until):
                break
            if not callable(getattr(parent.store, "neighbours", None)):
                continue
            store = parent.store
            ok, result = ctx.run(
                lambda ctl, s=store, p=parent: s.neighbours(p.ref, ask, max(until - ctx.clock(), MIN_LOOKUP), ctl),
                store=store, until=until)
            hits = _hits(result) if ok else None
            if hits is None:
                ctx.fault("linked-failed", "stage=linked where=neighbours error=%s" % (
                    type(result).__name__ if isinstance(result, BaseException) else "no-result"))
                continue
            for hit in hits:
                key = (id(store), hit.ref)
                if key in taken or hit.ref == parent.ref or hit.score < self.minimum:
                    continue
                if key not in found:
                    found[key] = [hit.score, len(found), parent, hit]
                elif hit.score > found[key][0]:
                    found[key][0], found[key][2], found[key][3] = hit.score, parent, hit
        ranked = sorted(found.values(), key=lambda item: (-item[0], item[1]))[:room]
        # Behind every first-hop candidate, and in the order chosen (a later one never scores above an earlier one).
        ceiling = math.nextafter(min(c.score for c in candidates), 0.0)
        out = []
        for similarity, _, parent, hit in ranked:
            ceiling = min(ceiling, parent.score * similarity)
            meta = dict(hit.meta)
            meta["similarity"] = ceiling
            meta["linked_from"] = parent.ref
            out.append(Candidate(score=ceiling, source=parent.source, store=parent.store, ref=hit.ref,
                                 text=hit.text, date=hit.date, meta=meta, fields=dict(hit.fields)))
        return out


DATE_RANGE_WAIT = 1.0  # seconds all the listings of one request may take together at most
DATE_RANGE_MODES = ("prefer", "only")
DATE_RANGE_WHEN = ("none", "always")
DATE_RANGE_FOR = ("past", "any")
MAX_DATE_LISTING = 50  # the most memories one `dated` call may list (backends.base.MAX_DATED)


def _utc_now():
    return datetime.datetime.now(datetime.timezone.utc)


@register("recall_stage", "date_range")
class DateRange(RecallStage):
    """Put the memories of the period a question names first, and list some when none of them was found.

    "上周我都忙了些啥" has no content to search by: similarity finds nothing and last week's memories are never
    offered. "去年冬天墩墩那次是怎么回事" names a topic and a period: the memories about the topic from another
    period are noise. This stage reads the date phrase of the query (core/dates.py, the table is in docs/dates.md),
    works out the range of days it means, and acts on the candidates by the day of each memory (its `event_date`
    field when that is a real date, else its `date`; `model.memory_day`).

    The query without a date phrase is left exactly as it was: the same objects, the same scores, no note. So is a
    query whose phrase is about the future when `future` is false. Otherwise:

    - `mode = "prefer"`: the candidates of the range come first and the others stay behind them. Scores are
      exchanged among all the candidates so that the ones of the range take the highest scores, each group keeping
      its own order; the multiset of scores is unchanged and the score a candidate came with is kept in
      meta["similarity"], as `newer_first` does. `mode = "only"` drops the others.
    - Listing: when `add` is above 0 and `add_when` allows it, the stores of the request (`ctx.stores`) that have the
      capability `dated` (docs/backends.md) are asked for the newest memories of the range, and at most `add` of
      them (and no more than the limit leaves after the candidates of the range) are added when they are not
      candidates already: newest first, a tie in the order of the stores. An added candidate has
      meta["by_date"] = True. Its score is spread evenly between the highest score outside the range (0.0 when
      there is none) and the lowest score inside it (1.0 when there is none), so what is added stands after the
      candidates of the range and before the others, and no score leaves 0..1. `add_when`: "none" (the default)
      only when no candidate of the range is left at this point, or "always". `add_for`: "past" (the default) lists
      only when the period the phrase names ended before today; a period that contains today or lies ahead
      ("今天", "这周", "最近", "明天", "下个月") is never listed for (its candidates are still put first or kept by
      `mode`); "any" lists for every period.
    - The listings of one request together wait at most 1 second and at most half of the time left, through
      ctx.run like the lookups of `linked`. A store that fails or runs out of time is one fault
      "date-range-failed" for the access log (names and exception types only: never the query, a date, a text or
      an id) and is skipped; a store without `dated` is left alone, without a word. A range that was found is one
      note "date-range" (no dates). The stage never fails a recall: an exception inside it is a fault and the
      candidates come back as they were given.

    "Today" is `context["today"]` of the request when that is a real "YYYY-MM-DD" string (a client that knows the
    owner's day says so), else the current time (`clock`, a function returning a datetime; tests replace it) moved by
    `utc_offset_hours` (-12 to 14, the offset of the owner's clock; default None: UTC).

    Put it after `min_score` and `relative_score` (misplaced() reports the opposite order: it acts after the score
    lines) and before `record_audience`, `fill_text`, `redact`, `dedupe` and `budget`, so that what it adds is
    checked against the audience, read, redacted and counted like any other candidate. It is not a default stage:
    a gateway that does not name it answers byte for byte as before.

    Options: mode ("prefer" or "only"; default "prefer"), add (0 to 8, default 4), add_when ("none" or "always";
    default "none"), add_for ("past" or "any"; default "past"), future (default true; false makes a phrase about the
    future count as no phrase), utc_offset_hours (default None), clock (default the UTC clock).
    """

    after = ("min_score", "relative_score")

    def __init__(self, mode="prefer", add=4, add_when="none", add_for="past", future=True, utc_offset_hours=None,
                 clock=None):
        if mode not in DATE_RANGE_MODES:
            raise ConfigError("date_range: mode must be one of %s" % ", ".join(DATE_RANGE_MODES))
        if not _whole(add, 0, 8):
            raise ConfigError("date_range: add must be a whole number from 0 to 8")
        if add_when not in DATE_RANGE_WHEN:
            raise ConfigError("date_range: add_when must be one of %s" % ", ".join(DATE_RANGE_WHEN))
        if add_for not in DATE_RANGE_FOR:
            raise ConfigError("date_range: add_for must be one of %s" % ", ".join(DATE_RANGE_FOR))
        if not isinstance(future, bool):
            raise ConfigError("date_range: future must be true or false")
        if utc_offset_hours is not None and (isinstance(utc_offset_hours, bool)
                                             or not isinstance(utc_offset_hours, (int, float))
                                             or not -12 <= utc_offset_hours <= 14):  # NaN fails the comparison too
            raise ConfigError("date_range: utc_offset_hours must be a number from -12 to 14 or absent")
        if clock is not None and not callable(clock):
            raise ConfigError("date_range: clock must be a function")
        self.mode = mode
        self.add = add
        self.add_when = add_when
        self.add_for = add_for
        self.future = future
        self.utc_offset_hours = utc_offset_hours
        self.clock = clock or _utc_now

    def prepare(self, candidates, ctx):
        try:
            return self._prepared(candidates, ctx)
        except Exception as error:  # noqa: BLE001 - this stage never fails a recall
            ctx.fault("date-range-failed", "stage=date_range where=prepare error=%s" % type(error).__name__)
            return candidates

    def _today(self, ctx):
        given = (getattr(ctx, "context", None) or {}).get("today")
        if isinstance(given, str) and valid_event_date(given):
            return datetime.date.fromisoformat(given)
        now = self.clock()
        if now.tzinfo is not None:
            now = now.astimezone(datetime.timezone.utc)
        return (now + datetime.timedelta(hours=self.utc_offset_hours or 0)).date()

    def _prepared(self, candidates, ctx):
        found = dates.find_range(ctx.query, self._today(ctx))
        if found is None or (found.future and not self.future):
            return candidates
        ctx.note("date-range")
        first, last = found.start.isoformat(), found.end.isoformat()
        ranked = sorted(candidates, key=lambda c: -c.score)  # the order the recall delivers in (a stable sort)
        inside: list[Candidate] = []
        outside: list[Candidate] = []
        for c in ranked:
            day = memory_day(c.date, c.fields)
            (inside if day is not None and first <= day <= last else outside).append(c)
        # Nothing is changed until everything is worked out: a failure leaves the candidates as they were.
        if self.mode == "only":
            member = {id(c) for c in inside}
            inside = [c for c in candidates if id(c) in member]  # the others are dropped, the order stays
            outside, scores = [], {id(c): c.score for c in inside}
        else:  # the ones of the range take the highest scores, each group keeps its own order
            scores = {id(c): score for c, score in zip(inside + outside, [c.score for c in ranked])}
        high = min((scores[id(c)] for c in inside), default=1.0)
        low = max((scores[id(c)] for c in outside), default=0.0)
        room = min(self.add, ctx.limit - len(inside))
        over = self.add_for == "any" or found.end < self._today(ctx)
        wanted = over and room > 0 and (self.add_when == "always" or not inside)
        added = self._listed(candidates, first, last, room, ctx) if wanted else []
        listed = []
        for place, (source, store, hit) in enumerate(added, 1):
            score = min(1.0, max(0.0, high - (high - low) * place / (len(added) + 1)))
            meta = dict(hit.meta)
            meta["by_date"] = True
            listed.append(Candidate(score=score, source=source, store=store, ref=hit.ref, text=hit.text,
                                    date=hit.date, meta=meta, fields=dict(hit.fields)))
        for c in inside + outside:  # a score that changes keeps the one it came with, as newer_first does
            if scores[id(c)] != c.score:
                c.meta.setdefault("similarity", c.score)
                c.score = scores[id(c)]
        return inside + listed + outside

    def _listed(self, candidates, first, last, room, ctx):
        """[(source, store, hit)]: the newest `room` memories of first..last that the stores of the request list and
        that are not candidates already (a tie: the order of the stores, then the store's own order)."""
        taken = {(c.source, c.ref) for c in candidates}
        ask = min(MAX_DATE_LISTING, room + len(candidates))  # enough that the candidates cannot crowd the others out
        # All the listings together wait at most this long, and never more than half of what is left: a store that
        # hangs must not take the time the stages after this one (and the answer already found) need.
        until = ctx.clock() + min(DATE_RANGE_WAIT, max(ctx.time_left(), 0.0) / 2)
        found = []  # (day, source, store, hit), in the order of the stores and then of each store's listing
        for source, store in getattr(ctx, "stores", {}).items():
            if _time_gone(ctx, until):
                break
            if not callable(getattr(store, "dated", None)):
                continue
            ok, result = ctx.run(
                lambda ctl, s=store: s.dated(first, last, ask, max(until - ctx.clock(), MIN_LOOKUP), ctl),
                store=store, until=until)
            hits = _hits(result) if ok else None
            if hits is None:
                reason = type(result).__name__ if isinstance(result, BaseException) else (
                    "bad-result" if ok else "no-result")
                ctx.fault("date-range-failed", "stage=date_range where=dated error=%s" % reason)
                continue
            for hit in hits:
                day = memory_day(hit.date, hit.fields)
                if day is None or not first <= day <= last or (source, hit.ref) in taken:
                    continue  # a store that lists what it should not, or the same memory twice, is not believed
                taken.add((source, hit.ref))
                found.append((day, source, store, hit))
        found.sort(key=lambda item: item[0], reverse=True)  # stable: a tie keeps the order found
        return [(source, store, hit) for _, source, store, hit in found[:room]]


MOOD_WAIT = 1.0  # seconds all the listings of one request may take together at most
MOOD_ADD = 2
MOOD_WHEN_FULL = ("replace", "skip")
MOOD_PICKS = ("newest", "similar")
MOOD_MAX_NEAR = 2000  # the longest query passed to a store as `near` (backends.base.MAX_NEAR)


@register("recall_stage", "mood")
class Mood(RecallStage):
    """Add the memories written for the owner's mood, whatever the message shares with them.

    "when the owner is worn out, do not ask about work, let them lie down for half an hour" is worth recalling when the
    owner is worn out, also when the message only says what happened ("three nights without real sleep and the forms
    are still not checked") and shares no word with it: similarity search never offers it. A memory can carry the
    record field `mood` (one of model.MOODS, at most one), and a recall can say the owner's mood right now in its
    context: `context["mood"]`. The gateway does not guess the mood: the caller says it, and the six moods are fixed.

    A request whose context has no `mood`, or one that is not a string in model.MOODS, is left exactly as it was: the
    same list, no note, no store call. A gateway that does not name this stage answers byte for byte as before (it is
    not a default stage). Otherwise it notes "mood" once for the access log (never the mood itself), asks the stores
    of the request (`ctx.stores`) that have the capability `by_mood` (docs/backends.md) for the newest memories of
    that mood, and adds at most `add` of them: newest day first (`model.memory_day`), a tie in the order of the
    stores and then the store's own order. A hit whose field `mood` is not the asked one is not believed. An added
    candidate has meta["by_mood"] = True and the source and store it came from. It acts also when there is no
    candidate at all: a request that names a mood can get an answer where the gateway would have stayed quiet. That
    is the point of the stage.

    `pick = "newest"` (the default) is what is described above: no store is ever called with `near`.
    `pick = "similar"`: when the owner has many memories for one mood, the newest two say nothing about which of them
    fits the message, so a store that can order the memories of a mood by how close they are to a text (its
    `mood_near` is True, docs/backends.md) is asked for the closest ones: `by_mood(mood, ask, timeout, ctl,
    near=ctx.query)`. A query that is not a string, is blank or is longer than 2000 characters is not passed (the
    store is asked as with "newest"), and a store without `mood_near` is asked as it is today. The memories found are
    ordered: first those that came with a similarity (the hits of a `near` call; their score), highest score first;
    then the others, newest day first; a tie in the order of the stores and then the store's own order. Everything else
    stays: what counts as "in the answer", the staying and moving rules, `add`, `when_full`, the spread scores (an
    added candidate gets the spread score, never the similarity), the notes, the faults (a `near` call that fails is
    the same fault "mood-failed" and the store is skipped) and the time budget.

    The limit keeps meaning "at most this many memories". The candidates are ranked by score (the order the recall
    delivers in); the first `limit` of them are the answer as it stands.
    `when_full = "skip"`: only as many are added as the limit leaves after the candidates (`limit - candidates`,
    never below 0), the newest memories of the mood that are not candidates.
    `when_full = "replace"` (the default): the last `add` places inside the limit are for the mood. A candidate of
    the mood that stands in those places already stays (it counts as one of the `add`, and is not marked: the search
    found it); the places left go to the newest memories of the mood that are not in the answer. Such a memory may
    be a candidate the search ranked behind the limit: it is moved up (the same object, marked), not listed twice.
    A candidate of the mood in front of those places is left alone and does not count. With nothing to add or move,
    the list comes back as it was given. Otherwise the candidates that are not of those `k` keep their order, the
    first `limit - k` of them stay in front, the `k` come next and the rest stay behind.
    Scores are spread the way `date_range` spreads the ones it lists: the score of each of the `k` lies evenly
    between the lowest score of the candidates in front (1.0 when there is none) and the highest score of those
    behind (0.0 when there is none), so the recall's own sort puts them there and no score leaves 0..1. No other
    candidate has its score changed.

    The listings of one request together wait at most 1 second and at most half of the time left, through ctx.run
    like the lookups of `linked`. A store that fails, runs out of time or answers with something that is not a list of
    hits is one fault "mood-failed" for the access log (names and exception types only: never the mood, a text or an
    id) and is skipped; a store without `by_mood` is left alone, without a word. The stage never fails a recall: an
    exception inside it is a fault and the candidates come back as they were given.

    Put it after `min_score` and `relative_score`, and after `date_range` when that is configured (misplaced()
    reports the opposite order: it acts after the score lines, and `date_range` would push what it added out of the
    limit), and before `superseded`, `record_audience`, `fill_text`, `redact`, `dedupe` and `budget`, so that what it
    adds is checked against the audience, read, redacted and counted like any other candidate.

    Options: add (0 to 4, default 2; 0 adds nothing: with a mood named the note is still written), when_full
    ("replace" or "skip"; default "replace"), pick ("newest" or "similar"; default "newest").
    """

    after = ("min_score", "relative_score", "date_range")

    def __init__(self, add=MOOD_ADD, when_full="replace", pick="newest"):
        if not _whole(add, 0, 4):
            raise ConfigError("mood: add must be a whole number from 0 to 4")
        if not isinstance(when_full, str) or when_full not in MOOD_WHEN_FULL:
            raise ConfigError("mood: when_full must be one of %s" % ", ".join(MOOD_WHEN_FULL))
        if not isinstance(pick, str) or pick not in MOOD_PICKS:
            raise ConfigError("mood: pick must be one of %s" % ", ".join(MOOD_PICKS))
        self.add = add
        self.when_full = when_full
        self.pick = pick

    def prepare(self, candidates, ctx):
        try:
            return self._prepared(candidates, ctx)
        except Exception as error:  # noqa: BLE001 - this stage never fails a recall
            ctx.fault("mood-failed", "stage=mood where=prepare error=%s" % type(error).__name__)
            return candidates

    def _prepared(self, candidates, ctx):
        context = getattr(ctx, "context", None)
        mood = context.get("mood") if isinstance(context, dict) else None
        if not valid_mood(mood):
            return candidates
        ctx.note("mood")
        limit = max(0, ctx.limit)
        # the order the recall delivers in: best score first, a tie keeps the list order (a stable sort)
        ranked = sorted(candidates, key=lambda c: -c.score)
        answer = ranked[:limit]  # what would be delivered as things stand
        if self.when_full == "skip":
            places = min(self.add, limit - len(answer))
            staying = []
        else:
            places = min(self.add, limit)
            staying = [c for c in answer[limit - places:] if c.fields.get("mood") == mood]
        room = places - len(staying)
        found = self._listed(answer, mood, room, ctx) if room > 0 else []
        if not found:
            return candidates
        # Nothing is changed until everything is worked out: a failure leaves the candidates as they were.
        waiting: dict = {}  # a candidate behind the limit: moved when the stores list it, not added again
        for c in ranked[limit:]:
            waiting.setdefault((c.source, c.ref), c)
        moved = [waiting.get((source, hit.ref)) for source, _, hit in found]
        ours = {id(c) for c in staying} | {id(c) for c in moved if c is not None}
        rest = [c for c in ranked if id(c) not in ours]
        count = len(staying) + len(found)
        front, behind = rest[:max(0, limit - count)], rest[max(0, limit - count):]
        high = min((c.score for c in front), default=1.0)
        low = max((c.score for c in behind), default=0.0)
        scores = [min(1.0, max(0.0, high - (high - low) * place / (count + 1))) for place in range(1, count + 1)]
        added = []
        for (source, store, hit), old, score in zip(found, moved, scores[len(staying):]):
            if old is None:
                meta = dict(hit.meta)
                meta["by_mood"] = True
                added.append(Candidate(score=score, source=source, store=store, ref=hit.ref, text=hit.text,
                                       date=hit.date, meta=meta, fields=dict(hit.fields)))
            else:
                added.append(old)
        for c, score in zip(staying, scores):
            c.score = score
        for old, score in zip(moved, scores[len(staying):]):
            if old is not None:
                old.score = score
                old.meta["by_mood"] = True
        return front + staying + added + behind

    def _listed(self, answer, mood, room, ctx):
        """[(source, store, hit)]: `room` memories of `mood` that the stores of the request list and that are not in
        `answer`, the candidates that would be delivered. Pick "newest": the newest day first. Pick "similar": the
        ones that came with a similarity first, the most similar first, then the others newest first. (A tie: the
        order of the stores, then the store's own order.)"""
        taken = {(c.source, c.ref) for c in answer}
        ask = min(MAX_DATE_LISTING, room + len(answer))  # enough that the answer cannot crowd the others out
        query = getattr(ctx, "query", None) if self.pick == "similar" else None
        near = query if isinstance(query, str) and query.strip() and len(query) <= MOOD_MAX_NEAR else None
        # All the listings together wait at most this long, and never more than half of what is left: a store that
        # hangs must not take the time the stages after this one (and the answer already found) need.
        until = ctx.clock() + min(MOOD_WAIT, max(ctx.time_left(), 0.0) / 2)
        found = []  # (day, similarity or None, source, store, hit), in the order of the stores and of their listings
        for source, store in (getattr(ctx, "stores", None) or {}).items():
            if _time_gone(ctx, until):
                break
            if not callable(getattr(store, "by_mood", None)):
                continue
            like = {"near": near} if near is not None and getattr(store, "mood_near", False) is True else {}
            ok, result = ctx.run(
                lambda ctl, s=store, like=like: s.by_mood(mood, ask, max(until - ctx.clock(), MIN_LOOKUP), ctl, **like),
                store=store, until=until)
            hits = _hits(result) if ok else None
            if hits is None:
                reason = type(result).__name__ if isinstance(result, BaseException) else (
                    "bad-result" if ok else "no-result")
                ctx.fault("mood-failed", "stage=mood where=by_mood error=%s" % reason)
                continue
            for hit in hits:
                if hit.fields.get("mood") != mood or (source, hit.ref) in taken:
                    continue  # a store that lists what it should not, or the same memory twice, is not believed
                taken.add((source, hit.ref))
                found.append((memory_day(hit.date, hit.fields) or "", hit.score if like else None,
                              source, store, hit))
        # Those that came with a similarity first, the most similar first (the sorts are stable: a tie keeps the order
        # found); then the others, newest day first (no day sorts last).
        similar = sorted((item for item in found if item[1] is not None), key=lambda item: -(item[1] or 0.0))
        others = sorted((item for item in found if item[1] is None), key=lambda item: item[0], reverse=True)
        return [(source, store, hit) for _, _, source, store, hit in (similar + others)[:room]]


SUPERSEDED_MODES = ("after", "drop")
SUPERSEDED_WAIT = 1.0  # seconds all the lookups of one request may take together at most
SUPERSEDED_STEPS = 4   # replacements followed one after the other (a replacement that is itself replaced)


def _mark_of(fields):
    """The ref a memory's `superseded_by` field holds, or None when it holds none (absent, empty or not a string)."""
    value = fields.get(MARK_FIELD) if isinstance(fields, dict) else None
    return value if isinstance(value, str) and value else None


def shown_to(store, fields, audience):
    """True when a memory of `store` with these `fields` may be shown at audience `audience`: the rule of the
    `record_audience` stage. A store that does not check audiences (`checks_audience` is not True) keeps everything
    here, because the store-level rule is the only one there."""
    if getattr(store, "checks_audience", False) is not True:
        return True
    return record_visible(fields if isinstance(fields, dict) else {}, audience)


@register("recall_stage", "superseded")
class Superseded(RecallStage):
    """Put a memory that a newer one replaced behind the newer one, or leave it out.

    A memory can carry the mark `superseded_by` (the ref of the memory that replaced it, set when the newer fact was
    stored with `replaces` or by the owner, see docs/api.md). A candidate is marked when that field holds a ref AND
    the memory the ref names still exists in the same store and is visible to this lookup (the audience rule of
    `record_audience`). The newer memory is read with the store's `record(ref)` through ctx.run, like `linked` and
    `fill_text` read; all the replacements a store has to look up for one request are read in one call. A mark whose
    replacement is gone (forgotten, deleted), hidden from this client, or cannot be read (a failure, a timeout, a
    store that has no `record`) does not count: the memory is an ordinary candidate again, so forgetting the newer
    memory brings the older one back by itself. The lookups together wait at most 1 second and at most half of the
    time left; a store that fails or runs out of time is one fault "superseded-failed" for the access log (names and
    exception types only, never a text, a ref or a query). The stage never fails a recall.

    With no marked candidate the list that was given comes back as it is: the same object, no note, no store call.
    Otherwise it notes "superseded" once.

    `mode = "after"` (the default) hides nothing. For a marked memory O and its replacement N: when N is a candidate
    both take the higher of their two scores, else N is added as a candidate with O's score (its text, date and
    fields as read; the source and store of O; meta["replaces"] = True); N stands directly before O in the list, and
    the recall's sort is stable, so equal scores keep that order. A replacement that is itself replaced (and its
    own replacement can be read) is followed up to 4 steps, newest first, all of them sharing the highest score.
    Why nothing is hidden: a memory often holds two facts of which only one changed. `admit` keeps everything
    `prepare` saw and drops a marked memory that a LATER stage added (`linked`, `date_range`, `mood`); it asks the store
    (once per replacement, cached) only for such a memory.
    `mode = "drop"`: `prepare` removes the marked memories and adds nothing; `admit` drops a marked one a later
    stage added. The score lines stand before this stage, so in this mode they have already been measured with the
    marked memories in the list: that is the cost of the position.

    Put it after `linked` (and after `date_range` and `mood` when those are configured; misplaced() reports the
    opposite order)
    and before `record_audience`: a marked memory that one of them brings back is then paired too. The
    replacement that is not a candidate is still added with the older one's score; it then passes `record_audience`
    and everything after it, but not the score lines (like what `linked` adds). `admit` still drops a marked memory
    that a stage AFTER this one added. Options: mode.
    """

    cheap = True
    after = ("linked", "date_range", "mood")

    def __init__(self, mode="after"):
        if not isinstance(mode, str) or mode not in SUPERSEDED_MODES:
            raise ConfigError("superseded: mode must be one of %s" % ", ".join(SUPERSEDED_MODES))
        self.mode = mode

    def prepare(self, candidates, ctx):
        if not any(_mark_of(c.fields) is not None for c in candidates):
            return candidates
        try:
            return self._prepared(candidates, ctx)
        except Exception as error:  # noqa: BLE001 - this stage never fails a recall
            self._state(ctx)["failed"] = True  # whatever it did not finish, admit() leaves alone
            ctx.fault("superseded-failed", "stage=superseded where=prepare error=%s" % type(error).__name__)
            return candidates

    def admit(self, candidate, ctx):
        try:
            state = self._state(ctx)
            if state["failed"] or _mark_of(candidate.fields) is None:
                return KEEP
            if self.mode == "after" and (candidate.source, candidate.ref) in state["seen"]:
                return KEEP
            if not self._counts(candidate, ctx):
                return KEEP
            ctx.note("superseded")
            return DROP
        except Exception as error:  # noqa: BLE001 - this stage never fails a recall: a memory it cannot judge stays
            ctx.fault("superseded-failed", "stage=superseded where=admit error=%s" % type(error).__name__)
            return KEEP

    # ------------------------------------------------------------ looking the replacements up

    def _state(self, ctx):
        return ctx.state.setdefault(self, {"seen": set(), "known": {}, "failed": False})

    @staticmethod
    def _until(ctx):
        return ctx.clock() + min(SUPERSEDED_WAIT, max(ctx.time_left(), 0.0) / 2)

    def _read(self, store, refs, ctx, until):
        """{ref: record} of the memories among `refs` that `store` holds, that its record() gave as a usable record
        and that the request may see; None when the store could not be asked (a failure or a timeout, noted as a
        fault). A store that has no record() is {} without a word; a ref the store does not hold is simply absent."""
        record = getattr(store, "record", None)
        if not callable(record):
            return {}

        def read_all(ctl):
            out = {}
            for ref in refs:
                if getattr(ctl, "cancelled", False):
                    break
                try:
                    out[ref] = record(ref)
                except KeyError:
                    continue
            return out

        ok, result = ctx.run(read_all, store=store, until=until)
        if not ok or not isinstance(result, dict):
            ctx.fault("superseded-failed", "stage=superseded where=record error=%s" % (
                type(result).__name__ if isinstance(result, BaseException) else ("bad-result" if ok else "no-result")))
            return None
        audience = getattr(ctx, "audience", "owner")
        found = {}
        for ref, row in result.items():
            if not isinstance(row, dict) or not isinstance(row.get("text"), str):
                continue
            fields = row.get("fields")
            fields = fields if isinstance(fields, dict) else {}
            if shown_to(store, fields, audience):
                found[ref] = {"text": row["text"], "date": row["date"] if isinstance(row.get("date"), str) else None,
                              "fields": dict(fields)}
        return found

    def _counts(self, candidate, ctx):
        """True when the mark of `candidate` counts: its replacement exists in the candidate's store and is visible.
        Asks the store only for a replacement that no earlier lookup of this request settled."""
        ref = _mark_of(candidate.fields)
        if ref is None or ref == candidate.ref:
            return False
        state = self._state(ctx)
        key = (id(candidate.store), ref)
        if key not in state["known"]:
            found = self._read(candidate.store, [ref], ctx, self._until(ctx))
            if found is None:
                return False  # not asked: nothing is remembered, nothing is believed
            state["known"][key] = ref in found
        return state["known"][key]

    def _resolve(self, marked, ctx):
        """{(id of store, ref): record} of the replacements of `marked` that exist and are visible, and the ones those
        have in turn (up to SUPERSEDED_STEPS steps in all). Records every ref asked about in the request's state."""
        known = self._state(ctx)["known"]
        stores = {id(c.store): c.store for c in marked}
        want: dict[int, list[str]] = {}
        for c in marked:
            ref = _mark_of(c.fields)
            if ref is not None and ref != c.ref:
                want.setdefault(id(c.store), []).append(ref)
        resolved: dict[Any, dict] = {}
        until = self._until(ctx)
        asked: set[tuple[int, str]] = set()
        for _ in range(SUPERSEDED_STEPS):
            following: dict[int, list[str]] = {}
            for sid, refs in want.items():
                refs = [r for r in dict.fromkeys(refs) if (sid, r) not in asked]
                if not refs or _time_gone(ctx, until):
                    continue
                asked.update((sid, r) for r in refs)
                found = self._read(stores[sid], refs, ctx, until)
                if found is None:
                    continue
                for ref in refs:
                    known[(sid, ref)] = ref in found
                for ref, row in found.items():
                    resolved[(sid, ref)] = row
                    onward = _mark_of(row["fields"])
                    if onward is not None:
                        following.setdefault(sid, []).append(onward)
            want = following
            if not want:
                break
        return resolved

    @staticmethod
    def _chain(candidate, resolved):
        """The refs that replace `candidate`, nearest first: its own mark, that memory's mark, and so on while each
        can be read (at most SUPERSEDED_STEPS; a ref met twice ends the chain)."""
        sid, seen, chain = id(candidate.store), {candidate.ref}, []
        fields = candidate.fields
        for _ in range(SUPERSEDED_STEPS):
            ref = _mark_of(fields)
            if ref is None or ref in seen or (sid, ref) not in resolved:
                break
            chain.append(ref)
            seen.add(ref)
            fields = resolved[(sid, ref)]["fields"]
        return chain

    # ------------------------------------------------------------ the two modes

    def _prepared(self, candidates, ctx):
        marked = [c for c in candidates if _mark_of(c.fields) is not None]
        resolved = self._resolve(marked, ctx)
        chains = {id(c): self._chain(c, resolved) for c in marked}
        hit = [c for c in marked if chains[id(c)]]
        state = self._state(ctx)
        if not hit:
            state["seen"] = {(c.source, c.ref) for c in candidates}
            return candidates
        ctx.note("superseded")
        if self.mode == "drop":
            dropped = {id(c) for c in hit}
            out = [c for c in candidates if id(c) not in dropped]
        else:
            out = self._reordered(candidates, hit, chains, resolved)
        state["seen"] = {(c.source, c.ref) for c in out}
        return out

    @staticmethod
    def _raise_to(candidate, score):
        if score != candidate.score:
            candidate.meta.setdefault("similarity", candidate.score)  # the score it came with, as newer_first does
            candidate.score = score

    def _reordered(self, candidates, hit, chains, resolved):
        """`candidates` with each replacement standing directly before the memory it replaces; the replacements that
        were not candidates are added. Nothing is changed in place until everything is worked out except the scores,
        which only rise."""
        by_key = {(id(c.store), c.ref): c for c in candidates}
        newer: dict[int, Candidate] = {}  # id of a candidate -> the candidate that directly replaces it
        pairs = []
        for old in hit:
            previous = old
            for ref in chains[id(old)]:
                key = (id(old.store), ref)
                member = by_key.get(key)
                if member is None:
                    row = resolved[key]
                    member = by_key[key] = Candidate(score=old.score, source=old.source, store=old.store, ref=ref,
                                                     text=row["text"], date=row["date"], meta={"replaces": True},
                                                     fields=dict(row["fields"]))
                newer.setdefault(id(previous), member)
                pairs.append((previous, member))
                previous = member
        changed = True
        while changed:  # both of a pair take the higher of their two scores; a chain ends up sharing its highest
            changed = False
            for older, newest in pairs:
                top = max(older.score, newest.score)
                if older.score != top or newest.score != top:
                    self._raise_to(older, top)
                    self._raise_to(newest, top)
                    changed = True
        pulled = {id(member) for member in newer.values()}
        out: list[Candidate] = []
        emitted: set[int] = set()

        def emit(c):
            if id(c) in emitted:
                return
            emitted.add(id(c))
            if id(c) in newer:
                emit(newer[id(c)])  # the newer one first, and its own newer one before it
            out.append(c)

        for c in candidates:
            if id(c) not in pulled:
                emit(c)
        for c in candidates:  # a ring of marks pulls every member: none is lost
            emit(c)
        return out


def record_visible(fields, asked="owner"):
    """True when a memory with these `fields` may be shown at audience `asked`: its own audience is at least
    as wide. A missing or unknown level of the memory counts as "owner", an unknown `asked` as "owner". The one
    comparison of the `record_audience` stage and of everything else that checks a record's audience."""
    level = fields.get("audience") if isinstance(fields, dict) else None
    if level not in AUDIENCES:
        level = "owner"
    if asked not in AUDIENCES:
        asked = "owner"
    return AUDIENCES.index(level) >= AUDIENCES.index(asked)


@register("recall_stage", "record_audience")
class RecordAudience(RecallStage):
    """Leave out a memory whose own audience is narrower than the client's: the second check, beside the
    store-level rule of the configuration (a client reads only stores at least as wide as its audience).

    A memory is stamped with an audience when it is written (and every older one when its store is first
    stamped, see the backends' `stamp_audience`). A record that has none, or one this code does not know,
    counts as "owner": it is shown to an owner-level client only. It catches what the store-level rule
    cannot: a copied store file configured under a wider name, two names for one file, a record that
    arrived without a stamp. A store that does not check audiences (`checks_audience` is not True: it keeps
    no record fields, it is read-only and was never stamped, a third-party backend) keeps everything here:
    the store-level rule is the only one there. An owner-level client is never affected. It works in
    admit(), so memories the `linked` stage added are checked too. No options.
    """

    cheap = True
    enforces = ("record_audience",)

    def admit(self, candidate, ctx):
        return KEEP if shown_to(candidate.store, candidate.fields, getattr(ctx, "audience", "owner")) else DROP


def misplaced(stages):
    """Names of the stages in `stages` that stand before a stage they must come after. Works on
    stage objects (the order of a built gateway); newer_first, linked, date_range, mood and superseded declare such a
    rule, in `after` (a name in it that is not in the list counts for nothing)."""
    problems = []
    for index, stage in enumerate(stages):
        rule = getattr(stage, "after", None)
        if not isinstance(rule, tuple):
            continue
        later = {getattr(s, "name", None) for s in stages[index + 1:]}
        if any(name in later for name in rule):
            problems.append(getattr(stage, "name", None) or type(stage).__name__)
    return problems


# redact comes before dedupe and budget: they then look at the text that is really returned.
# relative_score comes right after min_score (the best candidate is then one that passed the threshold);
# a stage that changes scores (source_weight, freshness) goes between the two.
# newer_first only reorders the candidates that passed both thresholds, so it comes after them; it does
# nothing for memories without dates.
# linked acts after the lines (it never changes whether the gateway stays quiet) and before fill_text, so what it
# appends is read, redacted and counted like any other candidate; it does nothing for stores without `neighbours`.
# date_range is not a default (a gateway that does not name it answers as before). When it is added it comes after
# min_score and relative_score (it acts after the score lines, misplaced() reports the opposite order) and before
# record_audience, fill_text, redact, dedupe and budget, so what it adds is checked, read, redacted and counted like
# any other candidate. It does nothing for a query without a date phrase and for stores without `dated`.
# mood is not a default either (a gateway that does not name it answers as before). It comes after min_score and
# relative_score, and after date_range when both are configured (misplaced() reports the opposite order: date_range
# would push a mood memory out of the limit), and before superseded, record_audience,
# fill_text, redact, dedupe and budget, so what it adds is checked, read, redacted and counted like any other
# candidate. It does nothing for a request whose context names no mood and for stores without `by_mood`.
# (drop_marker is not a default: add it after fill_text when something writes such markers.)
# superseded stands right after linked (and after date_range and mood when those are configured; misplaced() reports
# the opposite order): a memory that a newer one replaced is put behind the newer one, also when linked, date_range
# or mood brought it back. The newer one is added with the older one's score when it is not a candidate; it passes
# record_audience and everything after it, not the score lines (like what linked adds). With no marked candidate it
# returns the list it was given and does nothing else. In mode "drop" the score lines have already been measured
# with the marked memories in the list.
# record_audience stands right after superseded, so what linked, date_range, mood and superseded add is checked too, and
# before fill_text, so a memory that is not shown is never read.
DEFAULT_STAGES = ("min_score", "relative_score", "newer_first", "linked", "superseded", "record_audience",
                  "fill_text", "drop_oversize", "redact", "dedupe", "budget")
