import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from pathlib import Path
from urllib.request import Request, urlopen
from unittest.mock import Mock

from jarvis.accounts import AccountStore
from jarvis.api import make_handler
from jarvis.config import Settings
from jarvis.memory import MemoryStore
from jarvis import task_execution
from jarvis.task_contracts import TaskEvidence


class TaskEvidenceApiTests(unittest.TestCase):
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
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.thread.join, 2)
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"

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

    def test_evidence_and_artifact_routes_are_owner_scoped(self):
        user, cookie = self.register("Alice")
        store = MemoryStore(self.database, owner_id=user["id"])
        task = store.create_task("Research result")
        evidence = TaskEvidence.from_dict({
            "schema_version": 1,
            "task_id": task.id,
            "agent_id": "researcher",
            "kind": "url",
            "uri": "https://example.com/source",
            "title": "Source",
            "content_hash": "a" * 64,
            "step_position": 0,
        })
        task_execution.record_task_evidence(store, evidence)
        artifact = task_execution.prepare_task_artifact(
            store, task.id, "writer", 0, "Verified result",
        )
        task_execution.record_task_artifact(store, artifact)

        evidence_data = self.get_json(f"/tasks/{task.id}/evidence", cookie)
        artifact_data = self.get_json(f"/tasks/{task.id}/artifacts", cookie)
        self.assertEqual(evidence_data["items"][0]["evidence"]["uri"], evidence.uri)
        self.assertEqual(artifact_data["items"][0]["artifact"]["content_hash"], artifact.content_hash)

        _, other_cookie = self.register("Bob")
        request = Request(
            self.base_url + f"/tasks/{task.id}/evidence",
            headers={"Cookie": other_cookie},
        )
        with self.assertRaises(HTTPError) as caught:
            urlopen(request, timeout=5)
        self.assertEqual(caught.exception.code, 400)
        self.assertIn("Task not found", caught.exception.read().decode("utf-8"))


if __name__ == "__main__":
    unittest.main()
