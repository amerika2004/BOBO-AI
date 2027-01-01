# BoboAI Memory System — Migration and Validation Plan

**Status:** proposed implementation plan  
**Version:** 1.0

## 1. Safety rule

Do not replace or delete the existing SQLite database in place. The current memory system may contain user data. Migration must begin with a consistent backup and operate on a copy until validation passes.

## 2. Phased delivery

### Phase 0 — Audit and baseline
- Inspect every current memory, learning, task and conversation schema.
- Trace all writers, readers, API routes, background workers and UI consumers.
- Identify owner scoping, transaction boundaries and current retention behavior.
- Export schema and row counts; measure duplicate and orphan records.
- Capture current retrieval behavior and learning-cycle metrics.
- Add no destructive changes in this phase.

**Exit:** architecture map, schema map, baseline tests and a verified database backup.

### Phase 1 — Unified memory domain
- Introduce typed memory records and provenance entities.
- Add explicit lifecycle states and audit events.
- Implement repositories with mandatory owner scoping.
- Add migration from existing memories, learning entries and suggestions.
- Preserve original IDs where possible and retain legacy IDs in migration metadata.

**Exit:** migration test on a copied database proves no unexplained record loss and no cross-owner access.

### Phase 2 — Ingestion and review
- Replace scattered extractors with typed ingestion adapters.
- Add language-aware extraction for Russian, English and Georgian.
- Store evidence and extractor metadata.
- Add deduplication and contradiction candidates.
- Provide inspect/edit/accept/reject/merge/quarantine controls.

**Exit:** ingestion is idempotent, evidence is inspectable, uncertain claims are reviewable.

### Phase 3 — Retrieval and context assembly
- Implement hybrid lexical + embedding retrieval.
- Add owner/scope/status/validity filters before ranking.
- Add reranking, token budgeting and context provenance.
- Add retrieval preview/debug endpoint and UI.

**Exit:** retrieval benchmark demonstrates relevance and no owner leakage.

### Phase 4 — Experience learning
- Capture structured task traces, including diffs and test results.
- Separate observations, root-cause hypotheses and verified procedures.
- Promote procedures only after explicit success criteria are met.
- Add failure analysis and regression-example extraction.

**Exit:** a repeatable procedure can be retrieved and reused on a similar task; unverified outcomes are not promoted.

### Phase 5 — Autonomous consolidation
- Implement leased, bounded, idempotent scheduler.
- Add cycle reports, retry/backoff and dead-letter queue.
- Add budgets, pause/resume and per-owner fairness.
- Add source corroboration policies and stale knowledge handling.

**Exit:** restart, concurrent worker and failure-injection tests pass; cycle metrics are visible.

### Phase 6 — Controlled self-improvement
- Add experiment registry and immutable benchmark datasets.
- Test prompt, retrieval, routing and extraction changes in isolated versions.
- Compare baseline and candidate on task and multilingual benchmarks.
- Add explicit approval and rollback for production activation.
- Consider adapter/fine-tuning only after data consent, redaction and dataset governance exist.

**Exit:** candidate changes cannot silently reach production; every deployed version has metrics and rollback metadata.

## 3. Migration rules

1. Create a SQLite-consistent backup using the SQLite backup API or a safe checkpoint procedure; do not copy a live WAL database naively.
2. Verify backup integrity with `PRAGMA integrity_check`.
3. Record counts per table and owner before migration.
4. Run migrations on a copy.
5. Preserve source records and their original timestamps.
6. Mark missing provenance as `legacy_unknown`; never invent a source.
7. Preserve rejected/pending states where known.
8. Resolve duplicate IDs through explicit mapping tables.
9. Run foreign-key checks and owner-isolation tests.
10. Compare before/after counts and produce a migration report.
11. Keep the original database untouched until the new system has passed acceptance tests and the user authorizes cutover.
12. Provide a rollback command and verify it on a test copy.

## 4. Test strategy

### Unit tests
- normalization, language tags, fingerprints and lifecycle transitions;
- provenance validation;
- duplicate and contradiction classification;
- confidence and trust policy;
- owner-scoped repositories;
- token-budget accounting;
- retry and idempotency behavior.

### Integration tests
- dialogue -> candidate -> review -> durable memory -> retrieval;
- document/page -> sourced claim -> corroboration -> review;
- task trace -> verified procedure -> retrieval;
- worker cycle -> audit report;
- restart during a cycle;
- two simultaneous workers;
- database lock and model timeout failures.

### Security tests
- cross-owner ID guessing;
- prompt injection in web pages and documents;
- secret leakage through memory and logs;
- malicious or oversized metadata;
- deletion and export semantics;
- unauthorized experiment approval.

### Multilingual benchmark
Build a versioned, human-reviewed evaluation set for Russian, English and Georgian. Include:
- explicit personal preferences;
- project decisions;
- negation and corrections;
- hypothetical and quoted statements;
- mixed-language messages;
- case, tense, number and agreement variations;
- ambiguous references and pronouns;
- colloquial spelling and typos.

Measure extraction precision, recall, unsupported-inference rate, language identification accuracy, retrieval relevance and response faithfulness separately for each language. Do not publish a language as fully supported solely because the UI has a locale option.

### Operational tests
- backup and restore;
- migration rollback;
- worker pause/resume;
- resource budget enforcement;
- cold-start recovery;
- index rebuild;
- metrics and error visibility.

## 5. Rollout and rollback

Use a feature flag for the new memory pipeline. Initially run in shadow mode: compute candidates and retrieval results without changing production memory. Compare with current behavior. Then enable read-only preview, then limited writes, then full cutover after acceptance.

Rollback must restore the prior application version and database backup. Never attempt an automatic destructive downgrade of a migrated database.

## 6. Required implementation artifacts

- versioned schema migrations;
- domain models and repositories;
- ingestion adapters;
- review service and API;
- retrieval service and context assembler;
- autonomous scheduler and cycle report;
- experiment registry and evaluation runner;
- UI for memory inspection and learning status;
- multilingual benchmark data with provenance and licensing;
- backup/restore and migration commands;
- operator documentation;
- tests and CI checks.

## 7. Release gate

A release is blocked if any of the following is true:
- data loss or unexplained row-count differences;
- owner-isolation failure;
- missing provenance on newly accepted external claims;
- regression in memory retrieval or language benchmarks beyond agreed tolerance;
- unbounded worker behavior;
- secrets in logs or memory;
- no verified rollback path;
- CI or required tests fail.
