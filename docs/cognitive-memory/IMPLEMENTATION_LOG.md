# Журнал инженерных действий

Журнал фиксирует реальные действия в репозитории. Новые записи добавляются сверху. Не записывать план как выполненное действие.

## 2027-01-02 — AUDIT-001 — Первичный code-level audit memory core

**Статус:** В ПРОЦЕССЕ (первый проход по core завершён; stage 0 не закрыт).

**Изучены исходники:** `memory/store.py`, `context.py`, `retrieval.py`, `semantic.py`, `commands.py`, `suggestions.py`, `learning.py`, `automatic_learning.py`, частично `api.py`.

**Изучены тесты:** `test_memory_retrieval.py`, `test_memory_page.py`, `test_learning.py`.

**Подтверждённые наблюдения:**
- SQLite store хранит conversations/messages, memories, tasks, tool_actions; memory kinds: long_term/project/knowledge/experience.
- Memory records имеют owner scope, source, confidence, tags, timestamps, archive flag. Отдельной first-class event/episode schema и процедурного слоя в изученном store не найдено.
- Retrieval объединяет lexical overlap и optional embedding cosine; semantic cache находится в SQLite и обновляется background thread.
- Context budget — символы, default 2400; context builder добавляет community/style и project source context.
- Learning candidates из web/task имеют provenance/evidence/observed_at и доступны для review.
- Критичный gap: API startup автоматически запускает `automatic_learning.start()` с периодом 60 секунд. Consolidator автоматически принимает определённые web/task candidates и dialogue suggestions без независимого replay/regression validation. Это противоречит требованию promotion gate.
- Semantic vector table имеет FK cascade при hard delete; archived records исключаются из обычного retrieval. Обновлённые записи переиндексируются через fingerprint mismatch.

**Проверки:** исходники и тестовые файлы прочитаны через GitHub. Локальные Ruff/unit tests/CI в этом шаге не запускались. Поэтому никакого PASS по тестам не заявляется.

**Изменённые файлы:** только документация `docs/cognitive-memory/STATUS.md` и этот журнал. Production code не менялся.

**Риски/ограничения:** ещё не проверены UI, project index, все API branches, concurrency, full schema migrations, owner isolation across all tables, benchmark/security coverage. Обнаруженное авто-принятие не исправлялось до завершения baseline и оценки тестов/совместимости.

**Следующий шаг:** продолжить stage 0 аудит UI, project index, community context, API и всех связанных тестов; затем оформить полный gap matrix и решение по безопасному promotion gate.

## 2027-01-02 — DOC-001 — Создание документационного пакета

**Статус:** ГОТОВО (создание файлов); проверка всей документационной навигации — В ПРОЦЕССЕ.

**Действия:**
- Проверена корневая структура репозитория и существующая папка `docs/`.
- Изучены README, DEVELOPMENT, STATUS и архитектурное описание.
- Найден существующий пакет `src/jarvis/memory/`: store, context, retrieval, semantic, project index, suggestions.
- Создана отдельная папка `docs/cognitive-memory/`.
- Добавлены спецификация, целевая архитектура, статусы, журнал, план тестирования и решения.

**Результат:** документационная основа создана. Код приложения на этом шаге не менялся. Тесты приложения не запускались, поскольку изменения относятся только к Markdown.

## Шаблон следующей записи

- Дата / ID:
- Область:
- Статус: ГОТОВО / В ПРОЦЕССЕ / НЕ ГОТОВО
- Исходное состояние:
- Изменённые файлы:
- Причина и решение:
- Проверки (точные команды и результаты):
- Diff/reviewer:
- Риски и остаточные ограничения:
- Следующий этап:
