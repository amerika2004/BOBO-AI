"""Tests for repeated successful workflow consolidation."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from jarvis.memory import MemoryStore
from jarvis.memory.cognitive import CognitiveMemory
from jarvis.memory.strategy_consolidation import consolidate_repeated_strategies


class RepeatedStrategyConsolidationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "memory.sqlite3"
        self.store = MemoryStore(self.path, owner_id="alice")
        self.memory = CognitiveMemory(self.path, owner_id="alice")

    @staticmethod
    def _task(task_id, project="project-a"):
        return SimpleNamespace(
            id=task_id,
            status="completed",
            completed_at=f"2027-01-0{task_id}T12:00:00+00:00",
            project=project,
        )

    @staticmethod
    def _steps():
        return [
            {"position": 1, "status": "completed", "instruction": " Inspect repository "},
            {"position": 2, "status": "completed", "instruction": "Run tests"},
        ]

    def test_requires_multiple_distinct_completed_tasks(self):
        self.store.iter_tasks = lambda: [self._task(1), self._task(2)]
        with patch(
            "jarvis.memory.strategy_consolidation.task_execution.get_steps",
            return_value=self._steps(),
        ):
            self.assertEqual(
                consolidate_repeated_strategies(self.store, self.memory), 0
            )
        self.assertEqual(self.memory.list_candidates(), [])

    def test_repeated_workflow_is_staged_once_and_never_promoted(self):
        self.store.iter_tasks = lambda: [
            self._task(1), self._task(2), self._task(3)
        ]
        with patch(
            "jarvis.memory.strategy_consolidation.task_execution.get_steps",
            return_value=self._steps(),
        ):
            created = consolidate_repeated_strategies(self.store, self.memory)
            repeated = consolidate_repeated_strategies(self.store, self.memory)

        self.assertEqual(created, 1)
        self.assertEqual(repeated, 0)
        candidates = self.memory.list_candidates()
        self.assertEqual(len(candidates), 1)
        candidate = candidates[0]
        self.assertEqual(candidate["kind"], "procedure")
        self.assertEqual(candidate["state"], "draft")
        self.assertEqual(candidate["project"], "project-a")
        self.assertEqual(json.loads(candidate["provenance_json"])["independent_task_count"], 3)
        self.assertEqual(
            candidate["content"], "1. Inspect repository\n2. Run tests"
        )

    def test_project_scopes_do_not_merge_evidence(self):
        self.store.iter_tasks = lambda: [
            self._task(1, "project-a"),
            self._task(2, "project-a"),
            self._task(3, "project-b"),
        ]
        with patch(
            "jarvis.memory.strategy_consolidation.task_execution.get_steps",
            return_value=self._steps(),
        ):
            self.assertEqual(
                consolidate_repeated_strategies(self.store, self.memory), 0
            )
        self.assertEqual(self.memory.list_candidates(), [])

    def test_new_evidence_creates_a_new_immutable_snapshot(self):
        tasks = [self._task(1), self._task(2), self._task(3)]
        self.store.iter_tasks = lambda: tasks
        with patch(
            "jarvis.memory.strategy_consolidation.task_execution.get_steps",
            return_value=self._steps(),
        ):
            self.assertEqual(
                consolidate_repeated_strategies(self.store, self.memory), 1
            )
            tasks.append(self._task(4))
            self.assertEqual(
                consolidate_repeated_strategies(self.store, self.memory), 1
            )
        candidates = self.memory.list_candidates(limit=10)
        self.assertEqual(len(candidates), 2)
        self.assertTrue(all(item["state"] == "draft" for item in candidates))

    def test_rejects_invalid_argument_types(self):
        with self.assertRaises(TypeError):
            consolidate_repeated_strategies(
                self.store, self.memory, minimum_tasks="3"
            )
        with self.assertRaises(TypeError):
            consolidate_repeated_strategies(
                self.store, self.memory, task_limit=3.5
            )

    def test_rejects_unsafe_bounds(self):
        with self.assertRaises(ValueError):
            consolidate_repeated_strategies(
                self.store, self.memory, minimum_tasks=1
            )
        with self.assertRaises(ValueError):
            consolidate_repeated_strategies(
                self.store, self.memory, task_limit=5001
            )


if __name__ == "__main__":
    unittest.main()
