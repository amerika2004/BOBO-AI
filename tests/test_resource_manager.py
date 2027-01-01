import threading
import time
import unittest

from jarvis.resource_manager import ResourceManager


class ResourceManagerTests(unittest.TestCase):
    def test_inference_slot_serializes_model_calls(self):
        manager = ResourceManager()
        active = 0
        peak = 0
        guard = threading.Lock()
        start = threading.Barrier(3)

        def worker():
            nonlocal active, peak
            start.wait()
            with manager.inference_slot(timeout=2):
                with guard:
                    active += 1
                    peak = max(peak, active)
                time.sleep(0.03)
                with guard:
                    active -= 1

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        start.wait()
        for thread in threads:
            thread.join(timeout=2)
            self.assertFalse(thread.is_alive())

        self.assertEqual(peak, 1)
        self.assertEqual(manager.status()["inference_active"], False)
        self.assertEqual(manager.status()["inference_waiting"], 0)

    def test_inference_slot_timeout_does_not_leave_waiter_queued(self):
        manager = ResourceManager()
        with manager.inference_slot():
            with self.assertRaises(TimeoutError):
                with manager.inference_slot(timeout=0.01):
                    self.fail("A second inference must not enter the active slot")
        self.assertEqual(manager.status()["inference_waiting"], 0)

    def test_snapshot_reports_best_effort_resource_fields(self):
        manager = ResourceManager()
        snapshot = manager.snapshot()
        self.assertGreater(snapshot["memory_total_bytes"], 0)
        self.assertIn("cpu_percent", snapshot)
        self.assertIn("gpu_memory_total_mb", snapshot)
        self.assertEqual(snapshot["max_concurrent_inference"], 1)


if __name__ == "__main__":
    unittest.main()
