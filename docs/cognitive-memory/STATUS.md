# Статус проекта: когнитивная память BoboAI

Обновлено: 2 января 2027 г.
Базовый репозиторий: `amerika2004/BOBO-AI`, ветка `cognitive-memory-modernization` (рабочая ветка; main не изменялась).

## Сводка

| Этап | Статус | Комментарий |
|---|---|---|
| Документационная структура и ТЗ | **ГОТОВО** | Пакет документации создан и связан из `docs/README.md` |
| Этап 0: baseline-аудит памяти | **В ПРОЦЕССЕ** | Core, project index, часть UI, API routes и расширенный набор тестов просмотрены; полный lifecycle/security audit продолжается |
| Этап 1: Memory Foundation | **В ПРОЦЕССЕ** | Episodes/candidates/links, owner scope, audit chain, worker и read/reject API подключены; безопасный promotion пока не завершён |
| Этап 2: Retrieval & Governance | **В ПРОЦЕССЕ** | Добавлен изолированный sparse retrieval promoted candidates с one-hop graph expansion, trace и temporal validity; нет dense fusion, chat integration и полного governance |
| Этап 3: Consolidation & Scaffold Learning | **В ПРОЦЕССЕ** | Worker работает в capture/staging-only; добавлен отдельный candidate-bound replay artifact prototype, интеграция с promotion и production evaluator ещё не завершены |
| Этап 4: Operations UI | **НЕ ГОТОВО** | Есть базовые Memory и Learning views; расширенные cognitive/observability panels отсутствуют в просмотренной разметке |
| Этап 5: Sleep / Parameter Learning | **НЕ ГОТОВО** | Периодический consolidation worker есть; parameter-level learning не обнаружено |
| Этап 6: Recursive Harness Improvement | **НЕ ГОТОВО** | Поздний этап после устойчивых regression/security gates |

## Первые изменения новой реализации (ветка cognitive-memory-modernization)

- Добавлен `src/jarvis/memory/cognitive.py`: отдельная owner-scoped schema v3 для эпизодов, кандидатов, связей и hash-chained audit; v2 добавляет DB trigger для проверки связей, v3 — temporal validity (`valid_from`/`valid_until`); upgrade с v1/v2 идемпотентен.
- Promotion теперь принимает только ID persisted evaluation artifact, проверяет его digest/owner/candidate binding и три passing gate в одной транзакции. Artifact привязан к canonical snapshot полей candidate (kind/title/content/provenance/confidence/validity); любое изменение snapshot делает доказательство недействительным. Production independence reviewer ещё требует реального изолированного evaluator adapter и operational policy.
- Capture требует непустую provenance и ISO-8601 timestamp с timezone; JSON serialization запрещает NaN/Infinity. Повторный ID с изменённым содержимым или другим owner отклоняется.
- Добавлены транзакционные reject и supersede переходы с audit events; supersede связывает новую promoted запись с предыдущей через relation `supersedes`.
- Добавлен `memory/migration.py`: read-only dry-run inventory legacy таблиц, owner/category counts и warnings; открытие БД только в `mode=ro` + `query_only=ON`, без миграционных записей. Добавлен CLI `python -m jarvis.memory.migration data/jarvis.sqlite3` и тесты неизменности файла/старых схем/JSON CLI.
- Добавлен `tests/test_cognitive_memory.py`: owner isolation, audit integrity, idempotent schema init и promotion gates.
- Добавлена `MIGRATION_PLAN.md`: legacy-to-target mapping, dry-run, idempotent import, verification, shadow rollout, cutover и rollback policy.
- Фоновый worker переработан: он больше не принимает web/task предложения и dialogue suggestions автоматически. Завершённые задачи записываются как идемпотентные episodes; source-backed knowledge и dialogue suggestions переносятся в draft candidates. Promotion из фонового цикла не выполняется.
- Добавлены owner-scoped candidate links с DB trigger-проверкой, bounded candidate/episode listing и проверка конфликтов при повторной записи ID.
- Добавлен `CognitiveMemory.retrieve_promoted()`: owner-filtered retrieval только по `state='promoted'`, sparse lexical scoring по title/content, deterministic tie-break, matched-term trace, temporal validity filtering и ограниченный один-hop graph expansion по безопасным supporting/related relations. `set_candidate_validity()` обеспечивает транзакционное owner-scoped изменение окна действия с обязательной причиной и audit event. `forget_candidate()` удаляет owned candidate и все его graph edges; в audit сохраняется только digest причины и минимальные метаданные удаления. Draft/rejected/superseded и чужие owner records исключаются SQL-фильтром. Добавлены unit tests на scope, lifecycle, graph expansion и invalid input.
- Добавлены `GET /cognitive-memory/episodes` и `GET /cognitive-memory/candidates`; оба используют профиль текущей сессии и bounded limit. В Learning UI добавлены списки черновиков и последних эпизодов с безопасным textContent-рендерингом и явное отклонение draft-кандидата. Старые learning/suggestion таблицы остаются staging/input источниками. Массовая миграция пользовательских данных ещё не выполнялась.

## Подтверждённые факты исходного кода

- `MemoryStore` использует SQLite. Основные таблицы: `conversations`, `messages`, `conversation_records`, `memories`, `tasks`, `tool_actions`. Для `memories` есть owner, kind, title/content, project, source, confidence, tags, created/updated timestamps и archived_at.
- Типы memory ограничены `long_term`, `project`, `knowledge`, `experience`. Отдельных first-class episodic/procedural/entity/relationship records в изученной схеме не обнаружено.
- Owner/profile scoping применяется в основных store queries. Learning/suggestions tables хранят owner как строку; worker строит список owners из tasks, learning_entries и memory_suggestions. Полный security review ещё нужен.
- Archive исключает запись из обычного iter/search/page; hard delete удаляет строку из memories. Memory vector cache имеет FK cascade; update приводит к fingerprint mismatch и последующей переиндексации, не обязательно синхронному удалению старого vector row.
- Retrieval для memories объединяет lexical token overlap, preference boost и optional cosine. Project index использует отдельную SQLite базу, chunks и optional chunk vectors; semantic и lexical rankings объединяются reciprocal-rank fusion. Это не graph retrieval.
- Project index refresh удаляет stale chunks/files и использует lock; semantic indexing выполняется background thread. Это отдельный source-code index, не персональная память.
- Chat context ограничен бюджетом по символам (default 2400) и включает durable memories, community/style context и optional project source context.
- `learning.py` создаёт source-backed candidates из web/task. Ручной accept требует confirmed=True и выполняется в транзакции.
- `automatic_learning.py` запускается из API startup и повторяет consolidation примерно каждые 60 секунд. В текущей ветке worker больше не auto-accept: он только пишет task episodes и переносит pending knowledge/dialogue suggestions в draft candidates. Replay/regression/independent evaluator pipeline пока не реализован.
- `suggestions.review_suggestion` исправлена: pending/owner check, memory insert/update и status transition выполняются внутри `BEGIN IMMEDIATE`; добавлены конкурентные accept/reject regression tests.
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

Следующий этап: довести evaluator/replay artifact pipeline до проверяемого доверенного контура и связать его с транзакционным promotion по хешу полной версии candidate. Нынешний evaluation.py — foundation: replay получает canonical snapshot кандидата и входной fixture; artifacts хранятся неизменяемо и проверяются перед promotion. Regression и independent-review callbacks пока внедряются вызывающей стороной, поэтому реальная изоляция reviewer, evaluator orchestration и production policy ещё не готовы. Затем — dense+sparse fusion, chat integration, forget propagation, HTTP/UI integration и миграция legacy memories с dry-run/verification. Автоматический accept отключён.

Локальный baseline до начала изменений был предоставлен пользователем: `run_jarvis.cmd --check` — Ruff PASS, 284 tests OK (25 skipped из-за optional dependencies). На commit `71116cfd` GitHub Actions PR run #584 прошёл: JavaScript syntax, Ruff, Python unit tests и PowerShell parse — SUCCESS. На актуальной ветке были добавлены UTC normalization, candidate-bound replay prototype и его тесты. CI последнего SHA требуется подтвердить после запуска; локальный Windows gate не запускался.
