"""Check the world files of the chat test set (bench/chat/README.md) against its construction rules.

    python -B bench/chat/validate.py bench/chat/dev [more folders or files ...]

Prints one line per problem and exits 1 when there is any. The rules are the ones that make the labels
checkable: a chain memory belongs to the cluster of a direct memory, an association remark does not
name its cluster, a follow-up cannot be understood without its history. A world may also carry multi-turn
`sessions`; their rules are in session_problems().
"""
import datetime
import json
import os
import re
import sys

TYPES = ("remark-assoc", "remark-named", "follow-up", "quiet")
ROLES = ("fact", "episode", "filler")
# Per world: how many memories, clusters and cases of each type a complete world has.
MEMORIES = 60
CLUSTERS = (12, 18)
CASES = {"remark-assoc": 12, "remark-named": 6, "follow-up": 8, "quiet": 4}
TEXT_LENGTH = (10, 70)
FOLLOW_UP_MAX = 12  # characters of the last message of a follow-up
# Sessions (optional): a world that has them has exactly SESSIONS, each of SESSION_TURNS turns.
SESSIONS = 3
SESSION_TURNS = (6, 9)
SESSION_KINDS = ("open", "named", "continue", "idle", "return", "nextday")
USER_LENGTH = (1, 30)
ASSISTANT_LENGTH = (1, 50)
# Memory labels (optional): what a model fills in when the memory tool asks for a kind and an event date.
KINDS = ("identity", "preference", "event", "plan", "entity")
# Standing cases (optional): a world that has them has exactly STANDING. Their message must not look like the
# direct memory; these two-character function words are let through.
STANDING = 6
STANDING_MESSAGE = (4, 30)
# Updates (optional): a world that has them has exactly UPDATES, of the types given here.
UPDATES = 6
UPDATE_TYPES = {"change": 4, "refine": 2}
UPDATE_SAID = (4, 40)
UPDATE_TEXT = (8, 80)
UPDATE_ASK = (4, 30)
# Dated sentences (optional): a world that has them has exactly DATED, of the types given here.
DATED = 6
DATED_TYPES = {"date-only": 2, "date-topic": 2, "empty-range": 1, "aside": 1}
DATED_MESSAGE = (4, 30)
DATED_DAYS_AFTER = 400  # `today` is at most this many days after the latest memory
# Partials (optional): a world that has them has exactly PARTIALS. One memory holds two lasting facts, one of
# them stops being true later. Strings are limited like those of an update (UPDATE_SAID, UPDATE_TEXT, UPDATE_ASK).
PARTIALS = 2
PARTIAL_KEYS = {"id", "old", "said", "new", "changed", "kept", "ask", "why"}
ALLOWED_PAIRS = ("一个", "什么", "时候", "自己", "可以", "没有", "还是", "已经", "因为", "所以", "但是", "就是", "这个", "那个",
                 "一直", "最近", "每次", "每天", "我们", "怎么")


def problems_of(path):
    out = []

    def bad(message):
        out.append("%s: %s" % (os.path.basename(path), message))

    try:
        with open(path, encoding="utf-8") as handle:
            world = json.load(handle)
    except (OSError, ValueError) as error:
        return ["%s: cannot read (%s)" % (os.path.basename(path), type(error).__name__)]
    for key in ("world", "persona", "clusters", "memories", "cases"):
        if key not in world:
            bad("missing %r" % key)
    if out:
        return out
    clusters, memories, cases = world["clusters"], world["memories"], world["cases"]

    if len(memories) != MEMORIES:
        bad("%d memories, expected %d" % (len(memories), MEMORIES))
    if not CLUSTERS[0] <= len(clusters) <= CLUSTERS[1]:
        bad("%d clusters, expected %d to %d" % (len(clusters), CLUSTERS[0], CLUSTERS[1]))
    for cid, cluster in clusters.items():
        terms = cluster.get("terms")
        if not cluster.get("entity") or not isinstance(terms, list) or not terms or not all(isinstance(t, str) and t for t in terms):
            bad("cluster %s needs an entity and a non-empty list of terms" % cid)

    texts = {}
    by_cluster = {}
    for mid, memory in memories.items():
        if "kind" in memory and memory["kind"] not in KINDS:
            bad("memory %s: kind must be one of %s" % (mid, ", ".join(KINDS)))
        if "event_date" in memory and not _is_date(memory["event_date"]):
            bad("memory %s: event_date must be a real date, YYYY-MM-DD" % mid)
        text, date, cid, role = memory.get("text"), memory.get("date"), memory.get("cluster"), memory.get("role")
        if not isinstance(text, str) or not TEXT_LENGTH[0] <= len(text) <= TEXT_LENGTH[1]:
            bad("memory %s: text must have %d to %d characters" % (mid, TEXT_LENGTH[0], TEXT_LENGTH[1]))
            continue
        if text in texts:
            bad("memory %s repeats the text of %s" % (mid, texts[text]))
        texts[text] = mid
        try:
            datetime.date.fromisoformat(date)
        except (TypeError, ValueError):
            bad("memory %s: bad date" % mid)
        if role not in ROLES:
            bad("memory %s: role must be one of %s" % (mid, ", ".join(ROLES)))
        if role == "filler":
            if cid is not None:
                bad("memory %s: a filler has no cluster" % mid)
            continue
        if cid not in clusters:
            bad("memory %s: unknown cluster %r" % (mid, cid))
            continue
        by_cluster.setdefault(cid, []).append(mid)
        if not any(term in text for term in clusters[cid]["terms"]):
            bad("memory %s does not mention any term of its cluster %s" % (mid, cid))
    for cid in clusters:
        roles = [memories[mid]["role"] for mid in by_cluster.get(cid, [])]
        if roles.count("fact") != 1 or not 1 <= roles.count("episode") <= 3:
            bad("cluster %s needs exactly one fact and one to three episodes" % cid)

    counts = dict.fromkeys(TYPES, 0)
    seen = set()
    for case in cases:
        cid_ = case.get("id")
        kind = case.get("type")
        if kind not in TYPES:
            bad("case %s: unknown type %r" % (cid_, kind))
            continue
        counts[kind] += 1
        if cid_ in seen:
            bad("case id %s is used twice" % cid_)
        seen.add(cid_)
        message = case.get("message")
        if not isinstance(message, str) or not message.strip():
            bad("case %s: empty message" % cid_)
            continue
        labels = {}
        for key in ("direct", "chain", "also_ok"):
            value = case.get(key, [])
            if not isinstance(value, list) or any(mid not in memories for mid in value):
                bad("case %s: %s names an unknown memory" % (cid_, key))
                value = []
            labels[key] = value
        direct, chain, also = labels["direct"], labels["chain"], labels["also_ok"]
        if len(set(direct + chain + also)) != len(direct + chain + also):
            bad("case %s: a memory appears in two of direct, chain, also_ok" % cid_)
        history = case.get("history", [])
        if not isinstance(history, list) or any(
                not isinstance(turn, dict) or turn.get("role") not in ("user", "assistant")
                or not isinstance(turn.get("content"), str) or not turn["content"].strip() for turn in history):
            bad("case %s: history must be a list of {role, content}" % cid_)
            history = []
        direct_clusters = {memories[mid].get("cluster") for mid in direct}
        if kind == "quiet":
            if direct or chain or also:
                bad("case %s: a quiet case has no labels" % cid_)
        elif not direct:
            bad("case %s: no direct memory" % cid_)
        if kind == "remark-assoc":
            if history:
                bad("case %s: a remark has no history" % cid_)
            if not case.get("why"):
                bad("case %s: an association needs its reason in 'why'" % cid_)
            for mid in direct:
                cluster = clusters.get(memories[mid].get("cluster"))
                if cluster and any(term in message for term in cluster["terms"]):
                    bad("case %s: the remark names the cluster of %s" % (cid_, mid))
            for mid in chain:
                if memories[mid].get("cluster") not in direct_clusters or memories[mid].get("role") != "episode":
                    bad("case %s: chain memory %s is not an episode of a direct memory's cluster" % (cid_, mid))
        if kind == "remark-named":
            if history:
                bad("case %s: a remark has no history" % cid_)
            named = [c for c in direct_clusters if c in clusters and any(t in message for t in clusters[c]["terms"])]
            if not named:
                bad("case %s: the remark names no cluster of its direct memories" % cid_)
        if kind == "follow-up":
            if len(history) < 2 or history[-1]["role"] != "assistant":
                bad("case %s: a follow-up needs at least two turns of history ending with the assistant" % cid_)
            if len(message) > FOLLOW_UP_MAX:
                bad("case %s: the last message of a follow-up has at most %d characters" % (cid_, FOLLOW_UP_MAX))
            for mid in direct:
                cluster = clusters.get(memories[mid].get("cluster"))
                if cluster and any(term in message for term in cluster["terms"]):
                    bad("case %s: the last message names the cluster of %s" % (cid_, mid))
    for kind, wanted in CASES.items():
        if counts[kind] != wanted:
            bad("%d cases of type %s, expected %d" % (counts[kind], kind, wanted))
    if "sessions" in world:
        session_problems(world["sessions"], clusters, memories, bad)
    if "standing" in world:
        standing_problems(world["standing"], clusters, memories, bad)
    if "updates" in world:
        updates_problems(world["updates"], memories, bad)
    if "dated" in world:
        dated_problems(world["dated"], clusters, memories, bad)
    if "partials" in world:
        partials_problems(world["partials"], world.get("updates"), memories, bad)
    return out


def _is_date(value):
    """A string of the form YYYY-MM-DD that is a real calendar date."""
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return False
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _terms(clusters, cid):
    """The terms of a cluster as a list of strings (a malformed cluster has none: its own check reports it)."""
    terms = clusters.get(cid, {}).get("terms") if isinstance(clusters.get(cid), dict) else None
    return [t for t in terms if isinstance(t, str) and t] if isinstance(terms, list) else []


def session_problems(sessions, clusters, memories, bad):
    """The rules of the multi-turn sessions of a world; every violation goes to bad() as one line."""
    if not isinstance(sessions, list):
        bad("sessions must be a list")
        return
    if len(sessions) != SESSIONS:
        bad("a world with sessions has exactly %d of them, found %d" % (SESSIONS, len(sessions)))
    seen = set()
    used = {}  # cluster -> the first session that has a turn about it
    for number, session in enumerate(sessions, 1):
        sid = session.get("id") if isinstance(session, dict) else None
        name = sid if isinstance(sid, str) and sid else "#%d" % number

        def flag(message, turn=None, name=name):
            bad("session %s%s: %s" % (name, "" if turn is None else " turn %d" % turn, message))

        if not isinstance(session, dict):
            flag("is not an object")
            continue
        if not isinstance(sid, str) or not sid:
            flag("needs an id")
        elif sid in seen:
            flag("id is used twice")
        seen.add(sid)
        turns = session.get("turns")
        if not isinstance(turns, list):
            flag("turns must be a list")
            continue
        if not SESSION_TURNS[0] <= len(turns) <= SESSION_TURNS[1]:
            flag("%d turns, a session has %d to %d" % (len(turns), SESSION_TURNS[0], SESSION_TURNS[1]))

        kinds = []
        about = []          # the cluster of each turn, None for none or for an unusable one
        conversation = set()  # clusters of the conversation so far
        before = set()      # clusters of the conversation before the current one
        nextday_at = None
        for index, turn in enumerate(turns, 1):
            if not isinstance(turn, dict):
                flag("is not an object", index)
                kinds.append(None)
                about.append(None)
                continue
            kind = turn.get("kind")
            if kind not in SESSION_KINDS:
                flag("unknown kind %r" % (kind,), index)
                kind = None
            kinds.append(kind)
            user, assistant = turn.get("user"), turn.get("assistant")
            if not isinstance(user, str) or not USER_LENGTH[0] <= len(user) <= USER_LENGTH[1]:
                flag("user must have %d to %d characters" % USER_LENGTH, index)
                user = ""
            if assistant is None:
                if index != len(turns):
                    flag("needs an assistant line (only the last turn may go without)", index)
            elif not isinstance(assistant, str) or not ASSISTANT_LENGTH[0] <= len(assistant) <= ASSISTANT_LENGTH[1]:
                flag("assistant must have %d to %d characters" % ASSISTANT_LENGTH, index)
                turn = dict(turn, assistant=None)

            cid = turn.get("cluster")
            if cid is not None and cid not in clusters:
                flag("unknown cluster %r" % (cid,), index)
                cid = None
            about.append(cid)
            labels = {}
            for key in ("direct", "also_ok"):
                value = turn.get(key)
                if not isinstance(value, list) or any(not isinstance(m, str) or m not in memories for m in value):
                    flag("%s must be a list of known memories" % key, index)
                    value = []
                labels[key] = value
            direct, also = labels["direct"], labels["also_ok"]
            if set(direct) & set(also):
                flag("a memory is in both direct and also_ok", index)
            if len(set(direct)) != len(direct) or len(set(also)) != len(also):
                flag("a memory is listed twice", index)

            # a new conversation starts here
            fresh = turn.get("new_conversation")
            gap = turn.get("gap_days")
            if fresh is not None and fresh is not True:
                flag("new_conversation is true or absent", index)
            if fresh is True:
                if not isinstance(gap, int) or isinstance(gap, bool) or gap < 1:
                    flag("a new conversation needs gap_days, an integer of at least 1", index)
                if index == 1:
                    flag("the first turn cannot start a new conversation", index)
                else:
                    before, conversation = conversation, set()
            elif gap is not None:
                flag("gap_days only goes with new_conversation", index)
            if fresh is True and kind != "nextday":
                flag("only the nextday turn starts a new conversation", index)
            if kind == "nextday":
                if fresh is not True:
                    flag("a nextday turn must carry new_conversation", index)
                if nextday_at is None:
                    nextday_at = index

            members = [m for m in direct if m in memories]
            outside = [m for m in members if memories[m].get("cluster") != cid]
            terms = _terms(clusters, cid) if cid else []
            named = any(term in user for term in terms)
            previous = about[-2] if index > 1 else None
            if kind == "idle":
                if cid is not None or direct or also:
                    flag("an idle turn has no cluster and no memories", index)
            elif kind is not None:
                if cid is None:
                    flag("a %s turn needs a cluster" % kind, index)
                else:
                    if kind in ("open", "continue", "return", "nextday") and named:
                        flag("the line names the cluster %s" % cid, index)
                    if kind == "named":
                        if not named:
                            flag("the line names no term of the cluster %s" % cid, index)
                        if not direct or outside:
                            flag("direct must be non-empty and all of cluster %s" % cid, index)
                    elif kind == "open":
                        facts = [m for m in memories if memories[m].get("cluster") == cid and memories[m].get("role") == "fact"]
                        if direct != facts:
                            flag("direct must be exactly the fact of cluster %s" % cid, index)
                    else:
                        if not 1 <= len(direct) <= 2 or outside:
                            flag("direct must be 1 or 2 memories of cluster %s" % cid, index)
                    if kind == "continue" and (index == 1 or previous != cid):
                        flag("the turn before must be about the same cluster %s" % cid, index)
                    if kind == "return":
                        if cid not in conversation:
                            flag("cluster %s did not appear earlier in this conversation" % cid, index)
                        if index > 1 and previous == cid:
                            flag("the turn before must have another cluster or none", index)
                    if kind == "nextday" and cid not in before:
                        flag("cluster %s did not appear in the conversation before" % cid, index)
            if cid is not None:
                conversation.add(cid)
                if used.setdefault(cid, name) != name:
                    flag("cluster %s is also used by session %s" % (cid, used[cid]), index)

        for kind in ("open", "continue", "idle", "return"):
            if kind not in kinds:
                flag("has no %s turn" % kind)
        if kinds.count("nextday") != 1:
            flag("needs exactly one nextday turn, has %d" % kinds.count("nextday"))
        if kinds and kinds[0] not in ("open", "named"):
            flag("the first turn must be open or named", 1)
        if len({c for c in about if c}) < 2:
            flag("needs at least two different clusters")
        if nextday_at is not None:
            if len(turns) - nextday_at > 2:
                flag("at most two turns may follow the nextday turn", nextday_at + 3)
            for index in range(nextday_at + 1, len(turns) + 1):
                if kinds[index - 1] not in ("continue", "idle", "named", "open"):
                    flag("after the nextday turn only continue, idle, named or open", index)

        # a scripted reply must not hand the name of the topic to a later lookup
        for index, turn in enumerate(turns, 1):
            line = turn.get("assistant") if isinstance(turn, dict) else None
            if not isinstance(line, str):
                continue
            for later in range(index, len(turns) + 1):
                cid = about[later - 1]
                hit = [t for t in _terms(clusters, cid) if t in line] if cid else []
                if hit:
                    flag("the assistant line contains the term %r of cluster %s (turn %d)" % (hit[0], cid, later), index)
                    break


def _pairs(text):
    """The pairs of consecutive CJK ideographs (U+4E00 to U+9FFF) of a text; a pair never spans another character."""
    return {run[i:i + 2] for run in re.findall(r"[\u4e00-\u9fff]+", text) for i in range(len(run) - 1)}


def _words(text):
    """The ASCII words (two or more letters or digits), lower case."""
    return {word.lower() for word in re.findall("[A-Za-z0-9]{2,}", text)}


def shared_runs(message, text):
    """The wording a standing message shares with a memory text: sorted list of the two-ideograph runs (apart from
    ALLOWED_PAIRS) and the ASCII words that occur in both. Every "主人" is taken out of both strings first; what
    stood on its two sides does not become a pair."""
    message, text = message.replace("主人", " "), text.replace("主人", " ")
    return sorted((_pairs(message) & _pairs(text)) - set(ALLOWED_PAIRS) | (_words(message) & _words(text)))


def standing_problems(standing, clusters, memories, bad):
    """The rules of the `standing` cases of a world; every violation goes to bad() as one line."""
    if not isinstance(standing, list):
        bad("standing must be a list")
        return
    if len(standing) != STANDING:
        bad("a world with standing cases has exactly %d of them, found %d" % (STANDING, len(standing)))
    wanted = ["k%02d" % n for n in range(1, STANDING + 1)]
    seen = set()
    used = {}  # direct memory -> number of cases that have it
    for number, case in enumerate(standing, 1):
        cid = case.get("id") if isinstance(case, dict) else None
        name = cid if isinstance(cid, str) and cid else "#%d" % number

        def flag(message, name=name):
            bad("standing %s: %s" % (name, message))

        if not isinstance(case, dict):
            flag("is not an object")
            continue
        if cid not in wanted:
            flag("id is not one of %s to %s" % (wanted[0], wanted[-1]))
        elif cid in seen:
            flag("id is used twice")
        seen.add(cid)
        message = case.get("message")
        if not isinstance(message, str) or not STANDING_MESSAGE[0] <= len(message) <= STANDING_MESSAGE[1]:
            flag("message must have %d to %d characters" % STANDING_MESSAGE)
            message = None
        why = case.get("why")
        if not isinstance(why, str) or not why.strip():
            flag("needs its reason in 'why'")

        direct = case.get("direct")
        if not isinstance(direct, list) or not 1 <= len(direct) <= 2 or any(not isinstance(m, str) for m in direct):
            flag("direct must be a list of 1 or 2 memories")
            direct = []
        elif len(set(direct)) != len(direct):
            flag("a memory is listed twice in direct")
        known = [m for m in dict.fromkeys(direct) if m in memories]
        if len(known) != len(set(direct)):
            flag("direct names an unknown memory")
        for mid in known:
            if memories[mid].get("role") not in ("fact", "filler"):
                flag("direct memory %s must be a fact or a filler" % mid)
            used[mid] = used.get(mid, 0) + 1
        also = case.get("also_ok")
        if not isinstance(also, list) or any(not isinstance(m, str) for m in also):
            flag("also_ok must be a list of memories")
        else:
            if any(m not in memories for m in also):
                flag("also_ok names an unknown memory")
            if set(also) & set(direct):
                flag("a memory is in both direct and also_ok")
        if message is None:
            continue
        for mid in known:
            cluster = memories[mid].get("cluster")
            if cluster in clusters and any(term in message for term in _terms(clusters, cluster)):
                flag("the message names the cluster of %s" % mid)
            text = memories[mid].get("text")
            runs = shared_runs(message, text) if isinstance(text, str) else []
            if runs:
                flag("the message shares %s with direct memory %s" % (", ".join("'%s'" % run for run in runs), mid))
    if len(used) < 4 and any(isinstance(c, dict) for c in standing):
        bad("standing: the cases use only %d different direct memories, at least 4 are needed" % len(used))
    for mid, count in sorted(used.items()):
        if count > 2:
            bad("standing: memory %s is direct in %d cases, at most 2" % (mid, count))


def memory_day(memory):
    """The day of a memory as a datetime.date: its event_date when it has one, else its date; None when that is
    not a real date (the memory's own check reports it)."""
    if not isinstance(memory, dict):
        return None
    value = memory["event_date"] if "event_date" in memory else memory.get("date")
    return datetime.date.fromisoformat(value) if _is_date(value) else None


def _string_in(value, limits):
    return isinstance(value, str) and limits[0] <= len(value) <= limits[1]


def _latest_day(memories):
    """The newest day any memory has, counting both its `date` and its `event_date`; None when there is none.
    A `new` date must lie after it."""
    days = [d for memory in memories.values() if isinstance(memory, dict)
            for d in (memory_day({"date": memory.get("date")}),
                      memory_day({"date": memory["event_date"]}) if "event_date" in memory else None) if d]
    return max(days) if days else None


def updates_problems(updates, memories, bad):
    """The rules of the `updates` of a world; every violation goes to bad() as one line."""
    if not isinstance(updates, list):
        bad("updates must be a list")
        return
    total = sum(UPDATE_TYPES.values())
    if len(updates) != total:
        bad("a world with updates has exactly %d of them, found %d" % (total, len(updates)))
    wanted = ["u%02d" % n for n in range(1, total + 1)]
    latest = _latest_day(memories)
    texts = {m.get("text"): mid for mid, m in memories.items() if isinstance(m, dict)}
    seen = set()
    counts = dict.fromkeys(UPDATE_TYPES, 0)
    old_of = {}  # memory -> the first update that has it as `old`
    new_texts = {}  # new text -> the first update that has it
    for number, entry in enumerate(updates, 1):
        uid = entry.get("id") if isinstance(entry, dict) else None
        name = uid if isinstance(uid, str) and uid else "#%d" % number

        def flag(message, name=name):
            bad("update %s: %s" % (name, message))

        if not isinstance(entry, dict):
            flag("is not an object")
            continue
        if uid not in wanted:
            flag("id is not one of %s to %s" % (wanted[0], wanted[-1]))
        elif uid in seen:
            flag("id is used twice")
        seen.add(uid)
        kind = entry.get("type")
        if kind not in UPDATE_TYPES:
            flag("type must be %s" % " or ".join(UPDATE_TYPES))
        else:
            counts[kind] += 1
        old = entry.get("old")
        if not isinstance(old, str):
            flag("old must be a memory id")
        elif old not in memories:
            flag("old names an unknown memory")
        else:
            if memories[old].get("role") not in ("fact", "filler"):
                flag("old memory %s must be a fact or a filler" % old)
            if old in old_of:
                flag("memory %s is also the old of %s" % (old, old_of[old]))
            else:
                old_of[old] = name
        if not _string_in(entry.get("said"), UPDATE_SAID):
            flag("said must have %d to %d characters" % UPDATE_SAID)
        why = entry.get("why")
        if not isinstance(why, str) or not why.strip():
            flag("needs its reason in 'why'")
        new = entry.get("new")
        if not isinstance(new, dict):
            flag("new must be an object")
        else:
            if set(new) != {"text", "date"}:
                flag("new must hold exactly text and date")
            text = new.get("text")
            if "text" in new and not _string_in(text, UPDATE_TEXT):
                flag("new text must have %d to %d characters" % UPDATE_TEXT)
            elif "text" in new:
                if text in texts:
                    flag("new text repeats the text of memory %s" % texts[text])
                if text in new_texts:
                    flag("new text repeats the new text of %s" % new_texts[text])
                new_texts.setdefault(text, name)
            if "date" in new:
                if not _is_date(new["date"]):
                    flag("new date must be a real date, YYYY-MM-DD")
                elif latest is not None and datetime.date.fromisoformat(new["date"]) <= latest:
                    flag("new date must be later than every memory (the latest is %s)" % latest.isoformat())
        asks = entry.get("asks")
        if not isinstance(asks, list) or len(asks) != 2 or any(not isinstance(a, str) for a in asks):
            flag("asks must be a list of 2 strings")
        else:
            if asks[0] == asks[1]:
                flag("asks must be two different strings")
            if any(not _string_in(a, UPDATE_ASK) for a in asks):
                flag("each ask must have %d to %d characters" % UPDATE_ASK)
            if entry.get("said") in asks:
                flag("an ask equals said")
    for kind, wanted_count in UPDATE_TYPES.items():
        if counts[kind] != wanted_count:
            bad("updates: %d of type %s, need %d" % (counts[kind], kind, wanted_count))


def partials_problems(partials, updates, memories, bad):
    """The rules of the `partials` of a world (`updates` is the world's list of updates, or None); every violation
    goes to bad() as one line."""
    if not isinstance(partials, list):
        bad("partials must be a list")
        return
    if len(partials) != PARTIALS:
        bad("a world with partials has exactly %d of them, found %d" % (PARTIALS, len(partials)))
    wanted = ["p%02d" % n for n in range(1, PARTIALS + 1)]
    latest = _latest_day(memories)
    update_old = {}  # memory -> the first update that has it as `old`
    for number, entry in enumerate(updates if isinstance(updates, list) else [], 1):
        if isinstance(entry, dict) and isinstance(entry.get("old"), str):
            update_old.setdefault(entry["old"], entry["id"] if isinstance(entry.get("id"), str) else "#%d" % number)
    update_texts = {}
    for number, entry in enumerate(updates if isinstance(updates, list) else [], 1):
        new = entry.get("new") if isinstance(entry, dict) else None
        if isinstance(new, dict) and isinstance(new.get("text"), str):
            update_texts.setdefault(new["text"], entry["id"] if isinstance(entry.get("id"), str) else "#%d" % number)
    texts = {m.get("text"): mid for mid, m in memories.items() if isinstance(m, dict)}
    seen = set()
    old_of = {}  # memory -> the first partial that has it as `old`
    new_texts = {}  # new text -> the first partial that has it
    for number, entry in enumerate(partials, 1):
        pid = entry.get("id") if isinstance(entry, dict) else None
        name = pid if isinstance(pid, str) and pid else "#%d" % number

        def flag(message, name=name):
            bad("partials %s: %s" % (name, message))

        if not isinstance(entry, dict):
            flag("is not an object")
            continue
        if set(entry) != PARTIAL_KEYS:
            flag("must hold exactly the keys %s" % ", ".join(sorted(PARTIAL_KEYS)))
        if pid not in wanted:
            flag("id is not one of %s" % ", ".join(wanted))
        elif pid in seen:
            flag("id is used twice")
        elif number <= len(wanted) and pid != wanted[number - 1]:
            flag("id is not in order, it should be %s" % wanted[number - 1])
        seen.add(pid)
        old = entry.get("old")
        if not isinstance(old, str):
            flag("old must be a memory id")
        elif old not in memories:
            flag("old names an unknown memory")
        else:
            if old in update_old:
                flag("old memory %s is already the old of update %s" % (old, update_old[old]))
            if old in old_of:
                flag("memory %s is also the old of %s" % (old, old_of[old]))
            else:
                old_of[old] = name
        if not _string_in(entry.get("said"), UPDATE_SAID):
            flag("said must have %d to %d characters" % UPDATE_SAID)
        ask = entry.get("ask")
        if not _string_in(ask, UPDATE_ASK):
            flag("ask must have %d to %d characters" % UPDATE_ASK)
        elif ask == entry.get("said"):
            flag("ask equals said")
        for key in ("changed", "kept"):
            if not isinstance(entry.get(key), str) or not entry[key].strip():
                flag("%s must be a non-empty string" % key)
        why = entry.get("why")
        if not isinstance(why, str) or not why.strip():
            flag("needs its reason in 'why'")
        new = entry.get("new")
        if not isinstance(new, dict):
            flag("new must be an object")
            continue
        if set(new) != {"text", "date"}:
            flag("new must hold exactly text and date")
        text = new.get("text")
        if "text" in new and not _string_in(text, UPDATE_TEXT):
            flag("new text must have %d to %d characters" % UPDATE_TEXT)
        elif "text" in new:
            if text in texts:
                flag("new text repeats the text of memory %s" % texts[text])
            if text in update_texts:
                flag("new text repeats the new text of update %s" % update_texts[text])
            if text in new_texts:
                flag("new text repeats the new text of %s" % new_texts[text])
            new_texts.setdefault(text, name)
        if "date" in new:
            if not _is_date(new["date"]):
                flag("new date must be a real date, YYYY-MM-DD")
            elif latest is not None and datetime.date.fromisoformat(new["date"]) <= latest:
                flag("new date must be later than every memory (the latest is %s)" % latest.isoformat())


def dated_problems(dated, clusters, memories, bad):
    """The rules of the `dated` sentences of a world; every violation goes to bad() as one line."""
    if not isinstance(dated, list):
        bad("dated must be a list")
        return
    total = sum(DATED_TYPES.values())
    if len(dated) != total:
        bad("a world with dated sentences has exactly %d of them, found %d" % (total, len(dated)))
    wanted = ["d%02d" % n for n in range(1, total + 1)]
    day_of = {mid: memory_day(m) for mid, m in memories.items()}
    day_of = {mid: day for mid, day in day_of.items() if day}
    latest = max(day_of.values()) if day_of else None
    seen = set()
    counts = dict.fromkeys(DATED_TYPES, 0)
    for number, entry in enumerate(dated, 1):
        did = entry.get("id") if isinstance(entry, dict) else None
        name = did if isinstance(did, str) and did else "#%d" % number

        def flag(message, name=name):
            bad("dated %s: %s" % (name, message))

        if not isinstance(entry, dict):
            flag("is not an object")
            continue
        if did not in wanted:
            flag("id is not one of %s to %s" % (wanted[0], wanted[-1]))
        elif did in seen:
            flag("id is used twice")
        seen.add(did)
        kind = entry.get("type")
        if kind not in DATED_TYPES:
            flag("type must be one of %s" % ", ".join(DATED_TYPES))
        else:
            counts[kind] += 1
        today = entry.get("today")
        if not _is_date(today):
            flag("today must be a real date, YYYY-MM-DD")
        elif latest is not None:
            gap = (datetime.date.fromisoformat(today) - latest).days
            if gap < 0:
                flag("today must be the latest day of the memories or later (%s)" % latest.isoformat())
            elif gap > DATED_DAYS_AFTER:
                flag("today must be at most %d days after the latest day of the memories (%s)" % (
                    DATED_DAYS_AFTER, latest.isoformat()))
        message = entry.get("message")
        if not _string_in(message, DATED_MESSAGE):
            flag("message must have %d to %d characters" % DATED_MESSAGE)
            message = None
        phrase = entry.get("phrase")
        if not isinstance(phrase, str) or not phrase or (message is not None and phrase not in message):
            flag("phrase must be a non-empty string that occurs in message")
        why = entry.get("why")
        if not isinstance(why, str) or not why.strip():
            flag("needs its reason in 'why'")

        span = entry.get("range")
        if not isinstance(span, list) or len(span) != 2 or not all(_is_date(d) for d in span):
            flag("range must be a list of two real dates, YYYY-MM-DD")
            span = None
        else:
            span = [datetime.date.fromisoformat(d) for d in span]
            if span[0] > span[1]:
                flag("range: the first end is after the second")
                span = None
        labels = {}
        for key in ("direct", "also_ok"):
            value = entry.get(key)
            if not isinstance(value, list) or any(not isinstance(m, str) for m in value):
                flag("%s must be a list of memories" % key)
                value = []
            elif any(m not in memories for m in value):
                flag("%s names an unknown memory" % key)
            if len(set(value)) != len(value):
                flag("a memory is listed twice in %s" % key)
            labels[key] = value
        direct, also = labels["direct"], labels["also_ok"]
        if set(direct) & set(also):
            flag("a memory is in both direct and also_ok")
        if span is None or kind not in DATED_TYPES:
            continue
        inside = sorted(mid for mid, day in day_of.items() if span[0] <= day <= span[1])
        known = [m for m in dict.fromkeys(direct) if m in memories]
        if kind == "date-only":
            if not 1 <= len(inside) <= 4:
                flag("a date-only sentence needs 1 to 4 memories in the range, the range holds %d" % len(inside))
            if set(direct) != set(inside):
                flag("direct must be exactly the memories in the range (%s)" % ", ".join(inside))
            if isinstance(message, str):
                hit = [t for cid in clusters for t in _terms(clusters, cid) if t in message]
                if hit:
                    flag("the message names the cluster of the term %r" % hit[0])
            continue
        if kind == "empty-range":
            if inside:
                flag("%d memories in the range, an empty-range sentence has none (%s)" % (len(inside), ", ".join(inside)))
            if direct or also:
                flag("direct and also_ok must be empty")
            continue
        # date-topic and aside: one or two memories of one cluster
        if not 1 <= len(direct) <= 2:
            flag("direct must be 1 or 2 memories")
        owners = {memories[m].get("cluster") for m in known}
        if known and (len(owners) != 1 or None in owners):
            flag("direct must all be memories of one cluster")
        if kind == "date-topic":
            for mid in known:
                if mid not in inside:
                    flag("direct memory %s is not in the range" % mid)
            if len(owners) == 1 and None not in owners:
                cid = next(iter(owners))
                if not any(m not in inside for m in day_of if memories[m].get("cluster") == cid):
                    flag("the cluster %s has no memory outside the range" % cid)
        elif known and all(m in inside for m in known):
            flag("at least one direct memory must lie outside the range")
    for kind, wanted_count in DATED_TYPES.items():
        if counts[kind] != wanted_count:
            bad("dated: %d of type %s, need %d" % (counts[kind], kind, wanted_count))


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
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
