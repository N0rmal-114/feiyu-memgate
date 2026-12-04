"""The rule that picks the core memories: a few of the owner's memories that a host always puts in front of the
chat model. Pure functions, no I/O, no model: the same records and marks always give the same answer.

Standard library only.
"""


def about_owner(fields, owner):
    """True when a memory is about the owner: its `about` is the owner, or it has no `about` and its `speaker`
    is the owner or is not recorded."""
    about = fields.get("about")
    if about is not None:
        return about == owner
    speaker = fields.get("speaker")
    return speaker is None or speaker == owner


RULES = ("none", "identity")


def replaced(store, record, index):
    """True when `record` of `store` is marked as replaced by a newer memory (its `superseded_by` field names a memory
    other than itself) and that memory is among `index`, the records by (store, ref): the same rule as the recall stage
    `superseded`, which counts a mark only while the newer memory exists in the same store. Core memory is for the
    owner, so every stored memory is visible to the lookup."""
    ref = (record.get("fields") or {}).get("superseded_by")
    return isinstance(ref, str) and bool(ref) and ref != record["ref"] and (store, ref) in index


def choose(records, marks, owner, budget=800, item_max=120, rule="none"):
    """(chosen, left_out) for `records`, an iterable of (store, record) with record = {"ref", "text", "date",
    "fields"} as a store's records() gives, and `marks`, a list of (store, ref, mark, at).

    1. A pair marked "remove" is never chosen.
    2. The pairs marked "add" come first, in the order of their time. One whose record is not among `records`
       is ignored (it may come back). One is taken whatever its length while the running total of characters
       stays within `budget`; the first that does not fit and every later one go to `left_out`.
    3. Only with `rule="identity"` (the default "none" stops after step 2: the core holds what the owner added
       and nothing else): the records of kind "identity" that are about the owner, not chosen yet and at most
       `item_max` characters, by date (no date sorts first), then store, then ref. Each is taken when it still
       fits the budget; one that does not fit is skipped and the next is tried. A record that a newer memory of
       its store replaced (`replaced`) is not picked by the rule; one the owner added by hand (step 2) stays.

    `chosen` and `left_out` are lists of (store, ref). Lengths are those of the stored text. A `rule` that is not
    one of RULES is a ValueError."""
    if not isinstance(rule, str) or rule not in RULES:
        raise ValueError("rule must be one of %s" % ", ".join(RULES))
    index = {(store, record["ref"]): record for store, record in records}
    removed = {(store, ref) for store, ref, mark, _ in marks if mark == "remove"}
    added = sorted((at, store, ref) for store, ref, mark, at in marks if mark == "add")
    chosen, left_out, chosen_set, total, full = [], [], set(), 0, False
    for _, store, ref in added:
        pair = (store, ref)
        if pair in removed or pair in chosen_set or pair not in index:
            continue
        length = len(index[pair]["text"])
        if full or total + length > budget:
            full = True
            left_out.append(pair)
            continue
        chosen.append(pair)
        chosen_set.add(pair)
        total += length
    if rule == "none":
        return chosen, left_out
    picked = []
    for pair, record in index.items():
        fields = record.get("fields") or {}
        if pair in removed or pair in chosen_set or fields.get("kind") != "identity":
            continue
        if not about_owner(fields, owner) or len(record["text"]) > item_max or replaced(pair[0], record, index):
            continue
        picked.append((record.get("date") or "", pair[0], pair[1]))
    for _, store, ref in sorted(picked):
        length = len(index[(store, ref)]["text"])
        if total + length <= budget:
            chosen.append((store, ref))
            total += length
    return chosen, left_out
