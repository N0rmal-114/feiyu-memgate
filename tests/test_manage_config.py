"""The client setting `manage`: who may open the management routes, and the start-up checks that keep it to an
owner-level client of a gateway that can tell who the owner is."""
import tempfile
import unittest
from pathlib import Path

from feiyu_memgate import config
from feiyu_memgate.backends.inmemory import InMemoryBackend
from feiyu_memgate.errors import ConfigError
from feiyu_memgate.gateway.app import Gateway
from feiyu_memgate.identity import TableIdentity
from feiyu_memgate.model import ClientPolicy

TOKEN = "tok-owner-fake-".ljust(40, "0")
KEY = "identity-key-".ljust(40, "k")
PEOPLE = {"amy": {"owner": True, "accounts": ["qq:10001"]}, "bob": {"accounts": ["qq:10002"]}}


class ManageConfigTest(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.dir = Path(self._dir.name)

    def cfg(self, client=None, identity=True, **extra):
        owner = {"token_env": "TOKEN_OWNER", "recall": ["private"], "write": "private", "platforms": ["qq"],
                 "manage": True}
        owner.update(client or {})
        cfg = {"stores": {"private": {"type": "sqlite", "path": str(self.dir / "private.db")}},
               "clients": {"owner": owner}}
        if identity:
            cfg["identity"] = {"type": "table", "people": PEOPLE, "hash_key_env": "ID_KEY"}
        cfg.update(extra)
        return cfg

    def build(self, cfg):
        gateway = config.build_gateway(cfg, env={"TOKEN_OWNER": TOKEN, "ID_KEY": KEY}, log=lambda line: None)
        self.addCleanup(gateway.close)
        return gateway

    def refuses(self, text, cfg):
        with self.assertRaises(ConfigError) as caught:
            config.build_gateway(cfg, env={"TOKEN_OWNER": TOKEN, "ID_KEY": KEY}, log=lambda line: None)
        self.assertIn(text, str(caught.exception))

    def test_manage_is_off_by_default(self):
        self.assertIs(ClientPolicy("c").manage, False)
        gateway = self.build(self.cfg(client={"manage": False}))
        self.assertIs(gateway.clients["owner"].manage, False)
        client = self.cfg()
        del client["clients"]["owner"]["manage"]
        self.assertIs(self.build(client).clients["owner"].manage, False)

    def test_the_setting_is_read(self):
        self.assertIs(self.build(self.cfg()).clients["owner"].manage, True)

    def test_it_must_be_true_or_false(self):
        for value in ("yes", 1, ["x"]):
            with self.subTest(value=value):
                self.refuses("clients.owner.manage must be bool", self.cfg(client={"manage": value}))

    def test_it_is_for_owner_level_clients_only(self):
        for audience in ("group", "public"):
            with self.subTest(audience=audience):
                self.refuses("clients.owner.manage is for owner-level clients",
                             self.cfg(client={"audience": audience, "public": True, "recall": [], "write": None}))

    def test_it_needs_an_identity_table(self):
        self.refuses("clients.owner.manage needs an [identity] section", self.cfg(identity=False, client={
            "platforms": []}))

    def test_it_needs_platforms(self):
        self.refuses("clients.owner.manage needs platforms", self.cfg(client={"platforms": []}))

    def test_it_does_not_need_a_standing_section(self):
        gateway = self.build(self.cfg())
        self.assertIsNone(gateway.standing)

    def test_a_gateway_built_in_code_gets_the_same_checks(self):
        identity = TableIdentity(people=PEOPLE, hash_key=KEY)
        stores = {"s": InMemoryBackend()}
        for kw, text in (({"identity": None}, "needs an [identity] section"),
                         ({"identity": identity, "policy": {"platforms": ()}}, "needs platforms"),
                         ({"identity": identity, "policy": {"audience": "group", "public": True, "recall": ()}},
                          "is for owner-level clients")):
            with self.subTest(text=text):
                policy = ClientPolicy("o", manage=True, **dict({"platforms": ("qq",), "recall": ("s",)},
                                                               **kw.get("policy", {})))
                with self.assertRaises(ConfigError) as caught:
                    Gateway(stores, {"o": policy}, {"o": TOKEN}, identity=kw["identity"], log=lambda line: None)
                self.assertIn(text, str(caught.exception))

    def test_admit_manage_needs_the_setting_and_nothing_else(self):
        identity = TableIdentity(people=PEOPLE, hash_key=KEY)
        clients = {"yes": ClientPolicy("yes", manage=True, platforms=("qq",)),
                   "no": ClientPolicy("no", recall=("s",), standing=False, platforms=("qq",))}
        gw = Gateway({"s": InMemoryBackend()}, clients, {"yes": TOKEN, "no": TOKEN + "x"}, identity=identity,
                     log=lambda line: None)
        self.addCleanup(gw.close)
        self.assertIsNone(gw.admit("yes", "manage"))  # no right to recall is needed
        refused = gw.admit("no", "manage")
        self.assertEqual((refused.status, refused.body["code"]), (403, "forbidden"))
        self.assertIsNone(gw.admit("no", "recall"))  # the other actions are as they were
        refused = gw.admit("yes", "recall")
        self.assertEqual((refused.status, refused.body["code"]), (403, "forbidden"))


if __name__ == "__main__":
    unittest.main()
