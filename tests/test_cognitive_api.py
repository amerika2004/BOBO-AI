import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import Mock

from jarvis.api import make_handler
from jarvis.config import Settings
from jarvis.memory import MemoryStore
from jarvis.memory.cognitive import CognitiveMemory


class CognitiveMemoryApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.database = Path(self.temp.name) / "boboai.sqlite3"
        memory = MemoryStore(self.database)
        settings = Settings.from_env()
        client = Mock()
        client.settings = settings
        handler = make_handler(settings, client=client, memory=memory)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"
        self.addCleanup(self.stop_server)

    def stop_server(self):
        self.server.shutdown()
        self.thread.join(timeout=2)
        self.server.server_close()

    def register(self, name):
        payload = json.dumps({
            "name": name, "birth_date": "1990-01-01", "pin": "1234",
        }).encode("utf-8")
        request = Request(
            self.base_url + "/auth/register",
            data=payload,
            headers={"Content-Type": "application/json"},
        )
        with urlopen(request, timeout=5) as response:
            data = json.loads(response.read().decode("utf-8"))
            cookie = response.headers["Set-Cookie"].split(";", 1)[0]
        return data["user"], cookie

    def get_json(self, path, cookie):
        request = Request(self.base_url + path, headers={"Cookie": cookie})
        with urlopen(request, timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))

    def test_candidate_link_endpoint_is_owner_scoped_and_read_only(self):
        alice, alice_cookie = self.register("GraphAlice")
        bob, bob_cookie = self.register("GraphBob")
        alice_memory = CognitiveMemory(self.database, owner_id=alice["id"])
        alice_memory.create_candidate(
            "alice-left", kind="semantic_fact", title="Left fact",
            content="Alice's left fact", provenance={"source": "test"},
        )
        alice_memory.create_candidate(
            "alice-right", kind="semantic_fact", title="Right fact",
            content="Alice's right fact", provenance={"source": "test"},
        )
        alice_memory.link_candidates("alice-left", "alice-right", relation="supports")

        bob_memory = CognitiveMemory(self.database, owner_id=bob["id"])
        bob_memory.create_candidate(
            "bob-private", kind="semantic_fact", title="Private fact",
            content="Bob's private fact", provenance={"source": "test"},
        )

        result = self.get_json(
            "/cognitive-memory/candidate-links?candidate_id=alice-left", alice_cookie
        )
        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(result["items"][0]["target_id"], "alice-right")
        self.assertEqual(result["items"][0]["relation"], "supports")

        request = Request(
            self.base_url + "/cognitive-memory/candidate-links?candidate_id=bob-private",
            headers={"Cookie": alice_cookie},
        )
        with self.assertRaises(HTTPError) as caught:
            urlopen(request, timeout=5)
        self.assertEqual(caught.exception.code, 400)
        self.assertIn("candidate not found", caught.exception.read().decode("utf-8"))

        # A read-only graph request against an owner with no cognitive schema
        # must not create tables or fail with a SQLite missing-table error.
        empty_owner, empty_cookie = self.register("GraphEmpty")
        empty = self.get_json(
            "/cognitive-memory/candidate-links?candidate_id=not-created", empty_cookie
        )
        self.assertEqual(empty["items"], [])
        self.assertEqual(
            CognitiveMemory(self.database, owner_id=empty_owner["id"], initialize=False)
            .list_candidate_links("not-created"),
            [],
        )


if __name__ == "__main__":
    unittest.main()
