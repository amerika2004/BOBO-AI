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

## Дополнительные результаты API/security прохода

- В `api.py` `_require_auth()` создаёт отдельный `MemoryStore` с `owner_id` текущей сессии; memory, suggestions и learning routes используют `self.user_memory`. Это подтверждает owner-scoped API path на просмотренных handlers, но не заменяет тестирование всех ветвей и фоновых workers.
- `GET /memory`, `/memory/page`, `/memory/suggestions`, `/learning` и `POST /memory`, `/memory/archive`, `/memory/suggestions/review`, `/learning/review` доступны после общего auth gate. `POST` дополнительно проходит same-origin проверку.
- `learning.review()` уже использует `BEGIN IMMEDIATE` и в одной транзакции вставляет memory и переводит candidate в accepted/rejected. Это положительный образец для исправления `review_suggestion`.
- `community.shared_knowledge` намеренно общая между профилями: публикации видны всем, `mine` отмечает владельца; импорт создаёт независимую personal copy. `profile_preferences` изолированы по owner. Shared context прямо маркирует публикации как непроверенные — это важная trust boundary, которую надо сохранить.
- Удаление разговора имеет отдельную `conversation_records` копию; тест `test_deleted_conversation_keeps_host_record` подтверждает, что удаление чата не означает стирание исторического host record. Это должно быть явно описано в UX/forget policy.
- `suggestions.review_suggestion` подтверждённо неатомарна: SELECT pending, запись memory через отдельный метод/session, затем UPDATE status в ещё одной session. Параллельные accept могут оба пройти предварительную проверку и создать дубликат; reject/accept также могут состязаться. Исправление должно выполнять claim/status transition и memory write в одном `BEGIN IMMEDIATE` transaction.

## Дополнительные результаты lifecycle/delete прохода

- `DELETE /memory/{id}` вызывает owner-scoped `MemoryStore.delete_memory`; hard delete удаляет только строку основной таблицы. Vector cache с FK cascade очищается при наличии включённых foreign keys; другие derived stores/exports требуют отдельной проверки.
- Archive — отдельный reversible `archived_at` update; архивная запись остаётся в SQLite и исключается из default retrieval/list. Это не является удалением или забыванием.
- `DELETE /conversations/{id}` копирует все messages в `conversation_records`, отвязывает tool actions, затем удаляет messages и conversation. Поэтому UI-операция delete conversation сохраняет содержимое в host history table. Полное стирание потребует отдельной политики и механизма, включая очистку conversation_records.
- `app.js` содержит frontend orchestration для Memory и Learning views; точные API calls находятся в отдельных/обфусцированных модулях, поэтому текущий просмотр не позволяет заявлять полный JS behavior audit.
- UI asset directory успешно перечислен; `app.js` и `app.css` доступны, но `app.js` — 57 KB и требует целевого просмотра соответствующих функций/модулей.

## Следующий этап

Закрыть полный UI JS mapping и auxiliary-table ownership/deletion review; затем зафиксировать migration compatibility matrix и локальный baseline. После baseline исправить atomic suggestion review с concurrency tests, сохранив replace semantics и owner checks. Отдельно подготовить безопасный rollout авто-промоушена с обратной совместимостью.

Локальный baseline `run_jarvis.cmd --check` пока не запускался в целевом Windows checkout; перед production changes получить его результат. До этого не менять поведение automatic learning и не запускать массовые migrations.
