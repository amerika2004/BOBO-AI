# Migration map: legacy memory to cognitive memory

## Policy

The target specification is normative. Existing runtime behavior is not preserved merely because it exists or has tests. Compatibility means controlled data conversion, not behavioral compatibility. Any migration must be idempotent, owner-scoped, restart-safe, observable, and reversible until an explicit cutover decision.

## Legacy-to-target mapping

| Legacy source | Target domain | Migration rule | Must not happen |
|---|---|---|---|
| `messages`, `conversation_records` | Episodic events | Convert only selected events with conversation/owner provenance; preserve original timestamps and source IDs | Treat every message as a durable fact or instruction |
| `tool_actions`, task execution steps | Episodic events | Record tool name, status, argument-key metadata, a digest of the safe summary, task/session links and outcome | Copy secrets/raw arguments into audit or memory |
| `memories.kind=experience` | Episodic evidence | Preserve as historical experience with explicit legacy provenance | Promote experience directly to procedure |
| `memories.kind=knowledge` | Semantic candidate | Import as candidate with source/confidence metadata; require validation before active promotion | Assume old confidence means verified truth |
| `memories.kind=long_term` | Semantic candidate | Preserve user-origin/provenance and review status; resolve ambiguity before promotion | Infer missing provenance |
| `memories.kind=project` | Project-scoped semantic candidate | Keep project boundary and link to project source index where possible | Mix source-code chunks with personal facts |
| `learning_entries` | Learning candidates | Preserve source reference, evidence, observed time and review outcome; accepted entries are revalidated against current policy | Reuse old auto-accept as a promotion signal |
| `memory_suggestions` | Unverified candidates | Preserve quote and source event; require review and evidence gate | Promote LLM extraction solely because quote matches |
| `memory_vectors` | Derived index | Rebuild from canonical promoted records; invalidate on update/delete | Treat vectors as canonical records |
| `memory_suggestions` / `learning_decisions` | Audit/history | Preserve decision metadata where lawful and useful; redact payloads | Treat legacy decision rows as tamper-evident audit |

## Migration phases

1. **Inventory and snapshot:** enumerate tables, row counts, schema versions, owners, indexes, foreign keys and derived stores. Produce a non-sensitive migration report.
2. **Additive schema:** create versioned cognitive tables alongside legacy tables. No destructive DDL.
3. **Dry run:** calculate per-owner counts and mapping outcomes; report unmapped/ambiguous rows without writing.
4. **Idempotent import:** use stable source identifiers and unique constraints; record migration batch and source mapping.
5. **Verification:** compare counts/checksums, validate owner boundaries, provenance completeness and referential integrity.
6. **Shadow operation:** dual-write only where safe; compare legacy and cognitive retrieval without changing user-visible answers.
7. **Cutover:** switch reads/writes by feature flag after acceptance tests; keep rollback path.
8. **Retirement:** remove legacy workers and obsolete code/tests only after migrated data and production behavior are verified.

## Rollback and safety

- Back up the SQLite database before each migration batch; never overwrite the only copy.
- Record migration version, batch ID, start/end state and per-owner results.
- A failed batch must be safely retryable; no partial candidate promotion.
- Do not delete legacy tables during initial rollout.
- User-requested deletion must propagate to canonical records, links, vectors, caches and exports; audit records retain only the minimum non-sensitive tombstone needed to prove deletion.
- Cross-owner references are rejected, not repaired by guessing.
- Never infer trust from legacy status, repeated retrieval or model-generated confidence alone.

## Current implementation boundary

`src/jarvis/memory/migration.py` now provides a read-only inventory of legacy tables, owner/category counts and warnings. Run it with `python -m jarvis.memory.migration data/jarvis.sqlite3` from the repository root. It opens the DB with `mode=ro` and `PRAGMA query_only=ON`; it does not create tables or change records. `tests/test_memory_migration.py` verifies the database bytes remain unchanged.

The cognitive foundation adds a separate owner-scoped schema v8 for episodes, candidates, candidate/episode links and hash-chained audit events. Candidate project scope is preserved as global or project-bound; v3 validity windows are normalized to UTC, v4 project filters are applied before sparse scoring and graph expansion, and v5 adds owner-validated causal/temporal episode links, and v6 adds the owner/model/fingerprint-scoped candidate vector cache with delete propagation, and v7 adds hashed source tombstones so explicit forget is stable across background consolidation cycles. The background worker now captures completed-task episodes and stages source-backed/dialogue drafts without auto-promotion. Read-only owner-scoped API endpoints and a basic Learning UI panel expose episodes and drafts. FTS5/BM25 retrieval is connected to bounded project-aware chat context; project-bound supersession is restricted to matching scopes. Existing data has not been bulk-migrated; legacy tables remain as staging inputs, and no legacy records have been deleted.


## Schema v8 — procedural version lifecycle

- Additive migration creates `cognitive_procedure_versions`, its owner/status index and an immutable-identity trigger.
- Existing candidates are not automatically converted into procedure versions; only explicitly registered `procedure` candidates create version records.
- Migration is idempotent and does not activate any existing candidate.
