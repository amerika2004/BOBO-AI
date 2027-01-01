# BoboAI Memory and Autonomous Learning — Technical Requirements

**Status:** proposed requirements / implementation contract  
**Version:** 1.0  
**Parent design:** [Memory and Learning Architecture](../architecture/MEMORY_AND_LEARNING_ARCHITECTURE.md)

## 1. Objective

Replace the current fragmented memory-learning behavior with a coherent, testable system that can remember relevant context, acquire sourced knowledge, learn reusable procedures from verified task outcomes, and improve its own policies through controlled experiments.

This specification does not claim access to or reproduce private OpenAI implementation details. It defines a practical local-first design for BoboAI.

## 2. Current implementation baseline to preserve or migrate

The repository currently contains these concepts and entry points (verify exact signatures before implementation):
- `jarvis.memory.suggestions`: dialogue-derived memory suggestions and review.
- `jarvis.learning`: learning candidates, task/page proposal and review.
- `jarvis.automatic_learning`: periodic background consolidation.
- `jarvis.api`: `/memory/suggestions`, `/learning/collect`, `/learning/review`, research ingestion and worker startup.
- SQLite database configured by `JARVIS_MEMORY_DB`, defaulting to `data/jarvis.sqlite3`.
- Task records and task-step results used as learning inputs.

Existing data must be migrated without silently dropping user memories, source evidence, task history or review decisions. Do not assume all records are valid or trusted.

## 3. Functional requirements

### FR-001 Typed memory
The system MUST distinguish episodic, semantic, procedural, preference, project-state and document-source records.

### FR-002 Ownership
Every user-specific record MUST be scoped to an owner. Every read, update, delete, retrieval and background job MUST enforce owner isolation.

### FR-003 Provenance
Every durable knowledge item MUST have source type, source ID, evidence, observation time, extractor version and verification state. Missing provenance MUST be represented explicitly, not fabricated.

### FR-004 Candidate lifecycle
Candidates MUST support:
`candidate -> pending_review -> accepted | rejected | quarantined`.
Accepted records may later become `superseded` or `expired`. State transitions MUST be validated and audited.

### FR-005 Review
Users MUST be able to inspect the original evidence, accept, edit, reject, merge, pin, expire and delete a memory. Bulk destructive actions require confirmation.

### FR-006 Retrieval
Retrieval MUST filter by owner, status, scope and validity before ranking. It MUST support lexical and semantic retrieval, with a deterministic fallback if embeddings are unavailable.

### FR-007 Context budgeting
Context assembly MUST enforce a token budget and return the IDs and provenance of memories included. It MUST prioritize current user instructions and active project context.

### FR-008 Contradiction handling
The system MUST distinguish duplicate, compatible, contradictory and superseding claims. Low-confidence conflicts MUST be queued for review, not automatically deleted.

### FR-009 Dialogue ingestion
Dialogue extraction MUST support Russian, English and Georgian. Language-specific extraction quality MUST be evaluated independently. Explicit questions, hypothetical examples and quoted third-party text MUST not be stored as user facts without supporting evidence.

### FR-010 Research ingestion
Web and document claims MUST preserve exact source URL/document identity and quote/chunk location. External content MUST be treated as untrusted data. Source reputation and corroboration MUST be separate from model confidence.

### FR-011 Task experience
Task traces MUST capture acceptance criteria, tool observations, diffs/artifacts, test results, errors, final status and user feedback. Only verified outcomes may be promoted as reusable procedures.

### FR-012 Failure learning
Failed tasks MUST be available for root-cause analysis. A hypothesis MUST remain labelled as a hypothesis until supported by reproducible evidence.

### FR-013 Scheduler
The background worker MUST be idempotent, bounded, cancellable, observable and safe across restarts. It MUST use database locking/leases to prevent duplicate concurrent processing.

### FR-014 Budgets
Each learning cycle MUST enforce configurable limits for batch size, wall-clock time, model calls and tokens.

### FR-015 Audit
Every automated decision MUST record policy version, reason code, source candidate, resulting record and timestamp.

### FR-016 Self-improvement experiments
The system MUST store experiment proposals, baseline metrics, candidate metrics, artifact hashes, approval status and rollback target. Production activation MUST be gated.

### FR-017 No silent weight training
The UI and logs MUST clearly distinguish memory updates, prompt/routing updates, adapter training and full model fine-tuning. A training claim requires a recorded training run and artifact.

### FR-018 Privacy
Secrets, credentials, access tokens and sensitive personal data MUST be excluded or quarantined according to policy. No conversation data may be sent to a remote model/training service without explicit opt-in.

### FR-019 Backup and restore
The system MUST support consistent backup, integrity check and restore tests. Migrations MUST preserve a recoverable pre-migration backup.

### FR-020 Explainability
For every retrieved memory, the system MUST be able to explain source, status, trust, scope and retrieval reason without exposing unrelated records.

## 4. Proposed data model

Use normalized relational tables; exact naming may follow existing conventions.

### memory_records
- id (PK)
- owner_id
- memory_type
- scope_type / scope_id
- subject
- predicate
- content
- normalized_content
- language
- confidence
- trust_level
- verification_state
- status
- valid_from / valid_until
- created_at / updated_at / last_used_at
- supersedes_id
- metadata_json

### memory_sources
- id (PK)
- owner_id
- source_type
- source_ref
- source_version
- uri_or_document_ref
- content_hash
- observed_at
- title
- extractor_name / extractor_version
- metadata_json

### memory_evidence
- id (PK)
- memory_id
- source_id
- quote_or_observation
- locator_json
- evidence_hash
- created_at

### memory_relations
- id (PK)
- owner_id
- left_memory_id
- relation_type (supports, contradicts, duplicates, supersedes, related_to)
- right_memory_id
- confidence
- status
- created_at

### memory_events
Append-only audit log:
- id, owner_id, memory_id, event_type, actor_type, actor_id, policy_version, reason_code, details_redacted_json, created_at.

### task_experiences
- id, owner_id, task_id, goal, acceptance_criteria_json, environment_json, trace_ref, outcome, verified, user_feedback, created_at.

### procedures
- id, owner_id, title, description, preconditions_json, steps_json, success_criteria_json, failure_modes_json, version, status, confidence, created_at, updated_at.

### learning_cycles
- id, started_at, finished_at, status, worker_id, items_seen, accepted, rejected, quarantined, errors, model_calls, tokens_used, policy_version.

### improvement_experiments
- id, title, hypothesis, baseline_version, candidate_version, dataset_ref, metrics_json, artifact_hash, status, approval_actor, rollback_ref, created_at.

Existing tables may be retained and extended through migrations. Avoid destructive table replacement.

## 5. API requirements

Provide authenticated, owner-scoped endpoints (names can be adapted to existing API conventions):
- `GET /memory` — list/filter memories.
- `GET /memory/{id}` — details with provenance and relations.
- `POST /memory` — create a user-confirmed memory.
- `PATCH /memory/{id}` — edit or change scope/status.
- `DELETE /memory/{id}` — delete with audit and confirmation semantics.
- `POST /memory/{id}/review` — accept/reject/merge/quarantine.
- `GET /memory/search?q=...` — hybrid retrieval preview.
- `GET /learning/status` — worker and queue metrics.
- `POST /learning/run` — request a bounded cycle; must enforce permission and rate limits.
- `GET /learning/cycles` — inspect cycle reports.
- `GET /learning/experiments` and experiment detail endpoints.
- `POST /learning/experiments/{id}/approve` — explicit approval gate.

Do not expose internal unrestricted database operations through the API.

## 6. Non-functional requirements

- Python 3.12 compatibility.
- SQLite WAL mode where appropriate, short transactions and explicit busy timeout.
- Schema migrations are versioned and tested.
- Background tasks never hold database transactions during model/network calls.
- Indexing is asynchronous and recoverable.
- All operations have bounded input sizes and timeouts.
- Graceful shutdown and restart recovery.
- No mandatory cloud dependency.
- Embedding model failure must not disable lexical retrieval.
- All logs are structured and redact secrets.
- Performance targets must be measured on the user's i7-4790 / RTX 3060 12 GB / 32 GB RAM machine before being finalized.

## 7. Acceptance criteria

The system is acceptable only when all criteria pass:

1. Two owners cannot retrieve or mutate each other's memories, including through search and background jobs.
2. A candidate can be traced to exact source evidence.
3. Re-ingesting the same source is idempotent.
4. A contradictory candidate is flagged and does not silently overwrite an accepted memory.
5. Expired and superseded memories are excluded from default retrieval.
6. Retrieval returns relevant records under a strict token budget and includes memory IDs for audit.
7. Russian, English and Georgian extraction benchmarks report precision/recall separately.
8. Task procedures are not promoted from unverified completion events.
9. Worker restart does not duplicate decisions or corrupt records.
10. A failed learning cycle is visible and retryable.
11. No model-weight update can enter production without an experiment record and explicit approval.
12. Backup restore reproduces memory counts and referential integrity.
13. Existing tests pass, new tests cover migrations and access boundaries, and CI passes.
14. The old database is preserved and migration is reversible or has a verified backup/restore route.

## 8. Definition of done

Implementation is not complete when tables or endpoints merely exist. It is complete when:
- migrations are applied and tested against a copy of a real database;
- all old data is accounted for;
- retrieval demonstrably uses relevant memories;
- multilingual tests pass declared thresholds;
- autonomous cycles are observable and bounded;
- privacy/security tests pass;
- benchmarks show measurable improvement;
- documentation, UI and operational commands are synchronized.
