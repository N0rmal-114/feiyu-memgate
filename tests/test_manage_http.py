"""The first three management routes over HTTP: the route table, the token, the permission and what the access log holds."""
import http.client
import json
import threading
import unittest

from feiyu_memgate.backends.inmemory import InMemoryBackend
from feiyu_memgate.gateway import server as gateway_server
from feiyu_memgate.gateway.app import Gateway
from feiyu_memgate.identity import TableIdentity
from feiyu_memgate.model import ClientPolicy

KEY = "identity-key-for-tests-".ljust(40, "k")
OWNER, BOB = "qq:10001", "qq:10002"
PEOPLE = {"amy": {"owner": True, "accounts": [OWNER]}, "bob": {"accounts": [BOB]}}
TOKEN = "tok-manage-http-owner-".ljust(40, "0")
OTHER_TOKEN = "tok-manage-http-other-".ljust(40, "0")
PATHS = ("/v1/memories/list", "/v1/memories/get", "/v1/memories/cues")
SECRET_TEXT = "SECRET-TEXT the owner keeps bees"
SECRET_CUE = "secret cue about honey"


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.lines = []
        store = InMemoryBackend()
        store.put(SECRET_TEXT, ref="m1", date="2026-01-01", cues=[SECRET_CUE])
        clients = {"owner": ClientPolicy("owner", recall=("main",), platforms=("qq",), manage=True),
                   "plain": ClientPolicy("plain", recall=("main",), platforms=("qq",))}
        self.gw = Gateway({"main": store}, clients, {"owner": TOKEN, "plain": OTHER_TOKEN},
                          identity=TableIdentity(people=PEOPLE, hash_key=KEY), log=self.lines.append)
        self.server = gateway_server.make_server(self.gw, "127.0.0.1", 0)
        thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()

        def stop():
            self.server.shutdown()
            self.server.server_close()
            thread.join(5)

        self.addCleanup(stop)
        self.port = self.server.server_address[1]

    def send(self, method, path, body=None, token=TOKEN):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            headers = {"Authorization": "Bearer " + token} if token is not None else {}
            conn.request(method, path, body=None if body is None else json.dumps(body).encode(), headers=headers)
            response = conn.getresponse()
            return response.status, json.loads(response.read().decode("utf-8"))
        finally:
            conn.close()

    def test_the_routes_are_in_the_table(self):
        for path in PATHS:
            self.assertEqual(gateway_server.ROUTES[("POST", path)], "manage")
            self.assertIn(path, gateway_server.ROUTE_PATHS)
        self.assertEqual(len(gateway_server.ROUTE_PATHS), 11)  # the owner's routes are four since /replaced

    def test_the_owner_lists_gets_and_sets_cues(self):
        status, body = self.send("POST", "/v1/memories/list", {"speaker": OWNER})
        self.assertEqual(status, 200)
        self.assertEqual([m["id"] for m in body["memories"]], ["m1"])
        status, body = self.send("POST", "/v1/memories/get", {"speaker": OWNER, "source": "main", "id": "m1"})
        self.assertEqual((status, body["memory"]["text"]), (200, SECRET_TEXT))
        status, body = self.send("POST", "/v1/memories/cues",
                                 {"speaker": OWNER, "source": "main", "id": "m1", "cues": ["new cue"]})
        self.assertEqual((status, body), (200, {"status": "ok", "cues": ["new cue"]}))
        status, body = self.send("POST", "/v1/memories/get", {"speaker": OWNER, "source": "main", "id": "m1"})
        self.assertEqual(body["memory"]["cues"], ["new cue"])

    def test_a_token_is_needed(self):
        for path in PATHS:
            with self.subTest(path=path):
                self.assertEqual(self.send("POST", path, {"speaker": OWNER}, token=None)[0], 401)
                self.assertEqual(self.send("POST", path, {"speaker": OWNER}, token="wrong")[0], 401)

    def test_a_client_without_manage_is_forbidden_before_its_body_is_read(self):
        for path in PATHS:
            with self.subTest(path=path):
                status, body = self.send("POST", path, {"speaker": OWNER}, token=OTHER_TOKEN)
                self.assertEqual((status, body["code"]), (403, "forbidden"))

    def test_anyone_but_the_owner_is_forbidden(self):
        for path in PATHS:
            with self.subTest(path=path):
                status, body = self.send("POST", path, {"speaker": BOB, "source": "main", "id": "m1", "cues": []})
                self.assertEqual((status, body["code"]), (403, "forbidden"))

    def test_only_post_is_allowed(self):
        for path in PATHS:
            for method in ("GET", "PUT", "DELETE"):
                with self.subTest(path=path, method=method):
                    self.assertEqual(self.send(method, path)[0], 405)

    def test_a_body_that_is_not_an_object_is_a_bad_request(self):
        for path in PATHS:
            with self.subTest(path=path):
                self.assertEqual(self.send("POST", path, ["x"])[0], 400)

    def test_the_access_log_has_the_route_the_status_the_client_and_counts_only(self):
        self.send("POST", "/v1/memories/list", {"speaker": OWNER, "query": "bees"})
        self.send("POST", "/v1/memories/get", {"speaker": OWNER, "source": "main", "id": "m1"})
        self.send("POST", "/v1/memories/cues", {"speaker": OWNER, "source": "main", "id": "m1", "cues": ["honey"]})
        log = "\n".join(self.lines)
        for path in PATHS:
            self.assertIn(path, log)
        self.assertIn("memories=1 total=1", log)
        for secret in (SECRET_TEXT, SECRET_CUE, "bees", "honey", OWNER, TOKEN, "m1"):
            self.assertNotIn(secret, log)


if __name__ == "__main__":
    unittest.main()
