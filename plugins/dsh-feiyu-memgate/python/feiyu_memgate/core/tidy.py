"""Text helpers: normalising, near-duplicate detection for recall results, and the terms (with their IDF
weights) the keyword backends index and score on.

The terms come in three schemes (see `terms`): 1 and 2 are the character cuts of the older stores (every pair of
adjacent characters, scheme 2 also every single Han ideograph); 3 is the current one: whole words for text made
of Latin letters, digits and other alphabets, and the character cut of scheme 2 for Chinese, Japanese and Korean.

Standard library only.
"""
import math
import re
import unicodedata


class _Dropper(dict):
    """str.translate table: characters of category P, Z or S and whitespace are deleted (or, with `blank`,
    replaced by a space), the rest kept. Each character is decided once and remembered, so normalising is a
    C-speed pass over the text."""

    def __init__(self, blank=None):
        super().__init__()
        self._blank = blank

    def __missing__(self, codepoint):
        char = chr(codepoint)
        drop = unicodedata.category(char)[0] in "PZS" or char.isspace()
        self[codepoint] = self._blank if drop else codepoint
        return self[codepoint]


_DROP = _Dropper()
_BLANK = _Dropper(blank=" ")  # the same decision, but the dropped character stays visible as a word boundary


def normalize(text):
    """NFKC, drop whitespace, punctuation and symbols (categories P, Z, S), lowercase."""
    return unicodedata.normalize("NFKC", text).translate(_DROP).lower()


def bigrams(text):
    return {text[i:i + 2] for i in range(len(text) - 1)}


def bigram_overlap(a, b):
    """The character-pair overlap of two texts, 0..1: the Jaccard measure of their bigrams after `normalize`, as
    `dedupe` measures it (but without its "one contains the other" rule). A text of fewer than two characters has no
    pairs: the overlap is then 1.0 when the two normalised texts are equal and 0.0 when they are not."""
    a, b = normalize(a), normalize(b)
    if len(a) < 2 or len(b) < 2:
        return 1.0 if a == b else 0.0
    ga, gb = bigrams(a), bigrams(b)
    return len(ga & gb) / len(ga | gb)


def near_duplicate(a, b, overlap=0.8):
    """True when one text contains the other, or their character bigrams overlap enough."""
    a, b = normalize(a), normalize(b)
    if len(a) < 2 or len(b) < 2:
        return a == b
    if a in b or b in a:
        return True
    ga, gb = bigrams(a), bigrams(b)
    return len(ga & gb) / len(ga | gb) >= overlap


def is_han(char):
    """True for a CJK ideograph (a "content character": one such character already carries meaning,
    so a lone one is worth indexing; a lone Latin letter or digit is not)."""
    code = ord(char)
    return 0x4E00 <= code <= 0x9FFF or 0x3400 <= code <= 0x4DBF  # unified ideographs and extension A


def index_grams(text, unigrams=True):
    """The grams of the older keyword stores (schemes 2 and 1), from an already normalised text: every
    character bigram, plus (when `unigrams`) every single Han ideograph. The unigrams let a paraphrase
    that shares one meaningful character with a memory, but no whole pair, still count for something.
    The stores now cut with `terms`; this cut remains for the stores written before and for the dedupe."""
    grams = {text[i:i + 2] for i in range(len(text) - 1)}
    if unigrams:
        grams.update(c for c in text if is_han(c))
    return grams


# Characters that are cut as CJK text (a character pair is the unit): Han ideographs (as is_han), Hiragana and
# Katakana, Hangul (jamo, compatibility jamo, syllables). Everything else the normalisation keeps is a word
# character. The dropped characters (see _Dropper) take no side: between two CJK characters they do not break
# the run, between word characters they end the word.
_CJK_CLASS = ("ᄀ-ᇿ぀-ヿ㄰-㆏ㇰ-ㇿ㐀-䶿一-鿿"
              "ꥠ-꥿가-퟿")
_RUNS = re.compile("([%s](?: *[%s])*)|([^ %s]+)" % (_CJK_CLASS, _CJK_CLASS, _CJK_CLASS))
_CJK_FIRST = re.compile("[%s]" % _CJK_CLASS)
SCHEMES = (1, 2, 3)
CURRENT_SCHEME = 3
WORD_PAIRS_MAX = 8  # a word counts as at most this many pairs (a guard against a very long token, not a tuned value)


def term_factor(term):
    """How many times a term of scheme 3 counts in a score: a CJK gram once; a whole word as many times as it
    has pairs of adjacent characters, at least once and at most WORD_PAIRS_MAX times.

    Why: the letter-pair cut of the older schemes gave a word of n letters n - 1 terms, a CJK word of two
    characters gives three (its pair and both characters). A word counted once would be one term among the
    dozen of the Chinese words around it, so a name in a Chinese remark could no longer bring its memory in;
    and in English text the short words every memory holds (is, the, of) would weigh as much as the long ones
    that say what a question is about."""
    if _CJK_FIRST.match(term):
        return 1
    return max(1, min(len(term) - 1, WORD_PAIRS_MAX))


def term_set(text, scheme=CURRENT_SCHEME, unigrams=True):
    """`terms` as a set (what the backends count and look up with)."""
    if scheme == 2:
        return index_grams(normalize(text), True)
    if scheme == 1:
        return index_grams(normalize(text), False)
    if scheme != 3:
        raise ValueError("unknown index scheme %r" % (scheme,))
    found = set()
    spaced = unicodedata.normalize("NFKC", text).translate(_BLANK).lower()
    for match in _RUNS.finditer(spaced):
        cjk, word = match.groups()
        if word is not None:
            found.add(word)
            continue
        chars = cjk.replace(" ", "")
        found.update(chars[i:i + 2] for i in range(len(chars) - 1))
        if unigrams:
            found.update(c for c in chars if is_han(c))
    return found


def terms(text, scheme=CURRENT_SCHEME, unigrams=True):
    """The distinct terms the keyword backends index and score on, from RAW text, sorted (so the order is the
    same every time).

    Scheme 3 (the current one): NFKC and lower-case; a character falls into one of three classes: dropped
    (Unicode categories P, Z, S and whitespace, as `normalize` drops them), CJK (Han ideographs, Hiragana,
    Katakana, Hangul) or word character (the rest: Latin, Cyrillic, Greek, digits, combining marks ...).
    A maximal run of CJK characters, where dropped characters do not break the run, gives every pair of
    adjacent characters plus (when `unigrams`) every single Han ideograph. A maximal run of word characters is
    one term, the word itself; a dropped character or a CJK character ends a word. "green tea, 2 cups" gives
    green, tea, 2, cups; "我用Java写" gives 我用, java and the single ideographs 我, 用, 写. For a text of CJK
    and dropped characters only, this is exactly the grams of scheme 2.

    Scheme 2 is `index_grams(normalize(text), True)`, scheme 1 `index_grams(normalize(text), False)`: the
    cuts of the stores written by older versions (`unigrams` is ignored for them)."""
    return sorted(term_set(text, scheme, unigrams))


def idf_weight(df, n_docs):
    """How much a gram that is in `df` of `n_docs` memories says about relevance (always > 0).

    The BM25 inverse document frequency, ln(1 + (N - df + 0.5) / (df + 0.5)). A gram no memory
    holds yet (df 0) counts as held by one, so a typo or a new word does not dominate the query."""
    n = max(1, int(n_docs))
    df = min(max(1, int(df)), n)
    return math.log(1.0 + (n - df + 0.5) / (df + 0.5))


def gram_weights(query, df_of, n_docs, scheme=CURRENT_SCHEME, limit=None):
    """{term: weight} for the terms of the RAW query text, cut with the `scheme` of the index being
    searched (see `terms`). `df_of(term)` gives the number of memories holding it (None or 0 when none
    does). `limit` keeps only that many terms (sorted, so the choice is the same every time). The weight is
    the term's idf (`idf_weight`); in scheme 3 a whole word counts `term_factor` times."""
    cut = terms(query, scheme)
    if limit is not None:
        cut = cut[:limit]
    if scheme == 3:
        return {g: idf_weight(df_of(g) or 0, n_docs) * term_factor(g) for g in cut}
    return {g: idf_weight(df_of(g) or 0, n_docs) for g in cut}


class PreparedQuery:
    """A query normalised once: its text and character bigrams, for scoring many memories.

    Without `weights`, `score(text)` returns exactly what `bigram_similarity(query, text)` returns.

    With `weights` ({term: weight > 0}, see gram_weights) it is the IDF-weighted containment:
    the weight of the query terms the text holds divided by the weight of all query terms, 0..1.
    A text holding every term scores 1, adding a matching term never lowers a score, and a term
    that most memories hold counts for little next to one that few do. Only the terms named in
    `weights` take part (the others are ignored on both sides). The text is cut with `scheme`, the one
    the weights were made with (the scheme of the index searched)."""

    __slots__ = ("norm", "grams", "weights", "total", "scheme")

    def __init__(self, query, weights=None, scheme=CURRENT_SCHEME):
        self.norm = normalize(query)
        self.scheme = scheme
        self.grams = bigrams(self.norm) if len(self.norm) >= 2 else frozenset()
        if weights is None:
            self.weights, self.total = None, 0.0
        else:
            self.weights = {g: float(w) for g, w in weights.items() if w > 0}
            self.total = math.fsum(self.weights.values())

    def score(self, text):
        if not self.norm:
            return 0.0
        if len(self.norm) < 2 or self.weights is None:
            t = normalize(text)
            if not t:
                return 0.0
            if len(self.norm) < 2:
                return 1.0 if self.norm in t else 0.0
            return len(self.grams & bigrams(t)) / len(self.grams)
        # a text that normalises to nothing has no terms: it scores 0.0 below, with no pass of its own
        return self.held_score(term_set(text, self.scheme))

    def held_score(self, held):
        """The weighted score of a text that holds the terms in `held` (a set; terms outside the weights are
        ignored): what `score` gives for a text whose `term_set` is `held`, for a query of two characters or
        more. An index that records the terms of each memory can score with this, without cutting the text
        again."""
        if not self.weights or not self.total:
            return 0.0
        return min(1.0, math.fsum(w for g, w in self.weights.items() if g in held) / self.total)


_SENTENCE_END = "。！？!?；;"
_SOFT_CUT = ", ，、"  # a piece of an over-long unit is cut after the last of these (whitespace counts too)


def _units(text, max_chars):
    """Consecutive (start, end) units that cover `text` completely, none longer than `max_chars`.

    A unit ends after a run of sentence-ending characters (the full stop only when whitespace or the end of
    the text follows it, so "3.5 kg" stays whole) or after a line break. A longer unit is cut into pieces of at
    most `max_chars`, each cut after the last whitespace, comma or enumeration comma in the last fifth of the
    piece when there is one, else exactly at `max_chars`."""
    size = len(text)

    def ender(i):
        char = text[i]
        return char in _SENTENCE_END or (char == "." and (i + 1 == size or text[i + 1].isspace()))

    cuts = []
    start = i = 0
    while i < size:
        if ender(i):
            while i < size and ender(i):
                i += 1
            cuts.append((start, i))
            start = i
        elif text[i] in "\r\n":
            i += 2 if text[i] == "\r" and text[i + 1:i + 2] == "\n" else 1
            cuts.append((start, i))
            start = i
        else:
            i += 1
    if start < size:
        cuts.append((start, size))
    units = []
    window = max_chars - max_chars // 5  # the last fifth of a piece begins here
    for begin, end in cuts:
        while end - begin > max_chars:
            cut = begin + max_chars
            for j in range(cut - 1, begin + window - 1, -1):
                if text[j].isspace() or text[j] in _SOFT_CUT:
                    cut = j + 1
                    break
            units.append((begin, cut))
            begin = cut
        units.append((begin, end))
    return units


def excerpt_span(text, query, max_chars):
    """(start, end): the piece of `text` to deliver when the whole text is too long, `max_chars >= 1`.

    `0 <= start < end <= len(text)`, `end - start <= max_chars`, and `text[start:end]` has no whitespace at
    either end (a blank text has no piece: (0, 0)). A text of at most `max_chars` once stripped gives all of it.
    Otherwise the text is cut into units (see `_units`); the unit that holds the most query weight is the
    seed (the earliest on a tie), where a query term counts `term_factor * ln(1 + U / u)` with U the number
    of units and u the number of units holding it, so a word every unit holds says little about where to cut.
    The span then grows by neighbouring units, taking the side that adds more weight of query terms the span
    does not hold yet (a tie: the unit after, then the unit before, alternating), while the stripped span
    fits. When no unit holds a term of the query the piece is the beginning of the text. Deterministic."""
    lead = len(text) - len(text.lstrip())
    stripped = text.strip()
    if not stripped:
        return 0, 0
    if len(stripped) <= max_chars:
        return lead, lead + len(stripped)
    units = _units(text, max_chars)
    wanted = term_set(query)
    held = [wanted & term_set(text[a:b]) for a, b in units]
    count: dict[str, int] = {}
    for terms_here in held:
        for term in terms_here:
            count[term] = count.get(term, 0) + 1
    weight = {term: term_factor(term) * math.log(1.0 + len(units) / n) for term, n in count.items()}

    def worth(index, have):
        return math.fsum(weight[t] for t in sorted(held[index] - have))

    def fits(first, last):
        return len(text[units[first][0]:units[last][1]].strip()) <= max_chars

    if not count:
        first = last = 0
        while last + 1 < len(units) and fits(0, last + 1):
            last += 1
    else:
        best = max(range(len(units)), key=lambda k: (math.fsum(weight[t] for t in sorted(held[k])), -k))
        first = last = best
        have = set(held[best])
        ties = 0
        while True:
            before = first > 0 and fits(first - 1, last)
            after = last + 1 < len(units) and fits(first, last + 1)
            if not before and not after:
                break
            if before and after:
                gain_before, gain_after = worth(first - 1, have), worth(last + 1, have)
                if gain_before == gain_after:
                    take_after = ties % 2 == 0
                    ties += 1
                else:
                    take_after = gain_after > gain_before
            else:
                take_after = after
            if take_after:
                last += 1
                have |= held[last]
            else:
                first -= 1
                have |= held[first]
    piece = text[units[first][0]:units[last][1]]
    begin = units[first][0] + len(piece) - len(piece.lstrip())
    return begin, begin + len(piece.strip())


def bigram_similarity(query, text):
    """How much of the query's character bigrams the text holds, 0..1.

    A model-free relevance score that works for Chinese without word segmentation.
    A one-character query matches when the text contains it. Scoring many texts against one
    query: build a PreparedQuery once and call its score(). (The keyword backends weight the
    grams by rarity instead: see PreparedQuery's `weights`.)
    """
    return PreparedQuery(query).score(text)
