import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from jarvis.tools.windows import (
    ProcessInfo,
    WindowsToolError,
    WindowsTools,
    parse_voice_request,
)


class VoiceWindowsCommandTests(unittest.TestCase):
    def test_read_only_and_allowlisted_requests_are_recognized(self):
        cases = {
            "Покажи процессы": "processes",
            "Какое состояние компьютера?": "status",
            r"Покажи файлы в D:\myLLM": "list_directory",
            r"Прочитай файл D:\myLLM\README.md": "read_file",
            "Открой калькулятор": "open_application",
        }
        for phrase, expected in cases.items():
            with self.subTest(phrase=phrase):
                request = parse_voice_request(phrase)
                self.assertIsNotNone(request)
                self.assertEqual(request.kind, expected)

    def test_unknown_or_unsafe_requests_are_not_dispatched(self):
        for phrase in (
            "Выполни PowerShell Remove-Item C:\\data",
            "Закрой все программы",
        ):
            with self.subTest(phrase=phrase):
                self.assertIsNone(parse_voice_request(phrase))

    def test_explicit_unknown_application_open_is_sent_to_windows_lookup(self):
        request = parse_voice_request("Открой неизвестное приложение")
        self.assertIsNotNone(request)
        self.assertEqual(request.kind, "open_target")


class WindowsFileToolTests(unittest.TestCase):
    def test_read_and_list_are_limited_to_configured_roots(self):
        with tempfile.TemporaryDirectory() as root_dir, tempfile.TemporaryDirectory() as outside_dir:
            root = Path(root_dir)
            outside = Path(outside_dir) / "outside.txt"
            source = root / "note.txt"
            source.write_text("Проверенный текст", encoding="utf-8")
            outside.write_text("нельзя читать", encoding="utf-8")
            tools = WindowsTools([root])

            result = tools.read_text_file(str(source))
            entries = tools.list_directory(str(root))

            self.assertEqual(result["content"], "Проверенный текст")
            self.assertEqual([entry.name for entry in entries], ["note.txt"])
            with self.assertRaises(WindowsToolError):
                tools.read_text_file(str(outside))

    def test_large_text_file_is_rejected(self):
        with tempfile.TemporaryDirectory() as root_dir:
            root = Path(root_dir)
            large_file = root / "large.txt"
            large_file.write_bytes(b"x" * 65_537)
            tools = WindowsTools([root])
            with self.assertRaises(WindowsToolError):
                tools.read_text_file(str(large_file))

    def test_source_code_edit_is_supported_and_stale_confirmation_is_rejected(self):
        with tempfile.TemporaryDirectory() as root_dir:
            source = Path(root_dir) / "module.py"
            source.write_text("VALUE = 1\n", encoding="utf-8")
            tools = WindowsTools([root_dir])
            tools.validate_text_edit(str(source), "VALUE = 2\n")
            stat = source.stat()
            result = tools.replace_text_file(
                str(source), "VALUE = 2\n", stat.st_size, stat.st_mtime_ns
            )
            self.assertEqual(result["path"], str(source.resolve()))
            self.assertEqual(source.read_text(encoding="utf-8"), "VALUE = 2\n")

            stale_details = tools.validate_text_edit(str(source), "VALUE = 3\n")
            stale_stat = source.stat()
            source.write_text("VALUE = 9\n", encoding="utf-8")
            with self.assertRaises(WindowsToolError):
                tools.replace_text_file(
                    str(stale_details["path"]),
                    "VALUE = 3\n",
                    stale_stat.st_size,
                    stale_stat.st_mtime_ns,
                )
            self.assertEqual(source.read_text(encoding="utf-8"), "VALUE = 9\n")

    def test_new_project_source_file_is_created_without_overwriting(self):
        with tempfile.TemporaryDirectory() as root_dir:
            root = Path(root_dir)
            tools = WindowsTools([root])
            target = root / "index.html"

            preview = tools.validate_new_text_file(str(target), "<h1>Hello</h1>")
            self.assertFalse(target.exists())
            self.assertEqual(preview["new_size_bytes"], len(b"<h1>Hello</h1>"))

            result = tools.create_text_file(str(target), "<h1>Hello</h1>")
            self.assertEqual(result["path"], str(target.resolve()))
            self.assertEqual(target.read_text(encoding="utf-8"), "<h1>Hello</h1>")

            with self.assertRaises(WindowsToolError):
                tools.create_text_file(str(target), "<h1>Overwrite</h1>")
            self.assertEqual(target.read_text(encoding="utf-8"), "<h1>Hello</h1>")

    def test_new_project_file_rejects_unsupported_extension_and_outside_root(self):
        with tempfile.TemporaryDirectory() as root_dir, tempfile.TemporaryDirectory() as outside_dir:
            root = Path(root_dir)
            tools = WindowsTools([root])
            with self.assertRaises(WindowsToolError):
                tools.validate_new_text_file(str(root / "payload.exe"), "not allowed")
            with self.assertRaises(WindowsToolError):
                tools.validate_new_text_file(str(Path(outside_dir) / "index.html"), "<h1>x</h1>")

    def test_new_project_file_requires_existing_parent_and_respects_size_limit(self):
        with tempfile.TemporaryDirectory() as root_dir:
            root = Path(root_dir)
            tools = WindowsTools([root])
            with self.assertRaises(WindowsToolError):
                tools.validate_new_text_file(str(root / "missing" / "index.html"), "<h1>x</h1>")
            with self.assertRaises(WindowsToolError):
                tools.validate_new_text_file(str(root / "large.html"), "x" * 65_537)

    def test_process_listing_uses_tasklist_without_shell(self):
        result = SimpleNamespace(
            returncode=0,
            stdout=(
                '"idle.exe","1","Console","1","8 КБ"\r\n'
                '"python.exe","123","Console","1","42,000 КБ"\r\n'
            ),
        )
        with patch("jarvis.tools.windows.subprocess.run", return_value=result) as run:
            processes = WindowsTools.list_processes(limit=5)
        self.assertEqual(
            processes,
            [
                ProcessInfo("python.exe", 123, "41 МБ"),
                ProcessInfo("idle.exe", 1, "8 КБ"),
            ],
        )
        args, kwargs = run.call_args
        self.assertEqual(args[0], ["tasklist.exe", "/FO", "CSV", "/NH"])
        self.assertFalse(kwargs["shell"])

    def test_application_start_is_allowlisted_and_shell_free(self):
        with (
            patch("jarvis.tools.windows.shutil.which", return_value=r"C:\Windows\System32\calc.exe"),
            patch(
                "jarvis.tools.windows.subprocess.Popen",
                return_value=SimpleNamespace(pid=123),
            ) as popen,
        ):
            result = WindowsTools().open_application("калькулятор")
        self.assertEqual(result["pid"], 123)
        self.assertFalse(popen.call_args.kwargs["shell"])
        with self.assertRaises(WindowsToolError):
            WindowsTools().open_application("unknown")


class ProjectCheckRunnerTests(unittest.TestCase):
    def test_ruff_check_uses_fixed_command_and_project_root(self):
        with tempfile.TemporaryDirectory() as root_dir:
            root = Path(root_dir)
            (root / "pyproject.toml").write_text("[tool.ruff]\n", encoding="utf-8")
            (root / "src" / "jarvis").mkdir(parents=True)
            result = SimpleNamespace(returncode=0, stdout="All checks passed!\n", stderr="")
            with patch("jarvis.tools.windows.subprocess.run", return_value=result) as run:
                output = WindowsTools([root]).run_project_check(str(root), "ruff")
            self.assertEqual(output["status"], "passed")
            self.assertIn("ruff", output["command"])
            self.assertGreaterEqual(output["duration_ms"], 0)
            args, kwargs = run.call_args
            self.assertEqual(args[0][-4:], ["ruff", "check", "src", "tests"])
            self.assertEqual(kwargs["cwd"], root.resolve())
            self.assertFalse(kwargs["shell"])
            self.assertEqual(kwargs["timeout"], 180)

    def test_runner_rejects_arbitrary_commands_and_unrecognized_roots(self):
        with tempfile.TemporaryDirectory() as root_dir:
            root = Path(root_dir)
            tools = WindowsTools([root])
            with self.assertRaises(WindowsToolError):
                tools.run_project_check(str(root), "powershell")
            with self.assertRaises(WindowsToolError):
                tools.run_project_check(str(root), "ruff")

    def test_runner_enforces_timeout_bounds_and_reports_timeout(self):
        with tempfile.TemporaryDirectory() as root_dir:
            root = Path(root_dir)
            (root / "pyproject.toml").write_text("[tool.ruff]\n", encoding="utf-8")
            (root / "src" / "jarvis").mkdir(parents=True)
            tools = WindowsTools([root])
            with self.assertRaises(WindowsToolError):
                tools.run_project_check(str(root), "ruff", 301)
            with patch(
                "jarvis.tools.windows.subprocess.run",
                side_effect=subprocess.TimeoutExpired(["python"], 1, output=b"partial"),
            ):
                output = tools.run_project_check(str(root), "ruff", 1)
            self.assertEqual(output["status"], "timeout")
            self.assertEqual(output["stdout"], "partial")
            self.assertIn("ruff", output["command"])
            self.assertGreaterEqual(output["duration_ms"], 0)


if __name__ == "__main__":
    unittest.main()
