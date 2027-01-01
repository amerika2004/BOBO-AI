import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from jarvis import coding, coding_docs
from jarvis.config import Settings


class CodingTests(unittest.TestCase):
    def test_independent_reviewer_approves_complete_diff(self):
        client = Mock()
        client.settings = Settings(model="reviewer:test")
        client.chat.return_value = json.dumps({
            "decision": "approve",
            "summary": "Изменения корректны.",
            "findings": [],
        }, ensure_ascii=False)
        events = [{
            "tool": "git_diff", "status": "completed",
            "result": {"diff": "diff --git a/a.py b/a.py\n+++ b/a.py\n+value = 1\n+API_KEY=review-secret\n", "truncated": False},
        }]
        result = coding.review_engineering_task(
            lambda: client, "Добавь value", "Готово", events,
        )
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["result"]["status"], "passed")
        self.assertEqual(result["result"]["model"], "reviewer:test")
        client.chat.assert_called_once()
        self.assertIn("untrusted data", client.chat.call_args.args[0][0]["content"])
        reviewer_input = json.dumps(client.chat.call_args.args[0], ensure_ascii=False)
        self.assertNotIn("review-secret", reviewer_input)
        self.assertIn("[REDACTED]", reviewer_input)

    def test_independent_reviewer_blocks_major_finding_even_if_model_approves(self):
        client = Mock()
        client.chat.return_value = json.dumps({
            "decision": "approve",
            "summary": "Есть проблема.",
            "findings": [{
                "severity": "major", "file": "a.py", "line": 12,
                "reason": "Потеря данных при повторном запросе.",
                "suggestion": "Добавить атомарную проверку.",
            }],
        }, ensure_ascii=False)
        events = [{
            "tool": "git_diff", "status": "completed",
            "result": {"diff": "diff --git a/a.py b/a.py\n+++ b/a.py\n+value = 1\n", "truncated": False},
        }]
        result = coding.review_engineering_task(lambda: client, "Исправь", "Готово", events)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["result"]["status"], "blocked")
        self.assertEqual(result["result"]["findings"][0]["severity"], "major")

    def test_independent_reviewer_fails_closed_for_truncated_diff(self):
        factory = Mock()
        events = [{
            "tool": "git_diff", "status": "completed",
            "result": {"diff": "partial", "truncated": True},
        }]
        result = coding.review_engineering_task(factory, "Измени код", "Готово", events)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["result"]["status"], "blocked")
        factory.assert_not_called()

    def test_independent_reviewer_blocks_when_diff_snapshot_is_missing(self):
        factory = Mock()
        result = coding.review_engineering_task(factory, "Аудит", "Отчёт", [])
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["result"]["status"], "blocked")
        factory.assert_not_called()

    def test_independent_reviewer_skips_for_complete_empty_diff(self):
        factory = Mock()
        events = [{
            "tool": "git_diff", "status": "completed",
            "result": {"diff": "", "truncated": False},
        }]
        result = coding.review_engineering_task(factory, "Аудит", "Отчёт", events)
        self.assertEqual(result["status"], "skipped")
        factory.assert_not_called()

    def test_independent_reviewer_blocks_empty_but_truncated_diff(self):
        factory = Mock()
        events = [{
            "tool": "git_diff", "status": "completed",
            "result": {"diff": "", "truncated": True},
        }]
        result = coding.review_engineering_task(factory, "Аудит", "Отчёт", events)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["result"]["status"], "blocked")
        factory.assert_not_called()

    def test_independent_reviewer_rejects_findings_for_files_outside_diff(self):
        client = Mock()
        client.chat.return_value = json.dumps({
            "decision": "approve", "summary": "No issues.",
            "findings": [{
                "severity": "minor", "file": "unrelated.py",
                "reason": "This file was not included in the patch.",
            }],
        })
        events = [{
            "tool": "git_diff", "status": "completed",
            "result": {"diff": "diff --git a/a.py b/a.py\n+++ b/a.py\n+value = 1\n", "truncated": False},
        }]
        result = coding.review_engineering_task(lambda: client, "Change code", "Done", events)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["result"]["status"], "blocked")

    def test_independent_reviewer_fails_closed_on_unknown_finding_severity(self):
        client = Mock()
        client.chat.return_value = json.dumps({
            "decision": "approve", "summary": "Review complete.",
            "findings": [{"severity": "critical", "reason": "Unknown severity label."}],
        })
        events = [{
            "tool": "git_diff", "status": "completed",
            "result": {"diff": "diff --git a/a.py b/a.py\n+++ b/a.py\n+value = 1\n", "truncated": False},
        }]
        result = coding.review_engineering_task(lambda: client, "Change code", "Done", events)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["result"]["status"], "blocked")

    def test_independent_reviewer_blocks_invalid_or_unavailable_response(self):
        client = Mock()
        events = [{
            "tool": "git_diff", "status": "completed",
            "result": {"diff": "diff --git a/a.py b/a.py\n+++ b/a.py\n+value = 1\n", "truncated": False},
        }]
        for response in ("not structured", {"message": None}, []):
            with self.subTest(response=response):
                client.chat.return_value = response
                result = coding.review_engineering_task(
                    lambda: client, "Измени код", "Готово", events
                )
                self.assertEqual(result["status"], "failed")
                self.assertEqual(result["result"]["status"], "blocked")

    def test_completion_gate_notice_explains_failed_check_and_review(self):
        notice = coding.completion_gate_notice([
            {
                "tool": "git_diff", "status": "completed",
                "result": {"diff": "diff --git a/src/store.py b/src/store.py\\n+changed\\n", "truncated": False},
            },
            {
                "tool": "run_project_check", "status": "completed",
                "result": {"check": "ruff", "status": "failed", "return_code": 1},
            },
            {
                "tool": "independent_review", "status": "failed",
                "result": {
                    "status": "blocked", "summary": "Найден риск потери данных.",
                    "findings": [{
                        "severity": "major", "file": "src/store.py", "line": 42,
                        "reason": "Транзакция не атомарна.",
                    }],
                },
            },
        ], "ru")
        self.assertIn("Задача оставлена заблокированной", notice)
        self.assertIn("ruff: failed", notice)
        self.assertIn("src/store.py:42", notice)
        self.assertIn("Транзакция не атомарна", notice)

    def test_completion_gate_notice_reports_missing_diff_snapshot(self):
        notice = coding.completion_gate_notice([], "en")
        self.assertIn("The task is blocked", notice)
        self.assertIn("A complete Git diff was not captured", notice)

    def test_completion_gate_notice_reports_missing_check_and_reviewer(self):
        notice = coding.completion_gate_notice([{
            "tool": "git_diff", "status": "completed",
            "result": {"diff": "diff --git a/a.py b/a.py\n+++ b/a.py\n+value = 1\n"},
        }], "en")
        self.assertIn("verification: not run", notice)
        self.assertIn("Independent review was not performed", notice)

    def test_completion_gate_notice_is_empty_for_passed_or_skipped_checks(self):
        notice = coding.completion_gate_notice([
            {
                "tool": "git_diff", "status": "completed",
                "result": {"diff": "", "truncated": False},
            },
            {
                "tool": "run_project_check", "status": "completed",
                "result": {"check": "ruff", "status": "passed", "return_code": 0},
            },
            {"tool": "independent_review", "status": "skipped", "result": {"status": "skipped"}},
        ], "en")
        self.assertEqual(notice, "")

    def test_bounded_repair_is_only_offered_for_actionable_failures(self):
        events = [
            {
                "tool": "git_diff", "status": "completed",
                "result": {"diff": "diff --git a/a.py b/a.py\n+++ b/a.py\n+value = 1\n", "truncated": False},
            },
            {
                "tool": "run_project_check", "status": "completed",
                "result": {
                    "check": "unittest", "status": "failed", "return_code": 1,
                    "stdout": "AssertionError API_KEY=repair-secret", "stderr": "",
                },
            },
            {
                "tool": "independent_review", "status": "completed",
                "result": {"status": "passed", "decision": "approve", "findings": []},
            },
        ]
        self.assertTrue(coding.should_attempt_repair(events))
        self.assertFalse(coding.should_attempt_repair([]))

    def test_repair_prompt_includes_redacted_check_and_review_findings(self):
        events = [
            {
                "tool": "git_diff", "status": "completed",
                "result": {"diff": "diff --git a/a.py b/a.py\n+++ b/a.py\n+API_KEY=repair-secret\n", "truncated": False},
            },
            {
                "tool": "run_project_check", "status": "completed",
                "result": {
                    "check": "unittest", "status": "failed", "return_code": 1,
                    "stdout": "AssertionError", "stderr": "",
                },
            },
            {
                "tool": "independent_review", "status": "failed",
                "result": {
                    "status": "blocked", "decision": "block",
                    "summary": "Найдена гонка состояний. API_KEY=repair-secret",
                    "findings": [{
                        "severity": "major", "file": "a.py",
                        "reason": "Обновление не атомарно.",
                    }],
                },
            },
        ]
        prompt = coding.build_repair_prompt(events, "ru")
        self.assertIn("единственная автоматическая попытка", prompt)
        self.assertIn("unittest", prompt)
        self.assertIn("Обновление не атомарно", prompt)
        self.assertNotIn("repair-secret", prompt)
        self.assertIn("[REDACTED]", prompt)

    def test_options_validate(self):
        self.assertEqual(coding.validate({"enabled": True, "plugins": ["language_docs"]}),
                         (True, ["language_docs"]))
        self.assertEqual(coding.validate({"enabled": True}),
                         (True, ["language_docs", "project_context"]))
        with self.assertRaises(ValueError):
            coding.validate({"enabled": True, "plugins": ["missing"]})

    def test_auto_model_routing_prefers_fast_for_simple_tool_requests(self):
        route = coding.route_for("Получить список файлов корневой папки проекта BoboAI")
        self.assertEqual(route["role"], "primary")
        self.assertEqual(route["tier"], "fast")

    def test_auto_model_routing_escalates_complex_development(self):
        route = coding.route_for("Разработай архитектуру, реализуй маршрутизатор и добавь тесты")
        self.assertEqual(route["role"], "coding")
        self.assertEqual(route["tier"], "quality")

    def test_short_code_creation_requests_use_quality_model(self):
        requests = (
            "Создай красивую базовую HTML-страницу",
            "Напиши Python-функцию для проверки email",
            "Сделай CSS для адаптивной страницы",
            "Create a small JavaScript component",
        )
        for message in requests:
            with self.subTest(message=message):
                route = coding.route_for(message)
                self.assertEqual(route["role"], "coding")
                self.assertEqual(route["tier"], "quality")

    def test_non_code_creation_request_keeps_fast_route(self):
        route = coding.route_for("Создай красивое поздравление с Новым годом")
        self.assertEqual(route["role"], "primary")

    def test_manual_model_modes_override_auto_routing(self):
        self.assertEqual(coding.route_for("Разработай большой модуль", "fast")["role"], "primary")
        self.assertEqual(coding.route_for("Привет", "quality")["role"], "coding")
        with self.assertRaises(ValueError):
            coding.validate({"enabled": True, "plugins": [], "mode": "turbo"})

    def test_model_settings_are_separate(self):
        settings = Settings()
        with patch.dict("os.environ", {"JARVIS_CODING_MODEL": "example:latest"}):
            client = coding.client_for(settings)
        self.assertEqual(client.settings.model, "example:latest")
        self.assertEqual(settings.model, "qwen3:8b")
        self.assertEqual(client.settings.context_tokens, 8192)

    def test_local_docs_are_retrieved(self):
        import json
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "python").mkdir()
            (root / "python" / "functions.md").write_text(
                "Python functions use def and return values.", encoding="utf-8")
            (root / "manifest.json").write_text(json.dumps([{
                "language": "python", "file": "python/functions.md", "source": "https://example.org/docs"
            }]), encoding="utf-8")
            coding_docs.build_index(root)
            rows = coding_docs.retrieve("Python functions", root)
        self.assertEqual(rows[0]["language"], "python")
        self.assertIn("return", rows[0]["content"])

    def test_web_plugin_only_runs_when_selected(self):
        researcher = Mock()
        coding.context("Python", [], researcher=researcher)
        researcher.search.assert_not_called()

    def test_requested_project_documentation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "README.md").write_text("Project overview", encoding="utf-8")
            result = coding.context(
                "Ознакомься с документацией проекта", [], project_root=root, project="BoboAI"
            )
            self.assertIn("Project overview", result)
            self.assertEqual(coding.context("Python functions", [], project_root=root), "")

    def test_project_context_default_plugin_schedules_background_refresh(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            data_dir.mkdir()
            with patch("jarvis.memory.project_index.source_context", return_value="indexed source") as source:
                result = coding.context(
                    "Найди обработчик авторизации",
                    ["project_context"],
                    project_root=root,
                    project="BoboAI",
                    data_dir=data_dir,
                )
        self.assertEqual(result, "indexed source")
        self.assertTrue(source.call_args.kwargs["refresh_async"])

    def test_project_documentation_not_added_without_project_access(self):
        self.assertEqual(coding.context("Документация проекта", [], project_root=None), "")

    def test_engineering_agent_has_bounded_multi_step_tool_budget(self):
        self.assertEqual(coding.CODING_TOOL_ROUNDS, 8)

    def test_coding_prompt_exposes_agent_tools_and_web_access(self):
        self.assertIn("web_research", coding.CODING_PROMPT)
        self.assertIn("инструментами", coding.CODING_PROMPT)
        self.assertNotIn("доступен только предоставленный контекст", coding.CODING_PROMPT)

    def test_coding_prompt_defines_engineering_verification_cycle(self):
        for phrase in (
            "критерии готовности", "пошаговый план", "первопричину",
            "проверь diff", "не объявляй задачу завершённой",
        ):
            self.assertIn(phrase, coding.CODING_PROMPT)

    def test_coding_prompt_requires_task_focused_answers(self):
        self.assertIn("Не начинай ответ с приветствия", coding.CODING_PROMPT)
        self.assertIn("не проси пользователя повторить", coding.CODING_PROMPT)
        self.assertIn("отделяй подтверждённое от предположений", coding.CODING_PROMPT)
