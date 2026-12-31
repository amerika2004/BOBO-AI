import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from jarvis.tools import GitTools, WindowsTools


@unittest.skipUnless(shutil.which("git"), "Git is not installed")
class GitToolsTests(unittest.TestCase):
    def test_status_and_staged_diff_are_read_only_and_root_scoped(self):
        with tempfile.TemporaryDirectory() as root_dir, tempfile.TemporaryDirectory() as outside_dir:
            root = Path(root_dir)
            repo = root / "sample"
            repo.mkdir()
            subprocess.run([shutil.which("git"), "init", "-q", str(repo)], check=True, shell=False)
            source = repo / "app.py"
            source.write_text("print('jarvis')\n", encoding="utf-8")
            tools = GitTools(WindowsTools([root]))

            status = tools.status(str(repo))
            self.assertEqual(status["repository"], str(repo.resolve()))
            self.assertIn("app.py", status["status"])
            self.assertEqual(tools.recent_commits(str(repo))["commits"], [])
            subprocess.run(
                [shutil.which("git"), "-C", str(repo), "add", "--", "app.py"],
                check=True,
                shell=False,
            )
            diff = tools.diff(str(repo), staged=True)
            self.assertIn("print('jarvis')", diff["diff"])
            with self.assertRaises(ValueError):
                tools.status(outside_dir)


if __name__ == "__main__":
    unittest.main()
