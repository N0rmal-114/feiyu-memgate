"""The MCP switch `moods`: off by default; on, `memgate_remember` takes the memory's `mood` and `memgate_search` the
user's own mood right now (sent as context["mood"] of the recall)."""
import unittest

from feiyu_memgate.gateway.validate import MAX_CONTEXT_KEYS
from feiyu_memgate.model import MOODS
from tests.test_mcp_tools import FakeClient, make

REMEMBER_MOOD = ("The mood of the user in which this memory is especially worth recalling, because it says how the "
                 "user behaves in that mood, what helps them then, or what to avoid. One of: sad, angry, anxious, "
                 "tired, lonely, happy. Most memories have nothing to do with a mood: leave it out for them.")
SEARCH_MOOD = ("The user's own mood right now, when it is clear from the conversation, stated or implied by what "
               "happened: one of sad, angry, anxious, tired, lonely, happy. Leave it out when there is no clear mood, "
               "for a plain question, and when the feelings are somebody else's.")


class ListTests(unittest.TestCase):
    def test_the_two_arguments_are_declared_with_the_exact_texts(self):
        search, remember = make(moods=True).list()
        self.assertEqual(remember["inputSchema"]["properties"]["mood"],
                         {"type": "string", "enum": list(MOODS), "description": REMEMBER_MOOD})
        self.assertEqual(search["inputSchema"]["properties"]["mood"],
                         {"type": "string", "enum": list(MOODS), "description": SEARCH_MOOD})
        self.assertEqual(remember["inputSchema"]["required"], ["text"])
        self.assertEqual(search["inputSchema"]["required"], ["query"])

    def test_the_argument_stands_after_the_other_optional_ones(self):
        remember = make(moods=True, cues=True, replaces=True).list()[1]["inputSchema"]["properties"]
        self.assertEqual(list(remember), ["text", "cues", "replaces", "mood"])
        self.assertEqual(list(make(moods=True).list()[0]["inputSchema"]["properties"]), ["query", "limit", "mood"])

    def test_with_the_switch_off_the_list_is_what_it_was(self):
        expected = make().list()
        self.assertEqual(make(moods=False).list(), expected)
        for tool in expected:
            self.assertNotIn("mood", tool["inputSchema"]["properties"])
        self.assertNotIn("mood", make(cues=True, replaces=True).list()[1]["inputSchema"]["properties"])

    def test_the_list_is_a_fresh_copy_every_time(self):
        tools = make(moods=True)
        first = tools.list()
        first[0]["inputSchema"]["properties"]["mood"]["enum"].append("bored")
        first[1]["inputSchema"]["properties"]["mood"]["description"] = "changed"
        again = tools.list()
        self.assertEqual(again[0]["inputSchema"]["properties"]["mood"]["enum"], list(MOODS))
        self.assertEqual(again[1]["inputSchema"]["properties"]["mood"]["description"], REMEMBER_MOOD)

    def test_a_read_only_server_declares_it_on_search_only(self):
        (search,) = make(moods=True, read_only=True).list()
        self.assertIn("mood", search["inputSchema"]["properties"])


class RememberTests(unittest.TestCase):
    def test_a_mood_goes_on_the_message(self):
        client = FakeClient()
        for mood in MOODS:
            self.assertEqual(make(client, moods=True).run("memgate_remember", {"text": "t", "mood": mood}).status,
                             "saved")
        self.assertEqual([r["messages"][0]["mood"] for r in client.remembers], list(MOODS))

    def test_no_mood_or_null_mood_means_no_key(self):
        client = FakeClient()
        tools = make(client, moods=True)
        tools.call("memgate_remember", {"text": "t"})
        tools.call("memgate_remember", {"text": "t", "mood": None})
        self.assertEqual(len(client.remembers), 2)
        self.assertTrue(all("mood" not in r["messages"][0] for r in client.remembers))

    def test_an_invalid_mood_is_refused_in_both_languages_and_sends_nothing(self):
        client = FakeClient()
        for language, word in (("zh", "没有保存"), ("en", "Not saved")):
            tools = make(client, moods=True, language=language)
            for bad in ("bored", "", "Tired", 5, ["tired"], True, {"a": 1}):
                result = tools.run("memgate_remember", {"text": "t", "mood": bad})
                self.assertEqual((result.is_error, result.status), (True, "invalid"), bad)
                self.assertIn("mood", result.text)
                self.assertIn(word, result.text)
        self.assertEqual(client.remembers, [])
        self.assertNotEqual(make(moods=True, language="zh").run("memgate_remember", {"text": "t", "mood": "x"}).text,
                            make(moods=True, language="en").run("memgate_remember", {"text": "t", "mood": "x"}).text)

    def test_the_mood_is_ignored_when_the_switch_is_off(self):
        client = FakeClient()
        for value in ("tired", "not a mood", 5):
            self.assertEqual(make(client).run("memgate_remember", {"text": "t", "mood": value}).status, "saved")
        self.assertTrue(all("mood" not in r["messages"][0] for r in client.remembers))

    def test_it_goes_with_cues_and_replaces(self):
        client = FakeClient()
        make(client, moods=True, cues=True, replaces=True).call(
            "memgate_remember", {"text": "t", "mood": "tired", "cues": ["a"], "replaces": ["o"]})
        message = client.remembers[0]["messages"][0]
        self.assertEqual((message["mood"], message["cues"], message["replaces"]), ("tired", ["a"], ["o"]))


class SearchTests(unittest.TestCase):
    def test_the_mood_is_sent_as_the_context_key(self):
        client = FakeClient()
        make(client, moods=True).run("memgate_search", {"query": "tea", "mood": "tired"})
        self.assertEqual(client.recalls[0]["context"], {"mood": "tired"})

    def test_it_joins_the_configured_context_without_changing_it(self):
        client = FakeClient()
        base = {"channel": "mcp"}
        tools = make(client, moods=True, context=base)
        tools.run("memgate_search", {"query": "tea", "mood": "sad"})
        tools.run("memgate_search", {"query": "tea"})
        self.assertEqual(client.recalls[0]["context"], {"channel": "mcp", "mood": "sad"})
        self.assertEqual(client.recalls[1]["context"], {"channel": "mcp"})
        self.assertEqual(base, {"channel": "mcp"})
        self.assertEqual(tools.context, {"channel": "mcp"})

    def test_a_mood_wins_over_a_configured_context_key_of_the_same_name(self):
        client = FakeClient()
        make(client, moods=True, context={"mood": "happy"}).run("memgate_search", {"query": "t", "mood": "angry"})
        self.assertEqual(client.recalls[0]["context"], {"mood": "angry"})

    def test_a_full_context_is_sent_unchanged_rather_than_refused_for_one_key_too_many(self):
        client = FakeClient()
        full = {"k%d" % i: "v" for i in range(MAX_CONTEXT_KEYS)}
        make(client, moods=True, context=full).run("memgate_search", {"query": "tea", "mood": "tired"})
        self.assertEqual(client.recalls[0]["context"], full)
        # a full context that already has a mood key can still take the new one: the key count stays the same
        full = dict(full, mood="happy")
        del full["k0"]
        make(client, moods=True, context=full).run("memgate_search", {"query": "tea", "mood": "sad"})
        self.assertEqual(client.recalls[1]["context"], dict(full, mood="sad"))
        self.assertEqual(len(client.recalls[1]["context"]), MAX_CONTEXT_KEYS)

    def test_no_mood_leaves_the_context_as_it_was(self):
        client = FakeClient()
        tools = make(client, moods=True)
        tools.run("memgate_search", {"query": "tea"})
        tools.run("memgate_search", {"query": "tea", "mood": None})
        self.assertEqual([r["context"] for r in client.recalls], [None, None])

    def test_a_value_that_is_not_a_mood_is_left_out_and_the_search_goes_on(self):
        client = FakeClient()
        tools = make(client, moods=True)
        for bad in ("bored", "", "Tired", 5, ["tired"], True):
            self.assertEqual(tools.run("memgate_search", {"query": "tea", "mood": bad}).status, "found")
        self.assertEqual([r["context"] for r in client.recalls], [None] * 6)

    def test_the_mood_is_ignored_when_the_switch_is_off(self):
        client = FakeClient()
        make(client).run("memgate_search", {"query": "tea", "mood": "tired"})
        make(client, context={"channel": "mcp"}).run("memgate_search", {"query": "tea", "mood": "tired"})
        self.assertEqual([r["context"] for r in client.recalls], [None, {"channel": "mcp"}])


if __name__ == "__main__":
    unittest.main()
