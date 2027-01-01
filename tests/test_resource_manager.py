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

    def test_higher_priority_inference_runs_before_lower_priority_waiter(self):
        manager = ResourceManager()
        order = []
        low_started = threading.Event()
        high_started = threading.Event()

        def worker(priority, marker, started):
            started.set()
            with manager.inference_slot(priority=priority, timeout=2):
                order.append(marker)

        with manager.inference_slot(priority=100):
            low = threading.Thread(target=worker, args=(80, "background", low_started))
            low.start()
            self.assertTrue(low_started.wait(1))
            deadline = time.monotonic() + 1
            while manager.status()["inference_waiting"] != 1 and time.monotonic() < deadline:
                time.sleep(0.005)

            high = threading.Thread(target=worker, args=(10, "interactive", high_started))
            high.start()
            self.assertTrue(high_started.wait(1))
            deadline = time.monotonic() + 1
            while manager.status()["inference_waiting"] != 2 and time.monotonic() < deadline:
                time.sleep(0.005)

        low.join(timeout=2)
        high.join(timeout=2)
        self.assertFalse(low.is_alive())
        self.assertFalse(high.is_alive())
        self.assertEqual(order, ["interactive", "background"])

    def test_snapshot_reports_best_effort_resource_fields(self):
        manager = ResourceManager()
        snapshot = manager.snapshot()
        self.assertGreater(snapshot["memory_total_bytes"], 0)
        self.assertIn("cpu_percent", snapshot)
        self.assertIn("gpu_memory_total_mb", snapshot)
        self.assertEqual(snapshot["max_concurrent_inference"], 1)


if __name__ == "__main__":
    unittest.main()
