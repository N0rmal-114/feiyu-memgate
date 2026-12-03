"""Recall cues in a remember request: what a message may carry, what the guards and the stores get.

A message of POST /v1/remember may carry "cues": 1 to 6 short phrases that say when the memory should come to
mind. The rules are written by hand below (counts, lengths, what is refused), not computed by the code under
test. Stores are covered by test_backend_cues.py and test_backend_embedding_cues.py.
"""
import unittest
from unittest import mock

from feiyu_memgate import config
from feiyu_memgate.backends.inmemory import InMemoryBackend
from feiyu_memgate.client import LocalClient, MemoryClient
from feiyu_memgate.client.http import OK, _clean_messages
from feiyu_memgate.core.redact import MARK
from feiyu_memgate.core.write import RedactGuard
from feiyu_memgate.gateway.app import Gateway
from feiyu_memgate.gateway.fields import request_fields
from feiyu_memgate.gateway.validate import BadCues, _valid_messages
from feiyu_memgate.model import MAX_CUE_CHARS, MAX_CUES, ClientPolicy, clean_cues

MSG = {"role": "user", "content": "the owner loves ice cream"}


class CueStore(InMemoryBackend):
    """An in-memory store that records the message dicts remember() receives."""

    def __init__(self, **options):
        super().__init__(**options)
        self.received = []

    def remember(self, messages, timeout=None, ctl=None):
        self.received.append([dict(m) for m in messages])
        return super().remember(messages, timeout, ctl)


class NoCueStore(CueStore):
    """A store written before cues existed: it keeps fields and no cues."""

    stores_cues = False


def one(text="x", **extra):
    return [dict({"role": "user", "content": text}, **extra)]


class CleanCuesTests(unittest.TestCase):
    def test_the_limits_are_the_documented_ones(self):
        self.assertEqual((MAX_CUES, MAX_CUE_CHARS), (6, 60))

    def test_good_lists_come_back_stripped_in_order(self):
        self.assertEqual(clean_cues(["a"]), ["a"])
        self.assertEqual(clean_cues([" hot  ", "\tcold\n"]), ["hot", "cold"])
        self.assertEqual(clean_cues(["a", "b", "c", "d", "e", "f"]), list("abcdef"))
        self.assertEqual(clean_cues(["x" * 60]), ["x" * 60])
        self.assertEqual(clean_cues(["  " + "x" * 60 + "  "]), ["x" * 60])  # the length is counted after stripping
        self.assertEqual(clean_cues(["天气好热"]), ["天气好热"])

    def test_exact_repeats_are_dropped_the_first_stays(self):
        self.assertEqual(clean_cues(["a", "b", "a", " b ", "c"]), ["a", "b", "c"])
        self.assertEqual(clean_cues(["a", "A"]), ["a", "A"])  # only exact repeats

    def test_the_limit_counts_the_list_as_given(self):
        self.assertIsNone(clean_cues(["a", "a", "a", "a", "a", "a", "a"]))  # seven given
        self.assertEqual(clean_cues(["a", "a", "a", "a", "a", "a"]), ["a"])  # six given

    def test_everything_else_is_refused(self):
        for value in ("hot", 5, True, {"a": "b"}, ("a",), [], list("abcdefg"), [5], [None], [["a"]],
                      ["a", 5], [True], [""], ["   "], ["\n"], ["x" * 61], ["  " + "x" * 61], ["a\nb"], ["a\r\nb"],
                      ["a\rb"], ["a b"], ["fine", ""], b"a", [b"a"]):
            with self.subTest(value=value):
                self.assertIsNone(clean_cues(value))

    def test_the_input_is_not_changed(self):
        given = [" a ", "b"]
        clean_cues(given)
        self.assertEqual(given, [" a ", "b"])


class ValidationTests(unittest.TestCase):
    def test_a_good_message_keeps_its_cues_cleaned(self):
        out = _valid_messages(one(cues=[" hot ", "summer", "hot"]))
        self.assertEqual(out, [{"role": "user", "content": "x", "cues": ["hot", "summer"]}])

    def test_null_is_no_cues_and_a_message_without_them_is_as_before(self):
        self.assertEqual(_valid_messages(one(cues=None)), [{"role": "user", "content": "x"}])
        self.assertEqual(_valid_messages(one()), [{"role": "user", "content": "x"}])

    def test_a_bad_value_refuses_the_whole_request_with_bad_cues(self):
        for value in ("hot", 5, [], list("abcdefg"), [5], [""], ["   "], ["x" * 61], ["a\nb"], [None], {"a": 1}):
            with self.subTest(value=value):
                with self.assertRaises(BadCues):
                    _valid_messages([{"role": "user", "content": "fine"}, dict(one()[0], cues=value)])

    def test_cues_do_not_count_toward_the_length_limits(self):
        cues = ["y" * 60] * 6
        four = [{"role": "user", "content": "x" * 4000, "cues": cues} for _ in range(4)]  # 16000: the total limit
        self.assertIsNotNone(_valid_messages(four))
        self.assertIsNone(_valid_messages(four + [{"role": "user", "content": "x"}]))  # the limit itself did not move
        self.assertIsNotNone(_valid_messages(one("x" * 4000, cues=cues)))  # the longest content a message may have

    def test_the_cues_of_every_message_are_checked_not_only_the_first(self):
        with self.assertRaises(BadCues):
            _valid_messages(one(cues=["fine"]) + one(cues=[""]))


class Case(unittest.TestCase):
    def gateway(self, stores, clients, **options):
        tokens = {name: ("tok-cue-%s-" % name).ljust(40, "0") for name in clients}
        gw = Gateway(stores, clients, tokens, log=lambda line: None, **options)
        self.addCleanup(gw.close)
        return gw

    @staticmethod
    def say(gw, *messages, **body):
        return gw.remember("o", dict(body, messages=[dict(MSG, **m) for m in messages]))


class GatewayTests(Case):
    def setup_store(self, store, **options):
        gw = self.gateway({"s": store}, {"o": ClientPolicy("o", write="s", recall=("s",))}, **options)
        return gw

    def test_a_bad_cues_value_is_a_400_with_its_own_code_and_nothing_is_written(self):
        store = CueStore()
        gw = self.setup_store(store)
        for value in ("hot", [], list("abcdefg"), [5], [""], ["x" * 61], ["a\nb"]):
            reply = self.say(gw, {}, {"cues": value})
            with self.subTest(value=value):
                self.assertEqual((reply.status, reply.body["code"]), (400, "bad_cues"))
        self.assertEqual(store.refs(), [])
        self.assertEqual(store.received, [])

    def test_a_bad_message_is_still_bad_messages(self):
        gw = self.setup_store(CueStore())
        reply = gw.remember("o", {"messages": [{"role": "user", "content": "", "cues": ["a"]}]})
        self.assertEqual((reply.status, reply.body["code"]), (400, "bad_messages"))

    def test_a_store_that_keeps_cues_gets_them_cleaned(self):
        store = CueStore()
        gw = self.setup_store(store)
        reply = self.say(gw, {"cues": [" hot weather ", "ice cream", "hot weather"]})
        self.assertEqual(reply.status, 200)
        self.assertEqual(store.received[0][0]["cues"], ["hot weather", "ice cream"])
        record = store.record(store.refs()[0][0])
        self.assertEqual(record["cues"], ["hot weather", "ice cream"])

    def test_a_message_without_cues_reaches_the_store_without_the_key(self):
        store = CueStore()
        gw = self.setup_store(store)
        self.assertEqual(self.say(gw, {}).status, 200)
        self.assertNotIn("cues", store.received[0][0])
        self.assertNotIn("cues", store.record(store.refs()[0][0]))

    def test_a_store_without_stores_cues_gets_none_and_the_write_goes_on(self):
        store = NoCueStore()
        gw = self.setup_store(store)
        reply = self.say(gw, {"cues": ["hot weather"]})
        self.assertEqual(reply.status, 200)
        self.assertEqual(reply.body["status"], "ok")
        self.assertNotIn("cues", store.received[0][0])
        self.assertNotIn("cues", store.record(store.refs()[0][0]))

    def test_a_refused_cue_is_refused_even_for_a_store_that_would_drop_it(self):
        gw = self.setup_store(NoCueStore())
        self.assertEqual(self.say(gw, {"cues": []}).body["code"], "bad_cues")

    def test_the_redact_guard_cleans_a_cue_like_content(self):
        store = CueStore()
        gw = self.setup_store(store)
        reply = self.say(gw, {"cues": ["token=abcdef123456 hot", "ice cream"]})
        self.assertEqual(reply.status, 200)
        self.assertEqual(store.received[0][0]["cues"], ["token=" + MARK + " hot", "ice cream"])


class RedactGuardTests(unittest.TestCase):
    @staticmethod
    def ctx(redact):
        return mock.Mock(redact=redact)

    def test_cues_are_cleaned_and_the_rest_of_the_message_is_carried_over(self):
        message = {"role": "user", "content": "tea", "speaker": "mia", "fields": {"audience": "public"},
                   "cues": ["a", "b"]}
        out = RedactGuard().before([message], self.ctx(lambda text: text.upper()))
        self.assertEqual(out, [{"role": "user", "content": "TEA", "speaker": "MIA", "fields": {"audience": "public"},
                                "cues": ["A", "B"]}])

    def test_a_cue_that_is_empty_after_cleaning_is_dropped(self):
        redact = lambda text: "" if text == "drop me" else (" " if text == "blank" else text)  # noqa: E731
        message = {"role": "user", "content": "tea", "cues": ["a", "drop me", "blank", "b"]}
        out = RedactGuard().before([message], self.ctx(redact))
        self.assertEqual(out[0]["cues"], ["a", "b"])

    def test_a_message_whose_cues_are_all_dropped_has_none(self):
        message = {"role": "user", "content": "tea", "cues": ["x", "y"]}
        out = RedactGuard().before([message], self.ctx(lambda text: "" if text in "xy" else text))
        self.assertNotIn("cues", out[0])
        self.assertEqual(out[0]["content"], "tea")

    def test_a_message_without_cues_gets_no_key_and_is_not_changed_in_place(self):
        message = {"role": "user", "content": "tea", "cues": ["x"]}
        plain = {"role": "user", "content": "tea"}
        out = RedactGuard().before([plain, message], self.ctx(lambda text: text + "!"))
        self.assertEqual(out[0], {"role": "user", "content": "tea!"})
        self.assertEqual(message, {"role": "user", "content": "tea", "cues": ["x"]})


class RequestFieldsTests(unittest.TestCase):
    POLICY = ClientPolicy("o", write="s")

    def go(self, messages, **options):
        return request_fields(messages, level="owner", policy=self.POLICY, context={}, **options)

    def test_cues_stay_for_a_store_that_keeps_them_and_go_for_one_that_does_not(self):
        given = [{"role": "user", "content": "x", "cues": ["a"], "kind": "event"}]
        for keeps in (True, False):
            kept = self.go(given, keeps=keeps, keeps_cues=True)
            self.assertEqual(kept[0]["cues"], ["a"])
            dropped = self.go(given, keeps=keeps, keeps_cues=False)
            self.assertNotIn("cues", dropped[0])
        self.assertNotIn("cues", self.go(given, keeps=True)[0])  # the default: a store without cues

    def test_a_message_without_cues_is_unchanged(self):
        out = self.go([{"role": "user", "content": "x"}], keeps=False, keeps_cues=True)
        self.assertEqual(out, [{"role": "user", "content": "x"}])


class ClientTests(unittest.TestCase):
    def test_the_python_client_lets_cues_through_and_refuses_what_the_gateway_would(self):
        out = _clean_messages([{"role": "user", "content": "x", "cues": [" a ", "b", "a"]}])
        self.assertEqual(out, [{"role": "user", "content": "x", "cues": ["a", "b"]}])
        self.assertEqual(_clean_messages([{"role": "user", "content": "x", "cues": None}]),
                         [{"role": "user", "content": "x"}])
        for value in ("a", [], list("abcdefg"), [5], [""], ["x" * 61], ["a\nb"]):
            with self.subTest(value=value):
                self.assertIsNone(_clean_messages([{"role": "user", "content": "x", "cues": value}]))

    def test_the_http_client_sends_them_in_the_request_body(self):
        client = MemoryClient("http://127.0.0.1:9", "t" * 40)
        with mock.patch.object(client, "_post", return_value=({"status": "ok"}, OK)) as post:
            status = client.remember_messages([{"role": "user", "content": "x", "cues": ["hot", "summer"]}])
        self.assertEqual(status, "saved")
        self.assertEqual(post.call_args[0][1]["messages"][0]["cues"], ["hot", "summer"])

    def test_a_bad_cue_is_not_sent_by_the_http_client(self):
        client = MemoryClient("http://127.0.0.1:9", "t" * 40, logger=mock.Mock())
        with mock.patch.object(client, "_post") as post:
            status = client.remember_messages([{"role": "user", "content": "x", "cues": []}])
        self.assertEqual(status, "failed")
        post.assert_not_called()

    def test_the_embedded_api_passes_cues_to_a_store_that_keeps_them(self):
        cfg = {"stores": {"private": {"type": "inmemory"}},
               "clients": {"owner": {"recall": ["private"], "write": "private"}}}
        client = LocalClient.from_config(cfg, client="owner", env={}, log=lambda line: None, logger=mock.Mock())
        self.addCleanup(client.close)
        status = client.remember_messages([{"role": "user", "content": "the owner loves ice cream",
                                            "cues": ["it is hot", "summer"]}])
        self.assertEqual(status, "saved")
        store = client.gateway.stores["private"]
        self.assertEqual([r["cues"] for r in store.records()], [["it is hot", "summer"]])

    def test_the_embedded_api_refuses_a_bad_cue_like_the_gateway(self):
        cfg = {"stores": {"private": {"type": "inmemory"}},
               "clients": {"owner": {"recall": ["private"], "write": "private"}}}
        client = LocalClient.from_config(cfg, client="owner", env={}, log=lambda line: None, logger=mock.Mock())
        self.addCleanup(client.close)
        reply = client.gateway.remember("owner", {"messages": [dict(MSG, cues=[])]})
        self.assertEqual((reply.status, reply.body["code"]), (400, "bad_cues"))
        self.assertEqual(client.remember_messages([dict(MSG, cues=[])]), "failed")
        self.assertEqual(list(client.gateway.stores["private"].records()), [])


class ConfiguredGatewayTests(unittest.TestCase):
    def test_a_configured_gateway_with_the_default_guards_keeps_cues(self):
        cfg = {"stores": {"private": {"type": "inmemory"}},
               "clients": {"owner": {"recall": ["private"], "write": "private"}}}
        gw = config.build_gateway(cfg, env={}, log=lambda line: None)
        self.addCleanup(gw.close)
        reply = gw.remember("owner", {"messages": [dict(MSG, cues=["hot", "summer"])]})
        self.assertEqual(reply.status, 200)
        record = next(iter(gw.stores["private"].records()))
        self.assertEqual(record["cues"], ["hot", "summer"])


if __name__ == "__main__":
    unittest.main()
