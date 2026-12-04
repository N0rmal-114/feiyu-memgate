"""Core memory and the mark `superseded_by`: a memory the rule would pick is not handed out when a newer memory of the
same store replaced it; one the owner added by hand stays (the owner's choice wins)."""
import unittest

from feiyu_memgate.standing.select import choose

OWNER = "owner"
MARK = "superseded_by"


def ident(ref, text="x", date="2026-01-01", **fields):
    return {"ref": ref, "text": text, "date": date, "fields": dict(kind="identity", **fields)}


def refs(pairs):
    return [ref for _, ref in pairs]


class RuleSkipsMarkedTest(unittest.TestCase):
    def pick(self, records, marks=(), **kwargs):
        return choose(records, list(marks), OWNER, rule="identity", **kwargs)[0]

    def test_a_marked_memory_whose_replacement_is_stored_is_not_picked(self):
        records = [("s", ident("old", date="2026-01-01", **{MARK: "new"})), ("s", ident("new", date="2026-06-01"))]
        self.assertEqual(refs(self.pick(records)), ["new"])

    def test_a_mark_whose_replacement_is_gone_does_not_count(self):
        records = [("s", ident("old", **{MARK: "gone"}))]
        self.assertEqual(refs(self.pick(records)), ["old"])

    def test_the_replacement_must_be_in_the_same_store(self):
        records = [("s", ident("old", **{MARK: "new"})), ("t", ident("new"))]
        self.assertEqual(sorted(self.pick(records)), [("s", "old"), ("t", "new")])

    def test_a_memory_that_marks_itself_is_not_marked(self):
        self.assertEqual(refs(self.pick([("s", ident("old", **{MARK: "old"}))])), ["old"])

    def test_an_empty_or_unusable_mark_is_no_mark(self):
        for value in ("", None, 5):
            records = [("s", ident("a", **{MARK: value})), ("s", ident("b"))]
            self.assertEqual(sorted(refs(self.pick(records))), ["a", "b"], msg=value)

    def test_the_newer_memory_still_has_to_pass_the_rule_on_its_own(self):
        # the replacement is not an identity memory: the rule picks nothing, and the old one is not picked either
        records = [("s", ident("old", **{MARK: "new"})), ("s", {"ref": "new", "text": "x", "date": None,
                                                                "fields": {}})]
        self.assertEqual(self.pick(records), [])

    def test_a_chain_leaves_only_the_newest(self):
        records = [("s", ident("a", **{MARK: "b"})), ("s", ident("b", **{MARK: "c"})), ("s", ident("c"))]
        self.assertEqual(refs(self.pick(records)), ["c"])

    def test_a_marked_memory_does_not_use_up_the_budget(self):
        records = [("s", ident("old", text="x" * 60, date="2026-01-01", **{MARK: "new"})),
                   ("s", ident("new", text="y" * 60, date="2026-06-01"))]
        self.assertEqual(refs(self.pick(records, budget=100)), ["new"])


class OwnerAddedStaysTest(unittest.TestCase):
    def test_a_memory_added_by_hand_is_chosen_even_when_it_is_marked(self):
        records = [("s", ident("old", **{MARK: "new"})), ("s", ident("new"))]
        chosen, left = choose(records, [("s", "old", "add", 1.0)], OWNER, rule="identity")
        self.assertEqual(refs(chosen), ["old", "new"])
        self.assertEqual(left, [])

    def test_a_memory_added_by_hand_works_with_the_rule_off_too(self):
        records = [("s", ident("old", **{MARK: "new"})), ("s", ident("new"))]
        chosen, _ = choose(records, [("s", "old", "add", 1.0)], OWNER, rule="none")
        self.assertEqual(refs(chosen), ["old"])

    def test_a_removed_marked_memory_stays_out(self):
        records = [("s", ident("old", **{MARK: "new"})), ("s", ident("new"))]
        chosen, _ = choose(records, [("s", "old", "remove", 1.0)], OWNER, rule="identity")
        self.assertEqual(refs(chosen), ["new"])


class NoMarkNoChangeTest(unittest.TestCase):
    def test_records_without_marks_are_chosen_as_before(self):
        records = [("s", ident("a", date="2026-02-01")), ("s", ident("b", date="2026-01-01")), ("s", ident("c"))]
        chosen, left = choose(records, [], OWNER, rule="identity")
        self.assertEqual((refs(chosen), left), (["b", "c", "a"], []))


if __name__ == "__main__":
    unittest.main()
