"""The standing service: the one object the gateway and the commands talk to for core memory.

It joins the state file (the owner's marks, the cached selection) and the rule (select.choose). The selection
is made once a day, and again when the marks change; it is cached as refs only. What a request returns is read
from the stores at request time by the caller, so a memory that is gone is simply absent.

Logs and reports hold numbers and store names only, never memory text.
Standard library only.
"""
import threading
import time

from .select import RULES, choose


class Standing:
    def __init__(self, state, budget=800, item_max=120, utc_offset_hours=0.0, wall=time.time, rule="none"):
        if not isinstance(rule, str) or rule not in RULES:
            raise ValueError("rule must be one of %s" % ", ".join(RULES))
        self.state = state
        self.rule = rule
        self.budget = budget
        self.item_max = item_max
        self.utc_offset_hours = utc_offset_hours
        self.wall = wall
        self._lock = threading.Lock()

    def today(self):
        """Today's date, YYYY-MM-DD, at `utc_offset_hours` from UTC."""
        return time.strftime("%Y-%m-%d", time.gmtime(self.wall() + self.utc_offset_hours * 3600))

    def _key(self, stores):
        """The cache key: the rule and the set of stores, so a selection made under another rule is never served."""
        return "\n".join(["rule=" + self.rule] + sorted(stores))

    def _choose(self, stores, owner, scan):
        """(chosen, left_out, marks, records) from a fresh scan of `stores`; raises what scan raises."""
        records: list[tuple[str, dict]] = []
        for name in stores:
            records.extend((name, record) for record in scan(name))
        marks = self.state.marks(stores)
        chosen, left_out = choose(records, marks, owner, self.budget, self.item_max, rule=self.rule)
        return chosen, left_out, marks, records

    def core(self, stores, owner, scan):
        """(day, [(store, ref)], stale) for the stores taking part: the cached selection of the day when
        there is one that is still current, else a new one from `scan(name)` (that store's records() as a list).

        The cache holds one selection per rule and set of stores, and is made again when it is from another day or
        from before the last change of the marks. When a scan raises, an older selection is returned as it
        is, with its own day and stale True, and not overwritten; with none stored the answer is
        (today, [], True)."""
        key = self._key(stores)
        with self._lock:
            day, generation = self.today(), self.state.marks_gen()
            saved = self.state.selection(key)
            if saved is not None and saved[0] == day and saved[2] == generation:
                return day, saved[1], False
            try:
                chosen = self._choose(stores, owner, scan)[0]
            except Exception:  # noqa: BLE001 - a store that cannot be listed leaves the older answer standing
                if saved is not None:
                    return saved[0], saved[1], True
                return day, [], True
            # The generation read before the scan: a mark made during the scan makes the next request redo it.
            self.state.save_selection(key, day, chosen, generation)
            return day, chosen, False

    def mark(self, items):
        """Set marks, (store, ref, "add" | "remove" | None) each; the number of rows changed."""
        return self.state.set_marks(items)

    def marks(self, stores=None):
        return self.state.marks(stores)

    def overview(self, stores, owner, scan):
        """{"day", "chosen", "left_out", "marks", "characters", "rule"} from a fresh choice (the cache is not
        written): what the command line and `check` show. Raises what scan raises."""
        chosen, left_out, marks, records = self._choose(stores, owner, scan)
        length = {(store, record["ref"]): len(record["text"]) for store, record in records}
        return {"day": self.today(), "chosen": chosen, "left_out": left_out, "marks": marks,
                "characters": sum(length[pair] for pair in chosen), "rule": self.rule}

    def detail(self, stores, owner, scan):
        """The same as overview(), for the management view, but the new choice is saved as the selection of the
        day (as core() would), so what is shown is what the next conversation gets. Raises what scan raises, and
        then saves nothing (the older selection stays)."""
        key = self._key(stores)
        with self._lock:
            day, generation = self.today(), self.state.marks_gen()  # read before the scan, as in core()
            chosen, left_out, marks, records = self._choose(stores, owner, scan)
            self.state.save_selection(key, day, chosen, generation)
        length = {(store, record["ref"]): len(record["text"]) for store, record in records}
        return {"day": day, "chosen": chosen, "left_out": left_out, "marks": marks,
                "characters": sum(length[pair] for pair in chosen), "rule": self.rule}

    def close(self):
        self.state.close()
