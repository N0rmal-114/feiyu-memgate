"""Core memory configuration: the [standing] section, the two client keys and the start-up checks that keep
standing content for the owner in person."""
import os
import tempfile
import unittest
from pathlib import Path

from feiyu_memgate import config
from feiyu_memgate.errors import ConfigError
from feiyu_memgate.gateway.app import Gateway
from feiyu_memgate.model import ClientPolicy
from feiyu_memgate.standing import Standing

TOKEN = "tok-owner-fake-".ljust(40, "0")
ENV = {"TOKEN_OWNER": TOKEN}
PEOPLE = {"amy": {"owner": True, "accounts": ["qq:10001"]}, "bob": {"accounts": ["qq:10002"]}}


class StandingConfigTest(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.dir = Path(self._dir.name)
        self.gateways = []

    def cfg(self, standing=True, client=None, identity=True, stores=None, **extra):
        owner = {"token_env": "TOKEN_OWNER", "recall": ["private"], "write": "private", "platforms": ["qq"],
                 "standing": True}
        owner.update(client or {})
        cfg = {"stores": stores or {"private": {"type": "sqlite", "path": str(self.dir / "private.db")}},
               "clients": {"owner": owner}}
        if identity:
            cfg["identity"] = {"type": "table", "people": PEOPLE, "hash_key_env": "ID_KEY"}
        if standing is True:
            standing = {"state": str(self.dir / "standing.db")}
        if standing is not False:
            cfg["standing"] = standing
        cfg.update(extra)
        return cfg

    def build(self, cfg, env=None, **kw):
        gateway = config.build_gateway(cfg, env=dict(ENV, ID_KEY="identity-key-".ljust(40, "k")) if env is None
                                       else env, log=lambda line: None, **kw)
        self.addCleanup(gateway.close)
        return gateway

    def refuses(self, text, cfg, **kw):
        with self.assertRaises(ConfigError) as caught:
            config.build_gateway(cfg, env=dict(ENV, ID_KEY="identity-key-".ljust(40, "k")),
                                 log=lambda line: None, **kw)
        self.assertIn(text, str(caught.exception))

    # ------------------------------------------------------------ the section

    def test_a_section_builds_a_standing_object_and_the_gateway_keeps_it(self):
        gateway = self.build(self.cfg())
        self.assertIsInstance(gateway.standing, Standing)
        self.assertEqual((gateway.standing.budget, gateway.standing.item_max, gateway.standing.utc_offset_hours),
                         (800, 120, 0))

    def test_the_optional_keys_are_read(self):
        gateway = self.build(self.cfg(standing={"state": str(self.dir / "s.db"), "budget_chars": 500,
                                                "item_max_chars": 60, "utc_offset_hours": 8}))
        self.assertEqual((gateway.standing.budget, gateway.standing.item_max, gateway.standing.utc_offset_hours),
                         (500, 60, 8))

    def test_a_fractional_offset_is_allowed(self):
        gateway = self.build(self.cfg(standing={"state": str(self.dir / "s.db"), "utc_offset_hours": 5.5}))
        self.assertEqual(gateway.standing.utc_offset_hours, 5.5)

    def test_no_section_means_standing_is_none(self):
        gateway = self.build(self.cfg(standing=False, client={"standing": False}))
        self.assertIsNone(gateway.standing)

    def test_the_state_file_is_created(self):
        self.build(self.cfg())
        self.assertTrue((self.dir / "standing.db").exists())

    def test_the_clock_of_the_build_is_the_clock_of_the_service(self):
        gateway = self.build(self.cfg(), wall=lambda: 1_000_000.0)
        self.assertEqual(gateway.standing.today(), "1970-01-12")

    def test_an_unknown_key_is_refused(self):
        self.refuses("standing: unknown setting colour",
                     self.cfg(standing={"state": str(self.dir / "s.db"), "colour": "red"}))

    def test_state_is_required_and_a_path(self):
        for section in ({}, {"state": ""}, {"state": 5}, {"state": ["x"]}):
            with self.subTest(section=section):
                self.refuses("standing.state must be a file path", self.cfg(standing=section))

    def test_the_ranges(self):
        state = str(self.dir / "s.db")
        cases = [("budget_chars", 99), ("budget_chars", 4001), ("item_max_chars", 9), ("item_max_chars", 1001),
                 ("utc_offset_hours", -12.5), ("utc_offset_hours", 14.5)]
        for key, value in cases:
            with self.subTest(key=key, value=value):
                self.refuses("standing.%s is out of range" % key, self.cfg(standing={"state": state, key: value}))

    def test_the_range_edges_are_allowed(self):
        state = str(self.dir / "s.db")
        for key, value in (("budget_chars", 100), ("budget_chars", 4000), ("item_max_chars", 10),
                           ("item_max_chars", 1000), ("utc_offset_hours", -12), ("utc_offset_hours", 14)):
            with self.subTest(key=key, value=value):
                self.build(self.cfg(standing={"state": state, key: value}))

    def test_wrong_types_are_refused(self):
        state = str(self.dir / "s.db")
        for key, value in (("budget_chars", "800"), ("budget_chars", True), ("budget_chars", 800.5),
                           ("item_max_chars", 12.5), ("utc_offset_hours", "8"), ("utc_offset_hours", True)):
            with self.subTest(key=key, value=value):
                with self.assertRaises(ConfigError) as caught:
                    config.build_gateway(self.cfg(standing={"state": state, key: value}),
                                         env=dict(ENV, ID_KEY="identity-key-".ljust(40, "k")), log=lambda line: None)
                self.assertIn("standing.%s" % key, str(caught.exception))

    def test_the_rule_is_none_by_default_and_identity_can_be_asked_for(self):
        self.assertEqual(self.build(self.cfg()).standing.rule, "none")
        for value in ("none", "identity"):
            with self.subTest(rule=value):
                gateway = self.build(self.cfg(standing={"state": str(self.dir / "s.db"), "rule": value}))
                self.assertEqual(gateway.standing.rule, value)

    def test_any_other_rule_is_refused(self):
        for value in ("", "all", "Identity", "NONE", 1, True, None, ["identity"]):
            with self.subTest(rule=value):
                self.refuses('standing.rule must be "none" or "identity"',
                             self.cfg(standing={"state": str(self.dir / "s.db"), "rule": value}))

    def test_the_section_must_be_a_table(self):
        self.refuses("[standing] must be a table", self.cfg(standing="standing.db"))

    def test_a_state_file_that_cannot_be_opened_is_a_config_error_naming_no_path(self):
        cfg = self.cfg(standing={"state": str(self.dir / "no" / "such" / "folder" / "s.db")})
        with self.assertRaises(ConfigError) as caught:
            config.build_gateway(cfg, env=dict(ENV, ID_KEY="identity-key-".ljust(40, "k")), log=lambda line: None)
        self.assertIn("standing: cannot open the state file", str(caught.exception))
        self.assertNotIn("folder", str(caught.exception))

    # ------------------------------------------------------------ client keys

    def test_the_client_keys_are_read(self):
        policy = config.client_policy("c", {"standing": True, "standing_edit": True})
        self.assertEqual((policy.standing, policy.standing_edit), (True, True))
        policy = config.client_policy("c", {})
        self.assertEqual((policy.standing, policy.standing_edit), (False, False))

    def test_the_keys_must_be_booleans(self):
        for key in ("standing", "standing_edit"):
            with self.subTest(key=key):
                with self.assertRaises(ConfigError) as caught:
                    config.client_policy("c", {key: "yes"})
                self.assertIn("clients.c.%s must be bool" % key, str(caught.exception))

    def test_client_policy_defaults(self):
        policy = ClientPolicy(name="c")
        self.assertEqual((policy.standing, policy.standing_edit), (False, False))

    # ------------------------------------------------------------ start-up checks

    def test_standing_needs_an_owner_level_client(self):
        for audience in ("group", "public"):
            with self.subTest(audience=audience):
                self.refuses("clients.owner.standing is for owner-level clients",
                             self.cfg(client={"audience": audience, "public": True, "recall": []}))

    def test_standing_needs_the_section(self):
        self.refuses("clients.owner.standing needs a [standing] section", self.cfg(standing=False))

    def test_standing_needs_an_identity_table(self):
        self.refuses("clients.owner.standing needs an [identity] section", self.cfg(identity=False, client={
            "platforms": []}))

    def test_standing_needs_platforms(self):
        self.refuses("clients.owner.standing needs platforms", self.cfg(client={"platforms": []}))

    def test_standing_edit_needs_standing(self):
        self.refuses("clients.owner.standing_edit needs standing = true",
                     self.cfg(client={"standing": False, "standing_edit": True}))

    def test_standing_edit_with_standing_is_fine(self):
        gateway = self.build(self.cfg(client={"standing_edit": True}))
        self.assertTrue(gateway.clients["owner"].standing_edit)

    def test_a_client_without_the_keys_needs_none_of_it(self):
        gateway = self.build(self.cfg(client={"standing": False, "platforms": []}, identity=False, standing=False))
        self.assertIsNone(gateway.standing)

    def test_a_section_without_a_client_that_uses_it_is_allowed(self):
        gateway = self.build(self.cfg(client={"standing": False}))
        self.assertIsNotNone(gateway.standing)

    def test_the_gateway_constructor_checks_too(self):
        policy = ClientPolicy(name="c", recall=("s",), standing=True, platforms=("qq",))
        from feiyu_memgate.backends.inmemory import InMemoryBackend
        with self.assertRaises(ConfigError):
            Gateway({"s": InMemoryBackend()}, {"c": policy}, {"c": TOKEN}, log=lambda line: None)

    def test_the_gateway_closes_the_standing_object_with_itself(self):
        gateway = config.build_gateway(self.cfg(), env=dict(ENV, ID_KEY="identity-key-".ljust(40, "k")),
                                       log=lambda line: None)
        closed = []
        original = gateway.standing.close
        gateway.standing.close = lambda: (closed.append(1), original())
        gateway.close()
        gateway.close()
        self.assertEqual(closed, [1])

    def test_a_failed_build_leaves_the_state_file_closed(self):
        cfg = self.cfg(client={"platforms": []})
        with self.assertRaises(ConfigError):
            config.build_gateway(cfg, env=dict(ENV, ID_KEY="identity-key-".ljust(40, "k")), log=lambda line: None)
        os.remove(self.dir / "standing.db")  # a file still open would refuse on Windows


if __name__ == "__main__":
    unittest.main()
