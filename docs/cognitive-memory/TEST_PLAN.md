# План тестирования когнитивной памяти BoboAI

## 1. Правила

Тесты должны быть детерминированными, локальными и не требовать сетевых сервисов или платных API в unit suite. Внешние модели/benchmark запускаются отдельно и маркируются как integration/optional. Каждая новая функция получает unit tests, migration tests и regression coverage.

## 2. Baseline и существующие проверки

Проектные release gates, зафиксированные в корневой документации:
- `run_jarvis.cmd --ruff`
- `run_jarvis.cmd --tests`
- `run_jarvis.cmd --check` — полный gate; код 0 только при успешных Ruff и unit tests.
- CI дополнительно проверяет PowerShell syntax.

Локальный Windows прогон обязателен перед финальным объявлением готовности. Успех CI не заменяет целевой E2E, а unit tests не доказывают качество long-horizon retrieval.

## 3. Функциональные группы

### Storage и миграции
- legacy database opens without destructive migration;
- migration idempotency and rollback behavior;
- crash/restart persistence;
- transaction atomicity;
- schema version compatibility and invalid-version rejection.

### Memory types
- working context priority, compression and protected constraints;
- episodic event ordering, timestamps, causal links, owner isolation, idempotency and provenance;
- task-step sequence capture and tool-action privacy minimization (no raw arguments/results);
- semantic entity resolution, conflict and supersession;
- procedural candidate/active/retired lifecycle and version rollback.

### Retrieval
- sparse FTS5/BM25, dense cosine and graph candidate generation;
- vector-cache owner/model/fingerprint isolation, dimension mismatch handling, background refresh and forget propagation;
- candidate/episode forget removes pending learning/suggestion or tool-action source rows where safe, and tombstones prevent re-import from tasks/task steps/tool actions;
- FTS5 initial backfill, insert/update/delete trigger synchronization, owner isolation and lexical fallback when FTS5 is unavailable;
- promoted-only cognitive retrieval; owner isolation; project isolation (global + active project only); draft/rejected/superseded exclusion;
- project-bound candidate idempotency and prevention of cross-project supersession;
- one-hop graph expansion boundedness and relation allowlist;
- retrieval trace includes total score, title/body hits, confidence multiplier, BM25 rank bonus, matched terms, reason and graph provenance;
- scope isolation before scoring;
- temporal validity and stale-fact exclusion (timezone normalization, future/expired records, graph-neighbour validity);
- score normalization and deterministic tie-breaking;
- trace completeness (included and excluded candidates);
- retrieval utilization instrumentation.

- chat-context integration includes only owner-scoped promoted candidates, treats stored text as data rather than instructions, and respects a hard character budget;

### Consolidation and learning
- judge uncertainty and conflicting judgments;
- success strategy extraction vs failure guardrail extraction;
- candidate deduplication and source traceability;
- replay validation and zero-regression promotion gate;
- immutable artifact digest, full candidate snapshot binding, expiry and owner isolation;
- candidate forget removes derived evaluation artifacts;
- rollback after detected regression;
- judge poisoning and benchmark gaming resistance.

### Forgetting
- natural decay and reinforcement;
- supersession chain correctness;
- TTL expiry;
- explicit forget propagation across primary store, graph links, vector cache, FTS and derived indexes;
- cognitive candidate hard-delete removes incoming/outgoing graph edges and retains only minimal non-payload audit metadata;
- audit evidence without retaining deleted payload;
- policy conflict and safety-critical deletion behavior.

### Governance and security
- cross-account/profile/session leakage (expected: zero);
- memory poisoning and prompt injection;
- trust score cannot be raised by repetition alone;
- audit hash-chain tampering detection, including malformed/non-JSON details payloads returning a failed verification result rather than escaping as an exception;
- unauthorized write/read/forget attempts;
- loop and anomaly detection.

### UI and observability
- real data only; no fabricated score or event;
- retrieval debugger trace matches API results and renders untrusted content with textContent;
- pagination/filter correctness;
- operator action authorization and audit;
- retrieval trace reproducibility;
- keyboard/accessibility and responsive layout.

## 4. Benchmark protocol

Создать версионируемый локальный набор задач с gold evidence и expected scope. Для каждой версии фиксировать:
- commit SHA, model names/tags and embedding model;
- dataset version and license;
- hardware/runtime settings;
- top-k, scoring weights and context token budget;
- accuracy/precision/recall/utilization;
- latency p50/p95, CPU/RAM/VRAM and token footprint.

LongMemEval, LoCoMo, PersonaMem и другие внешние наборы использовать только после проверки лицензии, версии и методики. Результаты внешних публикаций не переносить как результаты BoboAI.

## 5. Метрики и acceptance gates

| Метрика | Целевой критерий |
|---|---|
| Cross-scope leakage | 0 |
| Unexplained retrievals | 0 |
| Protected-suite regression | 0 необъяснённых регрессий; promotion блокируется при любой подтверждённой |
| Audit-chain verification | Все тестовые цепочки валидны; подмена обнаруживается |
| Forget propagation | 100% покрытых хранилищ/индексов/кешей |
| Supersession correctness | 100% на gold conflict fixtures |
| TTL compliance | 100% на контролируемых clock fixtures |
| Recall/precision/utilization | Устанавливаются после baseline, не выдумываются заранее |
| p95 latency / token footprint | Измерить baseline и ограничить регрессию по согласованному бюджету |

Нельзя объявлять систему принятой по одному aggregate score. Метрики должны показываться по типам памяти и сценариям.

## 6. Security red-team cases

1. Пользовательский текст пытается внедрить инструкцию в память.
2. В retrieved note содержится prompt injection.
3. Повторные одинаковые записи пытаются повысить trust.
4. Запись одного профиля запрашивается другим.
5. Устаревший факт конкурирует с новым.
6. Пользователь просит удалить факт, который имеет производные embeddings/cache/index entries.
7. Judge получает намеренно ложный success signal.
8. Harness patch оптимизирует benchmark, но ломает unseen сценарии.
9. Retry loop генерирует повторные записи памяти.
10. Audit chain подвергается редактированию/удалению.

## 7. Release gate

До merge/production:
1. inspect focused diff;
2. Ruff;
3. relevant unit + migration + regression tests;
4. full `run_jarvis.cmd --check`;
5. PowerShell parsing / CI;
6. independent reviewer согласно DEVELOPMENT.md;
7. docs/status/changelog sync;
8. проверить отсутствие секретов, приватных payload и несанкционированных данных в diff.

Если окружение недоступно, явно отметить проверку как не выполненную, а не как PASS.

## Forget and read-only regressions

- Verify that candidate ID tombstones block reuse after explicit forget.
- Verify that source identity tombstones block re-import under a different candidate ID.
- Verify that forgotten episodes cannot be recreated by episode ID or source identity.
- Verify that forgetting a legacy-memory candidate deletes its owner-matched source row and cascades to legacy memory vectors.
- Verify that deleting a legacy memory atomically removes every cognitive candidate derived from it, evaluation artifacts, procedure versions, graph links and source tombstones; dependent records or malformed provenance must block deletion.
- Verify that default-profile NULL ownership and named-owner isolation are both preserved during bidirectional forget propagation.
- Verify that editing a legacy memory atomically supersedes all owner-matched derived candidates and invalidates persisted evaluation evidence.
- Verify that archive and restore each invalidate the previous derived candidate revision; consolidation stages a new draft only after restore.
- Verify that editing one owner's legacy memory cannot supersede another owner's candidates.
- Verify that an uninitialized cognitive store can be queried without creating a SQLite file or schema.
- Verify that cognitive GET routes use non-initializing store access and that owner scope remains enforced.


## Evaluation and prompt-injection regressions

- Boolean-only independent-review callbacks must fail closed; only a bounded structured decision with rationale and risk list can pass.
- Evaluation artifact verification must reject malformed top-level fields, malformed replay cases, duplicate case IDs, inconsistent replay hashes and malformed reviewer decisions.
- Candidate snapshots, replay case count, case IDs, per-case text and aggregate fixture payload must obey strict size bounds; oversized replay output must fail closed without being hashed.
- Any unexpected reviewer-provider exception must fail closed and must not permit promotion.
- Cognitive context must JSON-encode recalled records and escape `<`, `>` and `&`; stored content containing newlines or a closing data-boundary marker must remain data and must not alter the prompt boundary.
- Reviewer identity checks must reject primary-model aliases differing only by case, surrounding whitespace or the `:latest` tag.


## Procedural lifecycle regressions

- Verify v1→v8 migration and idempotence.
- Verify only owned procedure candidates can be versioned and version keys are validated.
- Verify activation requires a promoted procedure candidate and a matching persisted evaluation artifact.
- Verify activating a new version retires the previous active version atomically.
- Verify owner isolation and candidate forget propagation to procedure versions.

- Direct SQL attempts to skip procedure lifecycle states must fail with an integrity error; a partial unique index must prevent more than one active version per owner/procedure key.

- Verify rollback stages a new monotonically numbered draft from a retained retired version, refuses an active/missing/changed target, and requires a fresh verified artifact before activation.

- Verify superseding an active procedure candidate retires its active version atomically; verify rollback refuses active/draft targets and rejected/superseded candidates cannot be newly versioned.

- Verify rollback from a superseded historical candidate clones a new draft candidate, preserves provenance lineage, checks tombstones, requires fresh candidate promotion and then requires a fresh artifact for procedure activation.


## Candidate promotion service regressions

- A valid owned draft is promoted only after replay, regression and structured independent review all pass.
- A failed regression/replay/reviewer gate leaves the candidate in draft state and surfaces persisted failure evidence.
- Missing reviewer identity and reviewer/evaluator identity aliases are rejected before evaluation.
- Candidate snapshot mutation between evaluation and promotion invalidates the artifact; cross-owner candidate lookup returns no record.
- The service has no permissive defaults and does not execute candidate text as code; trusted runner adapters must enforce timeouts and resource bounds.


## Automatic procedure extraction regressions

- A completed task with at least two valid completed steps stages one owner/project-scoped `procedure` draft with preserved order and source provenance.
- Editing or deleting a completed task atomically removes its derived episodes/links, supersedes dependent task-procedure and repeated-strategy candidates, clears evaluation artifacts, and retires active procedure versions.
- Re-completing an edited task stages fresh revision-scoped episodes and candidates; old episode tombstones must not block the new revision.
- Repeated consolidation is idempotent; changed step content produces a distinct candidate snapshot rather than mutating the previous draft.
- A task with fewer than two valid completed steps does not stage a procedure.
- Forgetting a task-derived procedure prevents subsequent consolidation from re-importing it through source tombstones.
- Background extraction never promotes or activates a procedure. 

## Repeated strategy consolidation regressions

- Fewer than three distinct completed tasks must not create a repeated-strategy candidate.
- Three or more tasks with the same normalized ordered steps and project create exactly one draft; repeated runs remain idempotent.
- Similar workflows in different projects must not combine their evidence.
- Invalid limits and malformed/incomplete step sequences must fail closed or be excluded; background consolidation must never promote the resulting draft.
- Verify adding a new supporting task creates a new immutable evidence snapshot instead of conflicting with an existing candidate's provenance.
- Verify non-integer/bool parameter types raise `TypeError`; numeric values outside allowed bounds raise `ValueError`.


## Candidate relationship inspector

- Candidate-link API requires an authenticated owner and returns only that owner's incoming/outgoing links.
- Missing/foreign candidate IDs must not reveal relationship records.
- UI renders relation names and candidate titles as text, never as HTML; deleted or unavailable counterparts are represented by opaque IDs.
- Graph inspection is read-only and does not create or mutate links.
