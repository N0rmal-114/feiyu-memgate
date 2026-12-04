"""The built-in recall stages. Each one is small on purpose: take the ones you want,
order them in the configuration, and write your own next to them (docs/pieces.md).

Standard library only.
"""
import datetime
import math
import sys
from typing import Any

from ..errors import ConfigError
from ..model import AUDIENCES, Candidate, memory_day, valid_event_date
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
            if ctx.clock() >= until:
                break
            if not callable(getattr(parent.store, "neighbours", None)):
                continue
            store = parent.store
            ok, result = ctx.run(
                lambda ctl, s=store, p=parent: s.neighbours(p.ref, ask, max(until - ctx.clock(), 0.05), ctl),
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
DATE_RANGE_WHEN = ("none", "always", "bare")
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
      only when no candidate of the range is left at this point, "always", or "bare" only when the sentence without
      its date phrase has fewer than `bare_chars` meaningful characters (as `tidy.normalize` counts them).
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

    Options: mode ("prefer" or "only"; default "prefer"), add (0 to 8, default 4), add_when ("none", "always" or
    "bare"; default "none"), bare_chars (1 to 50, default 6), future (default true; false makes a phrase about the
    future count as no phrase), utc_offset_hours (default None), clock (default the UTC clock).
    """

    after = ("min_score", "relative_score")

    def __init__(self, mode="prefer", add=4, add_when="none", bare_chars=6, future=True, utc_offset_hours=None,
                 clock=None):
        if mode not in DATE_RANGE_MODES:
            raise ConfigError("date_range: mode must be one of %s" % ", ".join(DATE_RANGE_MODES))
        if not _whole(add, 0, 8):
            raise ConfigError("date_range: add must be a whole number from 0 to 8")
        if add_when not in DATE_RANGE_WHEN:
            raise ConfigError("date_range: add_when must be one of %s" % ", ".join(DATE_RANGE_WHEN))
        if not _whole(bare_chars, 1, 50):
            raise ConfigError("date_range: bare_chars must be a whole number from 1 to 50")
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
        self.bare_chars = bare_chars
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

    def _bare(self, query, span):
        """True when the query without its date phrase has fewer than `bare_chars` meaningful characters."""
        return len(tidy.normalize(query[:span[0]] + query[span[1]:])) < self.bare_chars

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
        wanted = room > 0 and (self.add_when == "always" or (self.add_when == "none" and not inside)
                               or (self.add_when == "bare" and self._bare(ctx.query, found.span)))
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
            if ctx.clock() >= until:
                break
            if not callable(getattr(store, "dated", None)):
                continue
            ok, result = ctx.run(
                lambda ctl, s=store: s.dated(first, last, ask, max(until - ctx.clock(), 0.05), ctl),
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
        if getattr(candidate.store, "checks_audience", False) is not True:
            return KEEP
        fields = candidate.fields if isinstance(candidate.fields, dict) else {}
        return KEEP if record_visible(fields, getattr(ctx, "audience", "owner")) else DROP


def misplaced(stages):
    """Names of the stages in `stages` that stand before a stage they must come after. Works on
    stage objects (the order of a built gateway); newer_first and linked declare such a rule, in `after`."""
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
# (drop_marker is not a default: add it after fill_text when something writes such markers.)
# record_audience stands right after linked, so what linked adds is checked too, and before fill_text, so a
# memory that is not shown is never read.
DEFAULT_STAGES = ("min_score", "relative_score", "newer_first", "linked", "record_audience", "fill_text",
                  "drop_oversize", "redact", "dedupe", "budget")
