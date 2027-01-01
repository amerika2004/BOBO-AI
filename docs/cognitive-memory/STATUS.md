# Статус проекта: когнитивная память BoboAI

Обновлено: 2 января 2027 г.
Базовый репозиторий: `amerika2004/BOBO-AI`, ветка `main`.

## Сводка

| Этап | Статус | Комментарий |
|---|---|---|
| Документационная структура и ТЗ | **ГОТОВО** | Пакет документации создан и связан из `docs/README.md` |
| Этап 0: baseline-аудит памяти | **В ПРОЦЕССЕ** | Core, project index, часть UI, API routes и расширенный набор тестов просмотрены; нужны полный lifecycle/security audit и локальный baseline run |
| Этап 1: Memory Foundation | **НЕ ГОТОВО** | Нужны формализованные schema contracts, migrations и episodic event model |
| Этап 2: Retrieval & Governance | **НЕ ГОТОВО** | Есть lexical+dense/RRF retrieval для memories и project chunks, но нет graph retrieval, полноценного trace и полного governance |
| Этап 3: Consolidation & Scaffold Learning | **НЕ ГОТОВО** | Автопромоушен подтверждён тестом; отсутствует независимый replay/regression gate |
| Этап 4: Operations UI | **НЕ ГОТОВО** | Есть базовые Memory и Learning views; расширенные cognitive/observability panels отсутствуют в просмотренной разметке |
| Этап 5: Sleep / Parameter Learning | **НЕ ГОТОВО** | Периодический consolidation worker есть; parameter-level learning не обнаружено |
| Этап 6: Recursive Harness Improvement | **НЕ ГОТОВО** | Поздний этап после устойчивых regression/security gates |

## Подтверждённые факты исходного кода

- `MemoryStore` использует SQLite. Основные таблицы: `conversations`, `messages`, `conversation_records`, `memories`, `tasks`, `tool_actions`. Для `memories` есть owner, kind, title/content, project, source, confidence, tags, created/updated timestamps и archived_at.
- Типы memory ограничены `long_term`, `project`, `knowledge`, `experience`. Отдельных first-class episodic/procedural/entity/relationship records в изученной схеме не обнаружено.
- Owner/profile scoping применяется в основных store queries. Learning/suggestions tables хранят owner как строку; worker строит список owners из tasks, learning_entries и memory_suggestions. Полный security review ещё нужен.
- Archive исключает запись из обычного iter/search/page; hard delete удаляет строку из memories. Memory vector cache имеет FK cascade; update приводит к fingerprint mismatch и последующей переиндексации, не обязательно синхронному удалению старого vector row.
- Retrieval для memories объединяет lexical token overlap, preference boost и optional cosine. Project index использует отдельную SQLite базу, chunks и optional chunk vectors; semantic и lexical rankings объединяются reciprocal-rank fusion. Это не graph retrieval.
- Project index refresh удаляет stale chunks/files и использует lock; semantic indexing выполняется background thread. Это отдельный source-code index, не персональная память.
- Chat context ограничен бюджетом по символам (default 2400) и включает durable memories, community/style context и optional project source context.
- `learning.py` создаёт source-backed candidates из web/task. Ручной accept требует confirmed=True и выполняется в транзакции.
- `automatic_learning.py` запускается из API startup и повторяет consolidation примерно каждые 60 секунд. Он автоматически принимает определённые web/task candidates и dialogue suggestions. `tests/test_automatic_learning.py::test_consolidates_once_without_manual_review` прямо закрепляет это поведение. Независимого replay/regression gate не обнаружено.
- `suggestions.review_suggestion` сначала читает pending row, затем отдельно создаёт/обновляет memory и отдельно меняет status. Между этими операциями нет одной общей транзакции; нужно проверить race/double-accept и исправить с тестом.
- UI-разметка содержит базовые Memory и Learning views, поиск/тип/архив, project index refresh и learning status filter. В просмотренной разметке нет Memory Explorer/Knowledge Graph/Retrieval Debugger/Audit/Consolidation dashboards.
- API содержит routes для memory, suggestions, learning, archive, project index и task lifecycle. Важно пройти полный auth/scope path и все handlers, не ограничиваясь route inventory.

## Проверенные исходники и тесты

Исходники:
- `src/jarvis/memory/store.py`, `context.py`, `retrieval.py`, `semantic.py`, `commands.py`, `suggestions.py`
- `src/jarvis/memory/project_index.py`, `project_semantic.py`
- `src/jarvis/learning.py`, `automatic_learning.py`
- `src/jarvis/api.py` — route inventory и отдельные startup/learning paths
- `interface/index.html` — базовая UI-разметка

Тесты:
- `test_memory.py`, `test_memory_advanced.py`, `test_memory_history.py`
- `test_memory_retrieval.py`, `test_memory_page.py`, `test_learning.py`, `test_automatic_learning.py`
- `test_project_context.py`, `test_project_index_refresh.py`, `test_project_semantic.py`, `test_api_security.py`

## Следующий этап

Завершить stage 0: изучить community/style context и все memory/learning API handlers с auth; проверить lifecycle и все delete/archive paths; прочитать целиком tests для suggestions/automatic learning и миграции store. Отдельно зафиксировать race в suggestion review и определить безопасный rollout, учитывая существующий тест, который ожидает автоматический accept.

Затем получить baseline test results из целевого локального checkout. До этого не менять production memory behavior и не запускать массовые migrations.
