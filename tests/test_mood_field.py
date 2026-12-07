"""The record field `mood` where fields are listed or printed: the owner's management routes and the `memories`
command, and the archive of the forgetting engine (which keeps every record field with the memory)."""
import unittest

from feiyu_memgate.forgetting.archive import Archive

from tests.test_cli_memories import Case as CliCase
from tests.test_cli_memories import run
from tests.test_gateway_manage import OWNER
from tests.test_gateway_manage import Case as ManageCase

WORN = "WORN-OUT do not ask about work, let the owner lie down for half an hour"
RECORDS = {"w": (WORN, "2026-03-03", {"kind": "preference", "mood": "tired"}, [])}


class ManagementRouteTests(ManageCase):
    def test_the_list_and_the_get_show_the_mood_with_the_other_fields(self):
        gw = self.gateway({"main": self.memory_store(records=RECORDS)})
        (memory,) = self.listing(gw).body["memories"]
        self.assertEqual(memory["fields"], {"kind": "preference", "mood": "tired", "audience": "owner"})
        got = gw.get_memory("owner", {"source": "main", "id": "w", "speaker": OWNER})
        self.assertEqual(got.status, 200)
        self.assertEqual(got.body["memory"]["fields"]["mood"], "tired")


class MemoriesCommandTests(CliCase):
    def test_show_prints_the_mood_among_the_fields(self):
        self.seed(records=RECORDS)
        code, out = run("memories", "show", "--config", self.config(), "private", "w")
        self.assertEqual(code, 0)
        self.assertIn("mood=tired", out)
        self.assertIn("kind=preference", out)


class ArchiveTests(unittest.TestCase):
    def test_the_archive_keeps_the_mood(self):
        archive = Archive(":memory:")
        self.addCleanup(archive.close)
        archive.add("s", "a", "worn out", "2026-01-02", 0, 1.0, 2.0, fields={"mood": "tired", "kind": "plan"})
        self.assertEqual(archive.get("s", "a").fields, {"mood": "tired", "kind": "plan"})


if __name__ == "__main__":
    unittest.main()
