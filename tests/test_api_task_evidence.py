import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis import community, task_execution
from jarvis.api import make_handler
from jarvis.config import Settings
from jarvis.memory import MemoryStore
from jarvis.task_contracts import AgentResult, TaskEvidence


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

    def post_json(self, path, payload, cookie):
        request = Request(
            self.base_url + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Cookie": cookie, "Content-Type": "application/json"},
        )
        with urlopen(request, timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))

    def get_bytes(self, path, cookie):
        request = Request(self.base_url + path, headers={"Cookie": cookie})
        with urlopen(request, timeout=5) as response:
            return response.read(), response.headers

    def test_profile_language_preference_survives_fresh_api_reads(self):
        user, cookie = self.register("LanguageUser")
        self.assertEqual(self.get_json("/preferences", cookie)["language"], "device")
        saved = self.post_json("/preferences", {"language": "ka"}, cookie)
        self.assertEqual(saved["language"], "ka")

        # A fresh HTTP read has no browser localStorage and must restore the server value.
        self.assertEqual(self.get_json("/preferences", cookie)["language"], "ka")
        reopened = MemoryStore(self.database, owner_id=user["id"])
        self.assertEqual(community.preferences(reopened)["language"], "ka")

        _, other_cookie = self.register("OtherLanguageUser")
        self.assertEqual(self.get_json("/preferences", other_cookie)["language"], "device")

    def test_evidence_and_artifact_routes_are_owner_scoped(self):
        user, cookie = self.register("Alice")
        store = MemoryStore(self.database, owner_id=user["id"])
        task = store.create_task("Research result")
        task_execution.set_steps(store, task.id, ["research source"])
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
        result = AgentResult.from_dict({
            "schema_version": 1, "task_id": task.id, "agent_id": "researcher",
            "status": "success", "summary": "Source checked", "step_position": 0,
        })
        task_execution.record_agent_result(store, result)
        artifact = task_execution.prepare_task_artifact(
            store, task.id, "writer", 0, "Verified result",
        )
        task_execution.record_task_artifact(store, artifact)

        evidence_data = self.get_json(f"/tasks/{task.id}/evidence", cookie)
        artifact_data = self.get_json(f"/tasks/{task.id}/artifacts", cookie)
        results_data = self.get_json(f"/tasks/{task.id}/results", cookie)
        self.assertEqual(results_data["items"][0]["result"]["summary"], "Source checked")
        self.assertEqual(evidence_data["items"][0]["evidence"]["uri"], evidence.uri)
        self.assertEqual(artifact_data["items"][0]["artifact"]["content_hash"], artifact.content_hash)
        artifact_id = artifact_data["items"][0]["id"]
        downloaded, headers = self.get_bytes(
            f"/tasks/{task.id}/artifacts/{artifact_id}", cookie
        )
        self.assertEqual(downloaded, b"Verified result")
        self.assertEqual(headers.get_content_type(), "text/markdown")

        _, other_cookie = self.register("Bob")
        request = Request(
            self.base_url + f"/tasks/{task.id}/evidence",
            headers={"Cookie": other_cookie},
        )
        with self.assertRaises(HTTPError) as caught:
            urlopen(request, timeout=5)
        self.assertEqual(caught.exception.code, 400)
        self.assertIn("Task not found", caught.exception.read().decode("utf-8"))
        artifact_request = Request(
            self.base_url + f"/tasks/{task.id}/artifacts/{artifact_id}",
            headers={"Cookie": other_cookie},
        )
        with self.assertRaises(HTTPError) as artifact_caught:
            urlopen(artifact_request, timeout=5)
        self.assertEqual(artifact_caught.exception.code, 404)


if __name__ == "__main__":
    unittest.main()
