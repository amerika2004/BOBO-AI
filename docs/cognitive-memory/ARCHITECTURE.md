# Архитектура реализации когнитивной памяти BoboAI

## 1. Текущая исходная точка — подтверждённый baseline

### Storage

`src/jarvis/memory/store.py` использует SQLite. Изученная схема содержит:

- `conversations`: id, owner_id, project, started/updated/ended timestamps;
- `messages`: conversation_id, role, content, created_at;
- `conversation_records`: отдельная копия сообщения для record/history path;
- `memories`: owner_id, kind, title/content, project, source, confidence, tags, created/updated timestamps, archived_at;
- `tasks`: owner_id, title/description/project/status и lifecycle timestamps;
- `tool_actions`: tool name/status, argument keys, summary, timestamp, optional conversation link.

Дополнительные таблицы создаются модулями: `memory_vectors`, `memory_suggestions`, `learning_entries`, `learning_decisions`. Схема мигрируется additive SQL при инициализации; отдельный versioned migration registry в проверенном store не обнаружен.

Типы `memories.kind`: `long_term`, `project`, `knowledge`, `experience`. Это смешанные категории, а не полноценная когнитивная онтология: first-class episodes, entities/relations и procedural strategies не представлены отдельными контрактами.

### Context and retrieval

- `context.py` проверяет conversation owner и project, затем вызывает legacy memory retrieval, community style/shared context, bounded owner- and project-scoped promoted cognitive recall и optional project source context. Cognitive recall помечает stored content как данные, а не инструкции; draft/rejected/superseded candidates не попадают в prompt.
- `retrieval.py` ранжирует legacy memories по lexical token overlap (title/metadata/body), preference boost и optional cosine similarity. Отдельный `CognitiveMemory.retrieve_promoted()` добавляет FTS5/BM25 + title-weighted lexical + optional dense cosine retrieval для когнитивных кандидатов: только active promoted records, owner-scoped candidate index с transactional triggers, deterministic ranking, score-component/matched-term/BM25 trace и один ограниченный graph hop по `related_to`/`supports`/`derived_from`. При отсутствии FTS5 используется lexical fallback. Это подключено к chat context отдельным bounded formatter; dense recall использует owner/model/fingerprint-scoped vector cache с async batch refresh. Calibrated fusion weights и benchmark-based tuning остаются будущей работой.
- `semantic.py` хранит vectors в SQLite по memory_id/model/fingerprint; query embeddings рассчитываются через configured client. Недостающие vectors строятся background daemon thread, батчами по 8. Ошибка откладывает повтор на 300 секунд.
- `memory_context` имеет default budget 2400 символов. Это bounded context formatting, но не tokenizer-aware token budget.
- `project_index.py` использует отдельную SQLite базу для файлов/chunks/hash. Refresh обнаруживает изменения и удалённые файлы; `project_semantic.py` хранит chunk vectors отдельно и объединяет lexical и semantic ranking через reciprocal-rank fusion. Это полезный retrieval-паттерн, но он не предоставляет knowledge graph или causal memory.
- Project source index — отдельный домен. Его данные не должны автоматически считаться персональными фактами или procedural strategies.

### Learning/consolidation

- `learning.py` сохраняет кандидаты web/task в `learning_entries` с owner, fingerprint, kind, source_type/ref/title, evidence, observed_at, status, memory_id и review timestamps.
- Ручное принятие требует явного `confirmed=True`; вставка memory и смена статуса выполняются внутри транзакционного session.
- `suggestions.py` создаёт dialogue candidates из явных пользовательских формулировок/LLM extraction и проверяет точную quote substring. `review_suggestion` выполняет owner/pending check, создание или обновление memory и status transition в одной транзакции `BEGIN IMMEDIATE`; конкурентный regression test подтверждает, что два одновременных accept дают ровно одну запись.
- `automatic_learning.py` запускается из API startup и повторяет consolidation примерно каждые 60 секунд. В рабочей ветке он больше не auto-accept: completed tasks и их ordered completed steps записываются как linked episodes, tool_actions становятся privacy-minimized episodes, pending source-backed knowledge и dialogue suggestions становятся draft candidates. Worker не выполняет promotion; для него ещё предстоит построить отдельный evaluator/replay pipeline.
- В изученных модулях не обнаружено parameter-level fine-tuning, PEFT/LoRA, held-out replay pipeline или sleep scheduler с отдельным validation report.

### API и UI

- `api.py` содержит endpoints для memory list/page/create/update/delete/archive, suggestions/review, learning list/collect/review, project index refresh/stats и task lifecycle. В рабочей ветке добавлены owner-scoped GET endpoints `/cognitive-memory/episodes` и `/cognitive-memory/candidates`, а также POST reject для draft candidates и GET `/cognitive-memory/episode-links` и `/cognitive-memory/retrieve` для owner-scoped episode graph edges и retrieval trace. Learning UI показывает эпизоды/кандидаты, task/tool event types и causal-link counts, а также позволяет отклонить draft. Promotion endpoint намеренно отсутствует в HTTP API. Внутренний promotion path теперь требует persisted artifact ID и проверяет candidate snapshot; добавлен внутренний `CandidatePromotionService`, который связывает injected replay/regression/independent-review adapters с persisted artifact и существующим atomic promotion gate; runtime wiring, protected regression corpus и timeout/resource policy adapters остаются незавершёнными.
- `interface/index.html` содержит базовые Memory и Learning views: поиск, тип, архив, счётчик, project index refresh и фильтр learning status. Полноценные Memory Explorer, Knowledge Graph и Consolidation/Audit panels в просмотренной разметке не обнаружены; базовый Retrieval Debugger показывает BM25/lexical score, matched terms и graph provenance.
- Полный аудит авторизации, каждого handler branch и frontend JS ещё не завершён. Наличие owner-scoped store не заменяет проверку HTTP auth boundary.

## 2. Целевая декомпозиция

| Домен | Ответственность | Существующая точка интеграции |
|---|---|---|
| Working context | Token budget, приоритеты, компрессия | memory/context.py |
| Episodic | События, tool outcomes, causal links | store.py + task lifecycle; требуется отдельная модель |
| Semantic | Факты, сущности, отношения, версии | memories + будущие entity/relation contracts |
| Procedural | Версионированные стратегии и guardrails | новый слой; learning candidates нельзя автоматически считать активными |
| Retrieval | Sparse+dense+graph, score и trace | retrieval.py + semantic.py |
| Consolidation | Judge, extraction, validation, promotion | learning.py + automatic_learning.py (требуется redesign) |
| Governance | Scope, trust, provenance, audit, forgetting | store.py + отдельные сервисы |
| Observability | Метрики и retrieval traces | API + UI |

## 3. Выявленные архитектурные gaps и риски

1. **Promotion safety:** legacy auto-promotion отключён в рабочей ветке. Независимый replay/regression/critic pipeline ещё не реализован, поэтому drafts остаются drafts.
2. **Temporal semantics:** cognitive candidates теперь поддерживают timezone-normalized `valid_from`/`valid_until`, а retrieval исключает ещё не вступившие в силу и истёкшие записи. Legacy memory record по-прежнему не имеет temporal validity; supersession/contradiction governance требует расширения.
3. **Episodic semantics:** tool_actions теперь превращаются в отдельные privacy-minimized episodes с tool name/status/argument-key metadata/summary digest; ordered task steps получают causal `followed_by` links. Raw tool arguments и summary не копируются.
4. **Procedural memory:** отдельного versioned skill/strategy store не обнаружено.
5. **Retrieval observability:** нет подтверждённого per-result score breakdown/retrieval trace; текущие веса/порог эвристические.
6. **Context budget:** бюджет символов, а не tokenizer-aware token budget.
7. **Governance:** owner filtering есть в основных queries, но все auxiliary tables/background worker и cross-profile paths требуют отдельного security audit.
8. **Forget propagation:** hard delete legacy memory и её cognitive candidates owner-scoped и атомарен. Edit/archive также атомарно supersede все derived draft/promoted candidates, удаляют привязанные evaluation artifacts и аудируются; каждая новая source revision получает отдельный draft ID, поэтому restore не реактивирует старое доказательство. Открыты conversation_records, community copies, non-SQLite caches/exports и полная cross-store forget policy.

## 4. Рекомендуемая стратегия

- Сначала сохранять SQLite как локальный источник истины; не вводить Postgres/Qdrant без измеренного bottleneck.
- Не дублировать project index и personal memory: это разные домены с разными scope и политиками.
- Все новые схемы версионировать; миграции должны быть идемпотентны и проверяться на legacy fixtures. Cognitive schema v8 использует последовательные записи `cognitive_schema` и upgrade path v1→v2→v3→v4→v5→v6→v7→v8; v2 добавляет DB trigger для candidate links, v3 — temporal validity (`valid_from`/`valid_until`), v4 — project scope, v5 — owner-scoped causal/temporal episode links, v6 — owner/model/fingerprint-scoped candidate vector cache с delete propagation, v7 — hashed tombstones для explicit forget propagation, v8 — owner-scoped procedural version lifecycle с immutable evaluation evidence и rollback через создание новой версии.
- Все retrieval-запросы должны принимать явный scope, а не полагаться на фильтрацию только в UI.
- Разделить scoring и hard authorization filters. Высокий similarity не может вернуть запрещённую запись.
- Процедурные записи хранить отдельно от фактов и требовать promotion gate.
- Audit events проектировать так, чтобы они не копировали чувствительное содержимое без необходимости.
- Обеспечить атомарность между статусом задачи, AgentResult и событием консолидации там, где они связаны.

## 5. Потоки данных

### Capture
Input/tool outcome → normalized event → provenance/scope validation → episodic store → audit event.

### Recall
Request + owner scope → active promoted candidates → temporal validity filter → FTS5/BM25 + title-weighted lexical matching (or lexical fallback) → optional one-hop graph expansion → deterministic scoring → explainable result trace → bounded chat-context formatting. Dense vectors are cached and fused with sparse results; score calibration and benchmark-based weight tuning remain future work.

### Learn
Completed task → episode set → judge → distilled candidate → validation/replay → promotion → active procedural/semantic store.

### Forget
User/policy request → authorization → resolve dependent records → tombstone/supersession as policy requires → delete/refresh caches and indexes → audit completion.

### Sleep
Schedule/threshold → select eligible episodes → consolidate/dedupe/conflict check → replay suite → publish safe memory changes. Parameter training is separate and disabled until its own approval gate.

## 6. Нефункциональные требования

- Local-first, Windows-compatible, Python 3.12.
- Не добавлять обязательные платные API.
- Ограничивать CPU/RAM/VRAM и длительность фоновых работ.
- Не блокировать интерактивный чат длительной консолидацией.
- Все фоновые операции имеют cancellation, timeout, bounded batch и status.
- Crash recovery и повторный запуск должны быть идемпотентны.
- Логи не должны раскрывать секреты или приватное содержимое.
- Adapter boundaries не должны привязывать доменную модель к конкретному LLM framework.

## 7. Миграционный подход

1. Снять schema/code baseline и сохранить исходные пользовательские данные для контролируемой миграции; runtime legacy semantics не являются целью совместимости.
2. Ввести контракты и миграции additive-first.
3. Добавить тесты совместимости существующих баз.
4. Переключать чтение/запись поэтапно, без двойного источника истины.
5. Сравнивать retrieval на фиксированном dataset.
6. Удалять legacy путь только после доказанной эквивалентности и отдельного решения.

## 8. Решения, которые нельзя принимать до baseline

- Замена SQLite на Postgres/Qdrant/graph DB.
- Изменение embedding model или размерности существующего индекса.
- Автоматическое удаление или массовая миграция пользовательских memories.
- Автоматическая запись процедур в активный scaffold.
- Дообучение весов основной модели.

## Persisted evaluation and promotion boundary

The internal evaluation path is:

1. Build a canonical snapshot of candidate identity, kind, title, content, provenance, confidence and temporal validity.
2. Run bounded replay fixtures against that exact snapshot.
3. Run the protected regression suite through a trusted local adapter.
4. Request a structured decision from a separately configured Ollama reviewer model. If the reviewer route resolves to the primary model (including the obvious :latest alias), the critic fails closed.
5. Persist an artifact containing the candidate hash, case outcome hashes, evaluator/reviewer identities, the reviewer's structured rationale and risks, strict pass flags, creation/expiry timestamps and a SHA-256 digest. Material risks block the review gate even when the reviewer marks approved=true.
6. Promotion verifies the artifact digest, owner, candidate ID, full snapshot hash, expiry and all pass flags inside the same SQLite transaction as the validated/promoted state transition.

Evaluation artifact rows reject UPDATE at the database layer. The reviewer rationale and bounded risk list are included in the canonical artifact digest; any material risk blocks the independent-review gate. Evaluation input limits are enforced before callbacks: candidate snapshots up to 64,000 characters, at most 500 cases, case IDs up to 128 characters, each input/expected output up to 16,000 characters, and 1 MB combined case input/expected payload; oversized replay outputs fail the gate without being hashed. Reviewer provider exceptions fail closed. Cognitive retrieval uses an FTS5 index maintained by insert/update/delete triggers, with owner and lifecycle filters applied in SQL before results are ranked; explicit forgetting removes the FTS row in the same SQLite transaction. Forgetting a cognitive candidate deletes its legacy memory source when provenance identifies one; deleting a legacy memory through MemoryStore atomically removes every owner-scoped cognitive candidate derived from it, its graph links, evaluation artifacts, procedure versions and tombstones, while foreign-key/trigger cleanup removes derived vectors and FTS rows. Dependent cognitive records block source deletion. Legacy memory edit/archive invalidation is transactional. Completed-task edits and deletion also invalidate task-derived episodes, procedure candidates and their evaluation evidence in the same source transaction; source revisions can be consolidated again under fresh episode IDs. Repeated-strategy candidates are invalidated when any supporting task changes, and their identity includes completion-episode revisions. The HTTP API does not expose promotion or evaluation triggering. Injected replay/regression callbacks remain trusted internal adapters and must still enforce execution time/resource limits; a separate model name alone is not proof of true model independence, so production reviewer isolation and protected regression orchestration remain open acceptance gates.


### Procedural version lifecycle (schema v8)

Procedure candidates may be registered as immutable, owner-scoped version records. A procedure key has monotonically increasing integer versions. Records bind a candidate snapshot hash and, on activation, a verified evaluation artifact. Only promoted procedure candidates can activate; activation retires the previous active version atomically. Retired versions remain available for audit/history. Candidate forget removes associated procedure-version records and evaluation artifacts. This lifecycle does not yet generate procedures automatically or expose management endpoints.

The database also enforces one active version per owner/procedure key with a partial unique index, immutable version identity, and legal draft→active→retired transitions. These constraints protect the lifecycle even if a future caller bypasses the current service methods.

Rollback creates a new draft candidate copied from a retained historical snapshot, then registers a new procedure version. The new candidate must pass normal promotion and the new version requires a fresh matching evaluation artifact before it can become active. Retired history is never reactivated or mutated.


## Trusted candidate promotion service

`CandidatePromotionService` is a service-layer orchestration boundary, not an HTTP endpoint. It requires explicit replay, regression and reviewer adapters; reads the exact candidate through an owner-scoped lookup; snapshots all candidate fields that affect meaning; persists replay/regression/structured-review evidence; and calls the transactional promotion path only if all gates pass. Any failed gate leaves the candidate in draft state and raises `CandidatePromotionRejected` with the persisted evaluation result. Candidate snapshot changes between evaluation and promotion invalidate the artifact.

The service does not execute model-generated code or silently fall back to a permissive evaluator. Replay/regression callbacks are trusted infrastructure and must implement bounded execution, timeouts and resource controls. The Ollama critic must be separately configured and expose a distinct reviewer identity. Runtime wiring, a maintained protected replay/regression corpus and operational timeout policy are still required before this can be called production-ready.


## Automatic procedural draft extraction

The consolidation worker stages a `procedure` draft only when a completed task has at least two valid completed steps. It preserves the observed order, bounds each instruction and the aggregate content, scopes the candidate to the task project, and records source-task/completion-episode provenance. A digest of the normalized step sequence participates in candidate identity, allowing later changed workflows to become distinct draft revisions without mutating an existing record. This is evidence capture, not self-authorization: extraction cannot promote or activate the procedure. Source tombstones prevent a forgotten task-derived procedure from being recreated by subsequent consolidation cycles. 

### Repeated strategy discovery

In addition to task-specific procedure evidence, the consolidation worker groups completed workflows by exact normalized ordered step sequence and project. A shared strategy candidate is staged only when at least three distinct completed tasks exhibit the same sequence. Its stable owner-scoped identity is derived from the sequence and project, and provenance records the supporting task and completion-episode IDs. Project scopes are never combined. This is a conservative recurrence signal, not proof that the strategy caused success or is universally correct; it remains a draft and must pass replay, regression and independent review before activation.
Candidate identity also binds the supporting task-ID set. New evidence therefore produces a distinct immutable draft snapshot rather than attempting to mutate provenance on an existing candidate ID.
