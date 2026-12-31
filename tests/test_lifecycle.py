import os
import subprocess
import sys
import unittest
from unittest.mock import patch

from jarvis.lifecycle import _is_app, _module


class LifecycleTests(unittest.TestCase):
    def test_only_project_entry_points_match(self):
        self.assertTrue(_is_app(["python.exe", "-m", "jarvis"]))
        self.assertTrue(_is_app(["python.exe", "-m", "jarvis.lifecycle", "supervise", "--no-voice"]))
        self.assertFalse(_is_app(["python.exe", "-m", "jarvis.lifecycle", "status"]))
        self.assertFalse(_is_app(["python.exe", "-m", "other"]))

    def test_module_detection(self):
        self.assertEqual(_module(["python", "-c", "pass"]), ("", []))

    def test_status_does_not_stop_processes(self):
        from jarvis.lifecycle import stop_all
        with patch("jarvis.lifecycle.find_apps", return_value=[]), patch("jarvis.lifecycle.psutil.wait_procs") as wait:
            self.assertTrue(stop_all(dry_run=True))
            wait.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Windows job objects")
    def test_job_closes_only_its_test_child(self):
        from jarvis.windows_job import WindowsJob
        job = WindowsJob()
        try:
            child = job.spawn([sys.executable, "-c", "import time; time.sleep(30)"],
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL,
                              creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertIsNone(child.poll())
        finally:
            job.close()
        child.wait(timeout=5)
