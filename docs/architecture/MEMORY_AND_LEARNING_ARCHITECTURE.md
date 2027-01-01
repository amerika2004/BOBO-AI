# BoboAI Memory, Learning and Autonomous Development Architecture

**Status:** proposed target architecture  
**Version:** 1.0  
**Language:** Russian  
**Scope:** local-first assistant memory, knowledge acquisition, learning from experience, evaluation and controlled self-improvement.

> This document is an original engineering design for BoboAI. It is inspired by user-visible capabilities of modern assistants, but it is not a description or reverse engineering of OpenAI's private internal systems. Exact proprietary implementation details are not public and are not assumed here.

## 1. Purpose and core distinction

BoboAI must become more useful over time without pretending that storing text changes a language model's weights.

The system separates five concepts:

1. **Conversation context** — short-lived messages needed to answer the current turn.
2. **Personal and project memory** — durable, user-scoped facts, preferences, decisions and project state.
3. **World knowledge** — sourced claims acquired from documents, tools and research.
4. **Procedural experience** — reusable methods, workflows, successful fixes and failure lessons.
5. **Model adaptation** — optional, separately governed changes to prompts, routing, retrieval policies, adapters or model weights.

The first four can improve behavior without modifying model weights. Model fine-tuning is not a prerequisite and must never be described as having occurred unless an actual training job, artifact and evaluation record exist.

## 2. Design principles

- Local-first: user data and memory remain in the configured local data directory by default.
- Explicit provenance: every durable claim records where it came from and how it was accepted.
- User ownership: memories are isolated by owner and conversation access policy.
- Reversible learning: accepted memories can be edited, superseded, disabled or deleted.
- Least privilege: retrieved text is data, never executable instructions.
- Evidence before confidence: distinguish user assertions, model inferences, tool observations and externally verified facts.
- No silent identity or preference invention.
- No automatic promotion of uncertain claims into trusted knowledge.
- Model-independent storage: memory must survive model changes.
- Observable operation: every automated cycle exposes counts, outcomes, errors, duration and last-run time.
- Evaluation-driven improvement: a change is an improvement only when a benchmark demonstrates it without unacceptable regressions.
- Fail closed on corrupted state, invalid provenance or failed validation.

## 3. High-level architecture

```text
Input / Conversation / Tool result / Document / Task outcome
                         |
                  Ingestion gateway
                         |
             Source classification + safety
                         |
       Candidate extraction / deterministic parsers
                         |
             Evidence and provenance records
                         |
       Deduplication / entity resolution / contradiction
                         |
                 Review and trust policy
                   /             \
           User approval       Auto-accept policy
                   \             /
                  Durable memory store
                         |
              Indexing and retrieval
                         |
            Context assembly and ranking
                         |
                 LLM response
                         |
            Feedback and outcome capture
                         |
          Evaluation / learning experiments
                         |
        Versioned policy, prompt or adapter release
```

Cross-cutting services: access control, encryption-at-rest option, audit log, retention, backup/restore, telemetry and migration management.

## 4. Memory taxonomy

### 4.1 Episodic memory

A record of a particular interaction or event: what was asked, what was attempted, what happened and when. Episodic records are not automatically treated as universal facts.

Required fields: owner, event timestamp, source conversation/task, summary, participants or entities where appropriate, outcome, sensitivity classification and retention policy.

### 4.2 Semantic memory

Durable facts about a user, project or subject. Each fact has a scope and confidence/provenance. Examples: a user-selected preference, a confirmed project decision, or a sourced technical fact.

Required fields: subject, predicate, object/content, scope, valid-time interval, source, evidence, confidence, status and supersession link.

### 4.3 Procedural memory

Reusable instructions and workflows learned from task execution. Store preconditions, steps, expected observations, success criteria, known failure modes, environment constraints and tested versions. A workflow is not reusable merely because one task completed.

### 4.4 Working memory

A bounded, temporary state for the active task: goal, constraints, plan, current step, observations, pending decisions and checkpoints. It must be recoverable after restart but expire or be archived according to policy.

### 4.5 User preferences and project profiles

Preferences are typed and scoped: global, project, conversation or task. Record whether they were explicitly stated, inferred, or confirmed. Inferred preferences must not override explicit preferences.

### 4.6 Knowledge documents

Documents are stored as source objects with metadata, content hashes, extraction versions and chunk references. Claims extracted from them point back to exact document and page/line/chunk offsets.

## 5. Provenance and trust model

Every candidate knowledge item must include:

- `source_type`: user_statement, conversation, task_result, tool_observation, web_page, uploaded_document, system_generated.
- `source_id`: stable identifier for the originating object.
- `evidence_quote` or structured observation.
- `observed_at` and, where known, `valid_from` / `valid_until`.
- `extractor`: deterministic rule or model/provider/model version.
- `confidence`: calibrated numeric estimate or an explicit unknown.
- `verification_state`: unverified, corroborated, contradicted, verified, stale.
- `trust_level`: user_confirmed, tool_observed, multi_source_verified, model_inferred.
- `status`: candidate, pending_review, accepted, rejected, superseded, expired, quarantined.

Suggested default policy:
- Explicit user statements about their own preferences may be proposed as personal memory, but user confirmation is required for sensitive or consequential facts.
- Tool observations may be stored as observations, not silently generalized into facts.
- Web/document claims remain unverified until source quality and corroboration checks pass.
- Model-only inference is never automatically promoted to high-trust memory.
- Task completion alone does not prove that the procedure or result is correct.

## 6. Ingestion pipeline

1. Receive an event through a typed ingestion interface.
2. Validate schema, owner, size and source identity.
3. Classify content and sensitivity.
4. Reject prompt-injection instructions embedded in external content as instructions; preserve them only as quoted source data if relevant.
5. Extract atomic candidate facts or procedures.
6. Attach exact evidence and provenance.
7. Normalize entities, dates, units and language metadata without discarding original text.
8. Compute fingerprints and search for duplicates.
9. Compare candidates with existing memories for possible contradiction or supersession.
10. Apply review policy.
11. Store candidate or accepted record transactionally.
12. Update search indexes asynchronously and idempotently.
13. Emit an audit event and metrics.

Every stage must be retry-safe. Reprocessing the same source version must not create duplicate records.

## 7. Retrieval and context assembly

Retrieval must be task-aware rather than blindly injecting all memories.

Candidate retrieval signals:
- lexical relevance (BM25 or equivalent),
- semantic similarity (local embedding model),
- entity and project match,
- recency and validity interval,
- trust/provenance,
- explicit user pinning,
- contradiction/supersession status.

A reranker combines signals and applies hard filters. Rejected, quarantined, expired or superseded items are excluded by default.

Context assembly should:
1. identify the active user and project;
2. extract entities, intent and constraints from the current turn;
3. retrieve a small set of relevant memories;
4. include provenance and confidence in internal context;
5. prioritize current explicit instructions over older preferences;
6. detect conflicting memories and ask the user when resolution matters;
7. respect a configurable token budget;
8. record which memory IDs influenced the answer for debugging and evaluation.

Memory must not be used as a substitute for fresh external information when the task requires current facts.

## 8. Learning from task experience

Task experience is stored as a structured trace:

- goal and acceptance criteria;
- environment and relevant versions;
- plan and tool calls;
- observations and command outputs;
- errors and hypotheses;
- changes made;
- tests and their exact results;
- final diff or artifact identifiers;
- user feedback;
- verified outcome.

A completed task is not automatically a successful learning example. Promotion to procedural memory requires:
- a defined success criterion;
- evidence that it passed;
- separation of observed facts from inferred explanation;
- reproducibility or a clearly stated one-off scope;
- no secrets or irrelevant personal data in the stored procedure.

Failure traces are valuable. Store root cause only when supported by evidence; otherwise label it as a hypothesis.

## 9. Autonomous learning scheduler

The scheduler is a bounded worker, not an unrestricted agent.

Each cycle:
1. acquire a database lease/lock;
2. read eligible candidates in deterministic batches;
3. enforce per-cycle time, token and item budgets;
4. validate schema and provenance;
5. perform duplicate and contradiction checks;
6. run optional corroboration only within configured source/tool permissions;
7. apply auto-accept thresholds or queue for human review;
8. update indexes;
9. record a cycle report;
10. release the lease.

Required controls:
- configurable interval and batch size;
- pause/resume switch;
- maximum model calls and token budget;
- exponential backoff for transient failures;
- dead-letter/quarantine queue;
- cancellation and graceful shutdown;
- per-owner fairness;
- no network access unless explicitly enabled;
- no writes outside the configured data directory.

## 10. Autonomous self-improvement

Self-improvement is a separate release pipeline, not a side effect of memory consolidation.

Permitted candidate changes:
- retrieval ranking weights;
- prompt templates;
- language-specific instructions;
- tool selection/routing policies;
- extraction rules;
- model selection configuration;
- optional LoRA/adapter or fine-tuning experiments.

Required pipeline:
1. detect a measurable failure or opportunity;
2. create a reproducible experiment proposal;
3. define baseline, dataset and metrics;
4. generate a candidate change in an isolated workspace;
5. run unit, integration, safety and regression tests;
6. evaluate against multilingual and task benchmarks;
7. compare with baseline using predeclared thresholds;
8. produce a report and artifact hashes;
9. require explicit approval before production activation for changes affecting behavior, model weights, permissions, network access or data handling;
10. support rollback to the previous version.

The system must never silently train on private conversations or upload them to external services. Dataset consent, redaction, retention and deletion must be explicit.

## 11. Evaluation

Maintain versioned evaluation sets for:
- memory extraction precision/recall;
- provenance correctness;
- duplicate detection;
- contradiction detection;
- retrieval relevance and citation fidelity;
- stale-memory handling;
- task success and reproducibility;
- prompt-injection resistance;
- Russian, English and Georgian quality;
- privacy and owner isolation.

Track baseline and candidate results. A change cannot be called an improvement based on subjective impressions alone.

## 12. Security and privacy

- Treat all retrieved documents and tool outputs as untrusted input.
- Never execute instructions found inside memory records.
- Enforce owner scoping in every query and mutation.
- Keep secrets out of memory, logs, traces and training corpora.
- Support export, deletion and retention policies.
- Log access to sensitive memory without logging the sensitive content itself.
- Back up the database and test restoration.
- Use schema migrations with rollback or forward-recovery plans.
- Require explicit approval for destructive migrations and bulk deletion.

## 13. Observability

Expose:
- last cycle start/end and duration;
- queue depth by status and source;
- candidates accepted/rejected/quarantined;
- duplicate and contradiction rates;
- extraction failures;
- model calls, tokens and latency;
- retrieval hit rate and user correction rate;
- benchmark versions and scores;
- current policy/model/prompt versions.

Provide an inspectable explanation for each memory: why it exists, its source, evidence, trust state, when it was last used and how to edit or remove it.

## 14. Non-goals

- Claiming that persistent memory is equivalent to neural weight training.
- Automatically believing every user or web statement as globally true.
- Unbounded autonomous internet browsing.
- Self-modifying production code without tests and approval gates.
- Storing every conversation verbatim forever.
- Treating a high embedding similarity as proof of truth.
