"""Check the world files of the long-memory test set (bench/long/README.md) against its construction rules.

    python -B bench/long/validate.py bench/long/dev [more folders or files ...]

Prints one line per problem (the file, then the memory or the case) and exits 1 when there is any.

A world holds 60 memories, short ones (12 to 200 characters) and long ones (500 to 3800), and 30 cases of three
types: `lexical` (the query shares a content term with the evidence), `paraphrase` (it shares none) and `quiet`
(nothing should be delivered). `content_terms` says what a content term is. The sizes live in `SIZES`, which the
constants below fill; a test may give `world_problems` a smaller dict.
"""
import datetime
import importlib.util
import json
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))


def _chat_validate():
    """bench/chat/validate.py by path, under the name the other chat scripts give it (one copy)."""
    key = "bench_chat_validate"
    if key not in sys.modules:
        path = os.path.join(_HERE, "..", "chat", "validate.py")
        spec = importlib.util.spec_from_file_location(key, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        spec.loader.exec_module(module)
    return sys.modules[key]


ALLOWED_PAIRS = _chat_validate().ALLOWED_PAIRS

LANGUAGES = ("en", "zh", "mixed")
MEMORIES = 60
SHORT = (12, 200)          # characters of a short memory
LONG_LENGTH = (500, 3800)  # characters of a long memory
LONG = (18, 22)            # how many long memories a world has
CASES = {"lexical": 10, "paraphrase": 14, "quiet": 6}
QUERY_LENGTH = (4, 200)
QUOTE_LENGTH = (8, 300)
SIZES = {
    "memories": MEMORIES, "short": SHORT, "long_len": LONG_LENGTH, "long_count": LONG,
    "big": (1500, 5),   # at least 5 long memories over 1500 characters
    "huge": (3000, 2),  # at least 2 over 3000
    "cases": CASES,
    "first_long": 12,       # cases whose first evidence is a long memory
    "distinct": 16,         # different memories used as evidence
    "max_use": 2,           # one memory is evidence in at most this many cases
    "unused_long": 8,       # long memories that are evidence for no case
    "mixed_memories": 15,   # mixed worlds: memories with both scripts
    "mixed_queries": 8,     # mixed worlds: queries in each language
}
MIXED_MIN_HAN = 5
MIXED_MIN_WORDS = 3

STOPWORDS = (
    "a", "about", "above", "after", "again", "against", "all", "also", "am", "an", "and", "any", "are", "around", "as",
    "at", "be", "because", "been", "before", "being", "below", "between", "both", "but", "by", "can", "could", "did",
    "do", "does", "doing", "down", "during", "each", "even", "ever", "every", "few", "for", "from", "further", "get",
    "gets", "got", "had", "has", "have", "having", "he", "her", "here", "hers", "herself", "him", "himself", "his",
    "how", "i", "if", "in", "into", "is", "it", "its", "itself", "just", "like", "may", "me", "might", "more", "most",
    "much", "must", "my", "myself", "no", "nor", "not", "now", "of", "off", "on", "once", "one", "only", "onto", "or",
    "other", "ought", "our", "ours", "ourselves", "out", "over", "own", "same", "shall", "she", "should", "since",
    "so", "some", "still", "such", "than", "that", "the", "their", "theirs", "them", "themselves", "then", "there",
    "these", "they", "this", "those", "though", "through", "thus", "to", "too", "under", "until", "up", "upon", "us",
    "very", "was", "we", "were", "what", "whatever", "when", "whenever", "where", "whether", "which", "while", "who",
    "whom", "whose", "why", "will", "with", "within", "without", "would", "yet", "you", "your", "yours", "yourself",
    "yourselves", "did", "done", "make", "made", "going", "said", "says", "something", "anything", "everything",
    "someone", "anyone", "everyone", "many", "well", "really", "always", "never", "often", "usually", "maybe",
    "perhaps", "back", "away", "next", "last", "first", "second", "another", "else", "whichever", "however",
)

_HAN = "㐀-䶿一-鿿"
_HAN_RUN = re.compile("[%s]+" % _HAN)
_HAN_ONE = re.compile("[%s]" % _HAN)
_WORD = re.compile("[A-Za-z]+")
_LATIN_WORD = re.compile("[A-Za-z]{2,}")
_LETTER = re.compile("[A-Za-z]")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ID = re.compile(r"^m\d{3}$")


def content_terms(text):
    """The terms two texts are compared by: the lower-cased Latin words of 4 or more letters that are not in
    STOPWORDS, and the pairs of adjacent Han ideographs that are not in ALLOWED_PAIRS."""
    terms = {word.lower() for word in _WORD.findall(text) if len(word) >= 4 and word.lower() not in STOPWORDS}
    for run in _HAN_RUN.findall(text):
        terms.update(run[i:i + 2] for i in range(len(run) - 1) if run[i:i + 2] not in ALLOWED_PAIRS)
    return terms


def han_count(text):
    return len(_HAN_ONE.findall(text))


def latin_words(text):
    return len(_LATIN_WORD.findall(text))


def han_share(text):
    """Han ideographs over Han ideographs plus ASCII letters; None when there is neither."""
    han = han_count(text)
    total = han + len(_LETTER.findall(text))
    return han / total if total else None


def classify(text, sizes=None):
    """"short", "long" or None for a text of any other length."""
    sizes = sizes or SIZES
    if sizes["short"][0] <= len(text) <= sizes["short"][1]:
        return "short"
    if sizes["long_len"][0] <= len(text) <= sizes["long_len"][1]:
        return "long"
    return None


def is_date(value):
    if not isinstance(value, str) or not _DATE.match(value):
        return False
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        return False
    return True


def memory_ids(count):
    return ["m%03d" % number for number in range(1, count + 1)]


def case_ids(sizes):
    return ["q%02d" % number for number in range(1, sum(sizes["cases"].values()) + 1)]


def world_problems(world, name, sizes=None):
    """The problems of a world held in memory, as lines that start with `name`."""
    sizes = sizes or SIZES
    out = []

    def bad(message):
        out.append("%s: %s" % (name, message))

    if not isinstance(world, dict):
        return ["%s: the file must hold a JSON object" % name]
    for key in ("world", "language", "persona", "memories", "cases"):
        if key not in world:
            bad("missing %r" % key)
    if out:
        return out
    language, memories, cases = world["language"], world["memories"], world["cases"]
    if not isinstance(world["world"], str) or not world["world"]:
        bad("world must be a non-empty name")
    elif os.path.splitext(name)[0] != world["world"] and name.endswith(".json"):
        bad("file name does not match the world %r" % world["world"])
    if language not in LANGUAGES:
        bad("language must be one of %s" % ", ".join(LANGUAGES))
    if not isinstance(world["persona"], str) or not world["persona"].strip():
        bad("persona must be one line of text")
    if not isinstance(memories, dict) or not isinstance(cases, list):
        bad("memories must be an object and cases a list")
        return out

    texts, kinds, mixed_count = _memory_problems(memories, language, sizes, bad)
    _case_problems(cases, memories, texts, kinds, language, sizes, bad)
    if language == "mixed" and mixed_count < sizes["mixed_memories"]:
        bad("mixed: %d memories hold both at least %d Han ideographs and %d Latin words, at least %d needed" % (
            mixed_count, MIXED_MIN_HAN, MIXED_MIN_WORDS, sizes["mixed_memories"]))
    return out


def _memory_problems(memories, language, sizes, bad):
    """(texts that are strings, class of each memory, how many memories are mixed)."""
    if len(memories) != sizes["memories"]:
        bad("%d memories, expected %d" % (len(memories), sizes["memories"]))
    if sorted(memories) != memory_ids(sizes["memories"]):
        bad("memory ids must be %s to %s without gaps" % (memory_ids(sizes["memories"])[0], memory_ids(sizes["memories"])[-1]))
    texts, kinds, seen, mixed = {}, {}, {}, 0
    for mid in sorted(memories):
        memory = memories[mid]
        if not isinstance(memory, dict):
            bad("memory %s must be an object with text and date" % mid)
            continue
        if not is_date(memory.get("date")):
            bad("memory %s: date must be a real date, YYYY-MM-DD" % mid)
        text = memory.get("text")
        if not isinstance(text, str):
            bad("memory %s: text must be a string" % mid)
            continue
        texts[mid] = text
        kind = classify(text, sizes)
        if kind is None:
            bad("memory %s: %d characters is neither short (%d to %d) nor long (%d to %d)" % (
                mid, len(text), sizes["short"][0], sizes["short"][1], sizes["long_len"][0], sizes["long_len"][1]))
        else:
            kinds[mid] = kind
        if text in seen:
            bad("memory %s repeats the text of %s" % (mid, seen[text]))
        seen[text] = mid
        if language == "en" and han_count(text):
            bad("memory %s: an English world has no Han ideograph" % mid)
        share = han_share(text)
        if language == "zh" and (share is None or share < 0.5):
            bad("memory %s: a Chinese world needs at least half of the letters to be Han" % mid)
        if han_count(text) >= MIXED_MIN_HAN and latin_words(text) >= MIXED_MIN_WORDS:
            mixed += 1
    longs = sorted(mid for mid, kind in kinds.items() if kind == "long")
    low, high = sizes["long_count"]
    if not low <= len(longs) <= high:
        bad("%d long memories, expected %d to %d" % (len(longs), low, high))
    for key in ("big", "huge"):
        length, needed = sizes[key]
        count = sum(1 for mid in longs if len(texts[mid]) > length)
        if count < needed:
            bad("%d long memories over %d characters, at least %d needed" % (count, length, needed))
    return texts, kinds, mixed


def _case_problems(cases, memories, texts, kinds, language, sizes, bad):
    wanted = sizes["cases"]
    ids = case_ids(sizes)
    counts = {kind: 0 for kind in wanted}
    seen = {}
    evidence_use = {}
    first_long = 0
    english_queries = chinese_queries = 0
    for index, item in enumerate(cases):
        if not isinstance(item, dict):
            bad("case number %d must be an object" % (index + 1))
            continue
        cid = item.get("id")
        label = "case %s" % cid if isinstance(cid, str) else "case number %d" % (index + 1)

        def flag(message, label=label):
            bad("%s: %s" % (label, message))

        if cid not in ids:
            flag("id must be one of %s to %s" % (ids[0], ids[-1]))
        elif cid in seen:
            flag("id is used twice")
        else:
            seen[cid] = True
        kind = item.get("type")
        if kind not in wanted:
            flag("type must be one of %s" % ", ".join(wanted))
        else:
            counts[kind] += 1
        query = item.get("query")
        if not isinstance(query, str) or not sizes_in(QUERY_LENGTH, len(query)):
            flag("query must have %d to %d characters" % QUERY_LENGTH)
            query = None
        if query is not None:
            if han_count(query):
                chinese_queries += 1
            else:
                english_queries += 1
            if language == "en" and han_count(query):
                flag("an English world has no Han ideograph in a query")
            share = han_share(query)
            if language == "zh" and (share is None or share < 0.5):
                flag("a Chinese world needs at least half of the query letters to be Han")
        if kind != "quiet" and (not isinstance(item.get("why"), str) or not item["why"].strip()):
            flag("why must say in a sentence what connects query and memory")
        evidence = item.get("evidence")
        also_ok = item.get("also_ok")
        if not isinstance(also_ok, list) or not all(isinstance(i, str) for i in also_ok):
            flag("also_ok must be a list of memory ids")
            also_ok = []
        for mid in also_ok:
            if mid not in memories:
                flag("also_ok names an unknown memory %s" % mid)
        if not isinstance(evidence, list) or not all(isinstance(e, dict) for e in evidence):
            flag("evidence must be a list of {id, quote}")
            continue
        if kind == "quiet":
            if evidence:
                flag("a quiet case has no evidence")
            continue
        if not 1 <= len(evidence) <= 2:
            flag("evidence must have 1 or 2 entries, not %d" % len(evidence))
        good = []
        for entry in evidence:
            mid, quote = entry.get("id"), entry.get("quote")
            if mid not in memories or mid not in texts:
                flag("evidence names an unknown memory %r" % (mid,))
                continue
            if not isinstance(quote, str) or not sizes_in(QUOTE_LENGTH, len(quote)):
                flag("the quote of %s must have %d to %d characters" % ((mid,) + QUOTE_LENGTH))
                continue
            if quote not in texts[mid]:
                flag("the quote of %s is not an exact piece of its text" % mid)
                continue
            good.append((mid, quote))
        if set(mid for mid, _ in good) & set(also_ok):
            flag("also_ok shares a memory with the evidence")
        for mid in dict.fromkeys(e.get("id") for e in evidence):
            if mid in texts:
                evidence_use.setdefault(mid, []).append(cid)
        if evidence and isinstance(evidence[0].get("id"), str) and kinds.get(evidence[0]["id"]) == "long":
            first_long += 1
        if query is None or not good:
            continue
        shared = content_terms(query)
        if kind == "lexical" and not shared & content_terms(good[0][1]):
            flag("a lexical query shares no content term with its first quote")
        if kind == "paraphrase":
            common = sorted(set().union(*(shared & content_terms(q) for _, q in good)))
            if common:
                flag("a paraphrase query shares %s with its quotes" % ", ".join("'%s'" % t for t in common))
    for kind, number in wanted.items():
        if counts[kind] != number:
            bad("%d %s cases, expected %d" % (counts[kind], kind, number))
    missing = [cid for cid in ids if cid not in seen]
    if missing and len(cases) == len(ids):
        bad("case ids %s are missing" % ", ".join(missing))
    if first_long < sizes["first_long"]:
        bad("%d cases have their first evidence in a long memory, at least %d needed" % (first_long, sizes["first_long"]))
    if len(evidence_use) < sizes["distinct"]:
        bad("%d different memories are evidence, at least %d needed" % (len(evidence_use), sizes["distinct"]))
    for mid in sorted(evidence_use):
        if len(evidence_use[mid]) > sizes["max_use"]:
            bad("memory %s is evidence in %d cases, at most %d" % (mid, len(evidence_use[mid]), sizes["max_use"]))
    unused = [mid for mid, kind in sorted(kinds.items()) if kind == "long" and mid not in evidence_use]
    if len(unused) < sizes["unused_long"]:
        bad("%d long memories are evidence for no case, at least %d needed" % (len(unused), sizes["unused_long"]))
    if language == "mixed":
        if chinese_queries < sizes["mixed_queries"]:
            bad("mixed: %d Chinese queries, at least %d needed" % (chinese_queries, sizes["mixed_queries"]))
        if english_queries < sizes["mixed_queries"]:
            bad("mixed: %d English queries (no Han ideograph), at least %d needed" % (english_queries, sizes["mixed_queries"]))


def sizes_in(bounds, value):
    return bounds[0] <= value <= bounds[1]


def problems_of(path, sizes=None):
    name = os.path.basename(path)
    try:
        with open(path, encoding="utf-8") as handle:
            world = json.load(handle)
    except (OSError, ValueError) as error:
        return ["%s: cannot read (%s)" % (name, type(error).__name__)]
    return world_problems(world, name, sizes)


def world_files(arguments):
    for argument in arguments:
        if os.path.isdir(argument):
            for name in sorted(os.listdir(argument)):
                if name.endswith(".json"):
                    yield os.path.join(argument, name)
        else:
            yield argument


def main(arguments):
    files = list(world_files(arguments))
    if not files:
        print("no world files")
        return 1
    problems = []
    for path in files:
        problems.extend(problems_of(path))
    for line in problems:
        sys.stdout.buffer.write((line + "\n").encode("utf-8"))
    print("%d world file(s), %d problem(s)" % (len(files), len(problems)))
    sys.stdout.flush()
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
