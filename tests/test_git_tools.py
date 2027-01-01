import hashlib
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
            executable = shutil.which("git")
            subprocess.run(
                [executable, "-C", str(repo), "add", "--", "app.py"],
                check=True,
                shell=False,
            )
            subprocess.run(
                [executable, "-C", str(repo), "-c", "user.name=BoboAI",
                 "-c", "user.email=boboai@example.invalid", "commit", "-m", "initial"],
                check=True,
                shell=False,
            )
            source.write_bytes(b"print('boboai')\n")
            subprocess.run(
                [executable, "-C", str(repo), "add", "--", "app.py"],
                check=True,
                shell=False,
            )
            diff = tools.diff(str(repo), staged=True)
            self.assertIn("print('boboai')", diff["diff"])
            self.assertEqual(diff["head_sha"], subprocess.run(
                [executable, "-C", str(repo), "rev-parse", "HEAD"],
                check=True, capture_output=True, text=True, shell=False,
            ).stdout.strip())
            self.assertEqual(
                diff["file_hashes"]["app.py"],
                hashlib.sha256(b"print('boboai')\n").hexdigest(),
            )
            source.write_bytes(b"print('unstaged')\n")
            unstaged = tools.diff(str(repo))
            self.assertIn("print('unstaged')", unstaged["diff"])
            self.assertEqual(
                unstaged["file_hashes"]["app.py"],
                hashlib.sha256(b"print('unstaged')\n").hexdigest(),
            )
            new_file = repo / "new_module.py"
            new_file.write_bytes(b"print('untracked')\n")
            combined = tools.diff(str(repo))
            self.assertIn("new file mode 100644", combined["diff"])
            self.assertIn("print('untracked')", combined["diff"])
            self.assertEqual(combined["untracked_files"], ["new_module.py"])
            self.assertEqual(
                combined["file_hashes"]["new_module.py"],
                hashlib.sha256(b"print('untracked')\n").hexdigest(),
            )
            staged_only = tools.diff(str(repo), staged=True)
            self.assertNotIn("print('untracked')", staged_only["diff"])
            binary_file = repo / "asset.bin"
            binary_file.write_bytes(b"\x00\xff")
            binary_diff = tools.diff(str(repo))
            self.assertTrue(binary_diff["truncated"])
            self.assertIn("Binary untracked file omitted", binary_diff["diff"])
            with self.assertRaises(ValueError):
                tools.status(outside_dir)


if __name__ == "__main__":
    unittest.main()
