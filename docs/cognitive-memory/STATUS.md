# Статус проекта: когнитивная память BoboAI

Обновлено: 2 января 2027 г.
Базовый репозиторий: `amerika2004/BOBO-AI`, ветка `cognitive-memory-modernization` (рабочая ветка; main не изменялась).

## Сводка

| Этап | Статус | Комментарий |
|---|---|---|
| Документационная структура и ТЗ | **ГОТОВО** | Пакет документации создан и связан из `docs/README.md` |
| Этап 0: baseline-аудит памяти | **В ПРОЦЕССЕ** | Core, project index, часть UI, API routes и расширенный набор тестов просмотрены; полный lifecycle/security audit продолжается |
| Этап 1: Memory Foundation | **В ПРОЦЕССЕ** | Task/tool episodes, ordered task-step causal links, project-scoped candidates, owner scope, audit chain, read/reject/forget API, read-only episode-link explorer и durable forget tombstones подключены; production evaluator policy ещё не завершена |
| Этап 2: Retrieval & Governance | **В ПРОЦЕССЕ** | Добавлен FTS5/BM25 + lexical + optional dense cosine retrieval promoted candidates с transactional index triggers, one-hop graph expansion, trace, temporal validity и bounded project-aware chat-context integration; dense cosine recall теперь доступен через асинхронный candidate vector cache; calibrated fusion и полный governance ещё не завершены |
| Этап 3: Consolidation & Scaffold Learning | **В ПРОЦЕССЕ** | Работают draft-only извлечение процедур из завершённых multi-step задач и повторяющихся стратегий; `CandidatePromotionService` связывает replay/regression/independent review с persisted artifact и атомарным promotion. Production adapters, bounded execution policy и защищённый regression corpus ещё не подключены |
| Этап 4: Operations UI | **В ПРОЦЕССЕ** | Базовые Memory/Learning views, project metadata, episode links и Retrieval Debugger реализованы; интерактивный Knowledge Graph, аудит-панель, lifecycle управления процедурами и полные observability panels отсутствуют |
| Этап 5: Sleep / Parameter Learning | **В ПРОЦЕССЕ** | Периодический worker собирает эпизоды и создаёт draft-кандидаты; полноценный sleep/replay pipeline, parameter-level learning и PEFT/LoRA отсутствуют |
| Этап 6: Recursive Harness Improvement | **НЕ ГОТОВО** | Поздний этап после устойчивых regression/security gates |

## Первые изменения новой реализации (ветка cognitive-memory-modernization)

- Добавлен `src/jarvis/memory/cognitive.py`: отдельная owner-scoped schema v8 для эпизодов, кандидатов, связей и hash-chained audit; v2 добавляет DB trigger для проверки связей, v3 — temporal validity (`valid_from`/`valid_until`), v4 — project scope, v5 — causal episode links, v6 — owner/model/fingerprint-scoped candidate vector cache, v7 — hashed source tombstones. Forget tombstones проверяются при повторном создании кандидата и эпизода, в том числе при новом record ID с тем же source ID; read-only методы корректно работают без созданной схемы.
- Promotion теперь принимает только ID persisted evaluation artifact, проверяет его digest/owner/candidate binding и три passing gate в одной транзакции. Artifact привязан к canonical snapshot полей candidate (kind/title/content/provenance/confidence/validity); любое изменение snapshot делает доказательство недействительным. Independent review требует bounded structured decision с rationale/risks; boolean-only result fail-closed. Verify дополнительно проверяет точную форму payload, replay case IDs/hash consistency и согласованность gate flags. Evaluation payload ограничен: candidate snapshot до 64,000 символов, до 500 cases, ID до 128 символов, input/expected до 16,000 символов каждый, aggregate до 1 MB; oversized replay output fail-closed. Добавлен Ollama reviewer adapter, который требует отдельную модель и fail-closed отклоняет отсутствие distinct reviewer и неожиданные provider exceptions. `CandidatePromotionService` связывает trusted replay/regression/reviewer adapters с artifact evaluation и promotion, проверяет owned draft и сохраняет fail-closed поведение; adapters обязаны самостоятельно обеспечивать timeout/resource bounds. Runtime configuration/wiring и production regression corpus ещё не завершены.
- Capture требует непустую provenance и ISO-8601 timestamp с timezone; JSON serialization запрещает NaN/Infinity. Повторный ID с изменённым содержимым или другим owner отклоняется.
- Добавлены транзакционные reject и supersede переходы с audit events; supersede связывает новую promoted запись с предыдущей через relation `supersedes`.
- Добавлен `memory/migration.py`: read-only dry-run inventory legacy таблиц, owner/category counts и warnings; открытие БД только в `mode=ro` + `query_only=ON`, без миграционных записей. Добавлен CLI `python -m jarvis.memory.migration data/jarvis.sqlite3` и тесты неизменности файла/старых схем/JSON CLI.
- Добавлен `tests/test_cognitive_memory.py`: owner isolation, audit integrity, idempotent schema init и promotion gates.
- Добавлена `MIGRATION_PLAN.md`: legacy-to-target mapping, dry-run, idempotent import, verification, shadow rollout, cutover и rollback policy.
- Фоновый worker переработан: он больше не принимает web/task предложения и dialogue suggestions автоматически. Завершённые задачи, их завершённые шаги и privacy-minimized tool actions записываются как идемпотентные episodes; source-backed knowledge и dialogue suggestions переносятся в draft candidates. Promotion из фонового цикла не выполняется.
- Добавлены owner-scoped candidate links с DB trigger-проверкой, bounded candidate/episode listing и проверка конфликтов при повторной записи ID.
- Добавлен `CognitiveMemory.retrieve_promoted()`: owner-filtered retrieval только по `state='promoted'`, sparse lexical scoring по title/content, deterministic tie-break, matched-term trace, temporal validity filtering и ограниченный один-hop graph expansion по безопасным supporting/related relations. Chat context сериализует recalled records в escaped JSON внутри untrusted-data boundary, чтобы newline/closing-tag payload не ломал границы prompt. `set_candidate_validity()` обеспечивает транзакционное owner-scoped изменение окна действия с обязательной причиной и audit event. Forget propagation работает в обе стороны: `forget_candidate()` удаляет связанный legacy memory source, а удаление legacy memory через `MemoryStore.delete_memory()` атомарно удаляет все owner-matched cognitive candidates, graph links, evaluation artifacts и procedure versions, создаёт source tombstones и полагается на FTS/vector и memory-vector cascade cleanup. Edit/archive legacy memory теперь в той же SQLite-транзакции переводит все её derived draft/promoted candidates в `superseded`, очищает их evaluation artifacts и записывает audit events; source revision timestamp входит в candidate ID, поэтому unarchive создаёт новый draft вместо повторной активации старой версии. Зависимые cognitive records блокируют hard delete. Draft/rejected/superseded и чужие owner records исключаются SQL-фильтром. Добавлены unit tests на scope, lifecycle, graph expansion, forget propagation и invalid input. Изменение или удаление completed task атомарно удаляет связанные episodes/links, supersede-ит task procedure и repeated-strategy candidates, очищает evaluation artifacts, retire-ит активные procedure versions и сохраняет tombstones только для конкретных episode revision IDs; последующая completion revision не блокируется.
- Добавлены owner-scoped `GET /cognitive-memory/episodes`, `/cognitive-memory/candidates`, `/cognitive-memory/retrieve` и `/cognitive-memory/episode-links`; GET handlers открывают cognitive store с `initialize=False` и не выполняют DDL/schema writes на пути чтения. В Learning UI добавлены списки черновиков и последних эпизодов с безопасным textContent-рендерингом и явное отклонение draft-кандидата. Старые learning/suggestion таблицы остаются staging/input источниками. Массовая миграция пользовательских данных ещё не выполнялась.

## Подтверждённые факты исходного кода

- `MemoryStore` использует SQLite. Основные таблицы: `conversations`, `messages`, `conversation_records`, `memories`, `tasks`, `tool_actions`. Для `memories` есть owner, kind, title/content, project, source, confidence, tags, created/updated timestamps и archived_at.
- Типы memory ограничены `long_term`, `project`, `knowledge`, `experience`. Отдельных first-class episodic/procedural/entity/relationship records в изученной схеме не обнаружено.
- Owner/profile scoping применяется в основных store queries. Learning/suggestions tables хранят owner как строку; worker строит список owners из tasks, learning_entries, memory_suggestions и tool_actions. Полный security review ещё нужен.
- Archive исключает запись из обычного iter/search/page; hard delete удаляет строку из memories. Memory vector cache имеет FK cascade; update приводит к fingerprint mismatch и последующей переиндексации, не обязательно синхронному удалению старого vector row.
- Retrieval для memories объединяет lexical token overlap, preference boost и optional cosine. Project index использует отдельную SQLite базу, chunks и optional chunk vectors; semantic и lexical rankings объединяются reciprocal-rank fusion. Это не graph retrieval.
- Project index refresh удаляет stale chunks/files и использует lock; semantic indexing выполняется background thread. Это отдельный source-code index, не персональная память.
- Chat context ограничен бюджетом по символам (default 2400) и включает durable memories, community/style context и optional project source context.
- `learning.py` создаёт source-backed candidates из web/task. Ручной accept требует confirmed=True и выполняется в транзакции.
- `automatic_learning.py` запускается из API startup и повторяет consolidation примерно каждые 60 секунд. В текущей ветке worker больше не auto-accept: он пишет task/tool episodes и causal step links, а также переносит pending knowledge/dialogue suggestions в draft candidates. Replay/regression/independent-review artifact foundation реализована; production adapters и reviewer isolation остаются незавершёнными.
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
- `learning.review()` и `suggestions.review_suggestion()` используют `BEGIN IMMEDIATE`; для dialogue suggestions добавлен concurrent double-accept regression test, подтверждающий exactly-once memory write.
- `community.shared_knowledge` намеренно общая между профилями: публикации видны всем, `mine` отмечает владельца; импорт создаёт независимую personal copy. `profile_preferences` изолированы по owner. Shared context прямо маркирует публикации как непроверенные — это важная trust boundary, которую надо сохранить.
- Удаление разговора имеет отдельную `conversation_records` копию; тест `test_deleted_conversation_keeps_host_record` подтверждает, что удаление чата не означает стирание исторического host record. Это должно быть явно описано в UX/forget policy.

## Дополнительные результаты lifecycle/delete прохода

- `DELETE /memory/{id}` вызывает owner-scoped `MemoryStore.delete_memory`; при наличии любой cognitive schema helper сначала безопасно обновляет старую схему до актуальной, затем hard delete в одной транзакции удаляет legacy source и все связанные cognitive candidates/artifacts/links/versions, проверяет зависимости и создаёт tombstones. Edit и reversible archive также инвалидируют derived knowledge атомарно: candidate становится `superseded`, старые evaluation artifacts удаляются, audit chain фиксирует source invalidation. После unarchive consolidation создаёт новый version-scoped draft.
- Archive — отдельный reversible `archived_at` update; архивная запись остаётся в SQLite и исключается из default retrieval/list. Это не является удалением или забыванием.
- `DELETE /conversations/{id}` копирует все messages в `conversation_records`, отвязывает tool actions, затем удаляет messages и conversation. Поэтому UI-операция delete conversation сохраняет содержимое в host history table. Полное стирание потребует отдельной политики и механизма, включая очистку conversation_records.
- `app.js` содержит frontend orchestration для Memory и Learning views; точные API calls находятся в отдельных/обфусцированных модулях, поэтому текущий просмотр не позволяет заявлять полный JS behavior audit.
- UI asset directory успешно перечислен; `app.js` и `app.css` доступны, но `app.js` — 57 KB и требует целевого просмотра соответствующих функций/модулей.

## Следующий этап

Следующий приоритет: (1) завершить production replay/regression/reviewer adapters с bounded execution и защищённым regression corpus; (2) продолжить forget audit для conversation_records, community copies, non-SQLite caches/exports и derived indexes; (3) завершить auth/owner-scope и background-worker lifecycle audit; (4) добавить Knowledge Graph и расширенный audit/observability UI; (5) провести controlled legacy migration только после dry-run и verification. Затем — sleep consolidation и отдельный parameter-learning контур. Автоматический accept отключён.

Локальный baseline до начала изменений был предоставлен пользователем: `run_jarvis.cmd --check` — Ruff PASS, 284 tests OK (25 skipped из-за optional dependencies). GitHub Actions run `53314386007` на head `d2977acc2717af6cf481f579740d917e4506713f` завершился **SUCCESS**: JavaScript syntax, Ruff, **399 Python tests** и PowerShell parsing прошли. Добавлены replay payload bounds, fail-closed reviewer exception handling, bidirectional legacy forget и атомарная invalidation derived cognitive candidates при edit/archive с revocation evaluation evidence. Пользовательский локальный regression набор на предшествующем head `c693b1f` прошёл: Ruff и 95 targeted tests; новый head ожидает локальной проверки. Локальный BoboAI runtime/database smoke test ещё не запускался.


## Procedural version lifecycle (schema v8)

- Added owner-scoped `cognitive_procedure_versions` with immutable identity fields, per-procedure monotonic version numbers, candidate snapshot hashes, lifecycle state (`draft`/`active`/`retired`) and evaluation artifact binding.
- A version can be registered only from an owned `procedure` candidate. Activation requires that candidate to be promoted and the exact persisted evaluation artifact to verify against the unchanged candidate snapshot.
- Activation atomically retires the previous active version and activates the selected draft version; retirement is explicit and audited.
- Forgetting a candidate deletes all of its procedure-version records and evaluation artifacts in the same transaction. Procedure-version reads are owner-scoped.
- This is a storage/lifecycle foundation. Automatic extraction now stages draft procedures from completed multi-step tasks; trusted replay-suite authoring, runtime promotion wiring, HTTP/UI management and rollback UX remain future work.

- SQLite additionally enforces a single active version per owner/procedure key, valid draft→active→retired transitions, and immutable version identity; the application-level transaction is not the only guard.

- Added audited rollback staging: selecting a retained retired version creates a new draft version with the old candidate snapshot; it must pass a fresh evaluation artifact before activation. Rollback does not reactivate or mutate historical rows.

- Superseding a promoted procedure candidate automatically retires its active procedure version in the same transaction and records the count in the supersession audit event. Retired versions can only be rollback targets; rejected/superseded candidates cannot be registered as new procedure versions.

- Rollback now clones the retained historical procedure into a fresh draft candidate with explicit lineage, rather than reusing a superseded candidate. The cloned candidate must independently pass candidate promotion and the new procedure version must pass a fresh artifact check before activation.


## Candidate promotion service

- Added `CognitiveMemory.get_candidate()` for direct owner-scoped candidate lookup, avoiding a bounded-list scan when a service targets a specific draft.
- Added `CandidatePromotionService`: it requires explicit replay, regression and structured independent-review adapters, captures the canonical owned-draft snapshot, persists evaluation evidence and invokes the existing atomic promotion gate only when all three gates pass.
- Added `CandidatePromotionRejected` to expose failed gate evidence without changing the candidate state. Failed replay/regression/review attempts remain draft-only; evaluation artifacts remain available for audit until expiry/forget.
- No default allow callbacks or HTTP promotion route were added. Replay/regression adapters are trusted infrastructure and must enforce their own execution/time/resource limits; production configuration and a protected regression corpus remain outstanding.


## Automatic procedural draft extraction

- Completed tasks with at least two valid completed steps now produce an owner-scoped `procedure` candidate in `draft` state. Step order is preserved, content is bounded, and provenance points to the source task and completion episode.
- Candidate identity includes the normalized procedure content digest, so changed workflows stage a distinct revision rather than silently mutating an existing draft.
- Extraction never promotes or activates a procedure. Existing replay, regression and independent-review gates remain mandatory.
- Explicit forget creates a source tombstone keyed to the task procedure source, preventing the background worker from recreating the forgotten draft. Single-step tasks do not become procedures.

## Repeated strategy consolidation

- Added a second, stricter consolidation pass that groups completed workflows by exact normalized ordered steps and project scope.
- A shared procedure draft is staged only after the same workflow appears in at least three distinct completed tasks. One-off procedures remain available as task-specific evidence drafts; repeated-strategy drafts represent cross-task recurrence.
- Provenance records the distinct task and completion-episode references plus the consolidation rule. Stable content-derived identity makes the pass idempotent; project boundaries are never merged.
- This remains draft-only and does not imply statistical causality or correctness. Replay, regression and independent review are still required before activation.
- Candidate identity includes both the normalized strategy digest and a digest of the supporting task-ID set. When new independent evidence appears, consolidation stages a new immutable evidence snapshot instead of colliding with an older candidate whose provenance differs.


## Анализ готовности и последние изменения (2 января 2027)

- Повторная консолидация стратегий покрыта тестами на минимальное число независимых задач, идемпотентность, изоляцию проектов, новый evidence snapshot и валидацию аргументов. Provenance в тесте читается из фактического storage-поля `provenance_json`; CI ранее выявил несовпадение тестового ожидания с контрактом хранения, исправление внесено.
- Проверка audit hash-chain уже существовала и покрыта обычными integrity-тестами. Дополнительно закрыт fail-open edge case: повреждённый JSON в audit details теперь возвращает `False`, а не выбрасывает исключение; добавлен regression test на malformed payload.
- Head commit: `0f4fd6a02871c84464f24cda4752580924ce95d0`. GitHub Actions run `53297596572` на момент обновления находится в процессе; JavaScript/Ruff/Python/PowerShell результаты для этого head ещё не подтверждены.
- Предыдущие запуски на промежуточных commit были отменены новыми push и не считаются успешной проверкой. Локальные Windows проверки не запускались.
- PR #16 остаётся Draft; `main` не изменялась и merge не выполнялся.

## Повторная проверка CI и исправление форматирования процедур (2 января 2027)

- Полный GitHub Actions run `53297662296` на commit `89b445573364f46bfb9e2900853d3b36de6b71b4` завершился **FAIL**: 380 тестов, 1 failure, 25 skipped. JavaScript syntax и Ruff прошли; Python unit tests упали, PowerShell parsing был пропущен из-за остановки job.
- Причина: в `strategy_consolidation.py` строковые разделители были записаны как литералы `"\\n"` и `"\\0"`, поэтому procedure content содержал символы обратной косой черты вместо переносов строк, а digest использовал буквальный текстовый разделитель. Это не косметическая ошибка теста — она искажала сохраняемый SOP и канонизацию последовательности.
- Исправлено в commit `235a2e6af6c289a35ab66d730ed53e1e18591944`: используются настоящие newline/NUL-разделители Python. Существующий regression test проверяет точное содержимое процедуры с реальными переносами строк.
- Новый CI run для исправленного head: `53298070832` (push) и `53298075043` (pull_request), оба **in progress** на момент обновления. Итоговый статус ещё не подтверждён.
- Последовательность CI теперь подтверждает, что checkout, Python setup, установка зависимостей, JavaScript syntax и Ruff прошли на предыдущем head; полный Python suite выявил указанную ошибку. Нельзя считать текущий head зелёным до завершения повторного прогона.
- PR #16 остаётся Draft; `main` не изменялась. Локальный Windows release gate не запускался.


## Подтверждение CI для текущего head (2 января 2027)

- Текущий head ветки: `77ca92ef4d4e485f36e03966c0a8f8336c5707ba`.
- GitHub Actions push run `53298113640` и pull-request run `53298117434` завершились **SUCCESS** на этом head. В обоих прогонах прошли JavaScript syntax, Ruff, полный Python unit suite и PowerShell parsing.
- Это подтверждает исправление CI-дефекта сериализации повторяющихся процедур на актуальном head; предыдущий неуспешный прогон остаётся зафиксирован как историческая находка и не скрывается.
- Локальный Windows release gate по-прежнему не запускался в этой сессии. PR #16 остаётся Draft; `main` не изменялась и merge не выполнялся.


## Оценка общей готовности (2 января 2027)

**Ориентировочная готовность проекта когнитивной памяти: 50%.** Это оценка завершённости согласованного объёма работ, а не процент успешных тестов и не утверждение о production-ready состоянии. Оценка консервативная: базовая архитектура и существенная часть storage/retrieval уже реализованы, но runtime governance, controlled migration, полноценный sleep learning, operator tooling и recursive harness пока не закончены.

| Направление | Готовность направления | Что уже есть | Что блокирует завершение |
|---|---:|---|---|
| Архитектурный аудит и целевая спецификация | 70% | Аудит legacy memory, схема слоёв, threat/privacy boundaries, миграционный план | Полный аудит всех API/worker paths и сверка всей legacy data lifecycle |
| Foundation / episodic / semantic / procedural storage | 80% | SQLite schema v8, owner/project scope, provenance, temporal validity, episodes, causal links, candidates, procedure versions | Полный entity resolution/conflict model, production migration and lifecycle hardening |
| Hybrid retrieval | 70% | FTS5/BM25, lexical, optional dense vectors, one-hop graph expansion, trace, chat integration | Empirical calibration, broader graph retrieval, retrieval benchmarks/utilization metrics |
| Governance / evaluation / safety | 50% | Hash-chain audit, tombstones, fail-closed reviewer, immutable evidence artifacts, three-gate promotion service | Production-bounded adapters, protected regression corpus, full trust/poisoning/anomaly policy and observability |
| Consolidation / learning | 50% | Episodic capture, draft-only source learning, task procedure extraction, repeated strategy consolidation | Fast/slow loop orchestration, conflict-aware distillation, scheduled sleep consolidation, end-to-end validation |
| Operator UI / observability | 35% | Candidate/episode views, retrieval debugger, forget/reject actions, candidate relationship inspector | Interactive graph view, audit/security panels, promotion/version lifecycle UX, metrics dashboards |
| Controlled legacy migration | 10% | Read-only inventory/dry-run and mapping/rollback plan | Idempotent import, verification, shadow rollout, cutover and rollback rehearsal |
| Parameter learning / PEFT / recursive harness | 0–10% | Requirements and safety boundaries documented | Isolated training pipeline, held-out evaluation, anti-regression and harness patch workflow |

Процент нельзя читать как «память уже безопасна и автономна на 50%». Ключевой release gate остаётся закрытым до подключения production evaluator/reviewer adapters с лимитами ресурсов, защищённого regression corpus, полной проверки удаления/изоляции и controlled migration. Автоматическое повышение кандидатов в фоне отключено.

### Новое в Knowledge Graph UI

- Добавлен owner-scoped GET /cognitive-memory/candidate-links?candidate_id=....
- В карточках кандидатов появилась кнопка просмотра входящих/исходящих связей; названия связанных кандидатов выводятся через textContent, неизвестные/удалённые ID отображаются как ID.
- Это инспектор связей, а не полноценная визуальная карта графа. Полноценный интерактивный Knowledge Graph остаётся незавершённым.

- Добавлен HTTP integration regression `tests/test_cognitive_api.py`: проверяет owner-scoped выдачу связей и отказ в раскрытии чужого candidate ID; отдельный unit test проверяет read-only поведение без cognitive schema.
