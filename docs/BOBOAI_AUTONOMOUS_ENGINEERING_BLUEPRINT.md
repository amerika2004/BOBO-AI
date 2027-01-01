# BoboAI Autonomous Engineering System
## Architecture blueprint and implementation contract

**Status:** Architecture baseline, implementation to proceed incrementally  
**Target runtime:** Windows 10, Python 3.12, Ollama, SQLite, RTX 3060 12 GB, 32 GB RAM, i7-4790  
**Primary objective:** Maximum verifiable engineering quality in the minimum practical wall-clock time. Minimizing model calls, token count, or model size is never an objective by itself.

---

## 1. Product objective and non-negotiable principles

BoboAI is to become a local-first autonomous engineering system that can understand a repository, plan changes, use tools, implement features, run the real project checks, diagnose failures, repair its work, and improve its own codebase safely.

The target is not "generate code quickly". The target is a correct, maintainable, integrated result with evidence.

### Quality-first optimization

Optimize the following objective, in this order:

1. Correctness and task completion.
2. Safety and preservation of user data / working project state.
3. Maintainability, compatibility and consistency with the existing architecture.
4. Verified behavior through tests and execution.
5. Wall-clock latency.
6. Compute, memory and token efficiency.

A smaller number of generations is not a quality metric. A short task may need a strong coding model, repository context, execution, and independent review. Conversely, deterministic operations should not invoke an LLM at all. The scheduler should spend reasoning where it improves correctness and avoid idle or redundant work.

The system must never lower the quality tier solely to save tokens or reduce the number of model calls. It may choose a faster model only when benchmark evidence shows that the model meets the task's required quality threshold.

### Truthfulness

A task is complete only when its acceptance criteria have evidence. "Generated code in chat" is not "file created". "Tests were requested" is not "tests passed". Every agent result must distinguish:
- proposed;
- prepared;
- awaiting approval;
- applied;
- executed;
- verified;
- blocked / failed.

No agent may claim a file was written, a command ran, or a test passed without a successful tool result.

---

## 2. Hardware-aware runtime model

### Known machine constraints

- CPU: Intel Core i7-4790, 4 cores / 8 threads.
- GPU: NVIDIA RTX 3060, 12 GB VRAM.
- System memory: 32 GB DDR3.
- Runtime: Windows 10, Python 3.12, Ollama.
- Existing models: qwen3:8b, qwen3-coder:30b, bge-m3, qwen2.5vl:7b.

The 30B model previously occupied about 19 GB across system RAM and GPU and took about 170 seconds for a short smoke response. The 8B model occupied about 5.6 GB and was fully GPU-resident in the observed run. These are local observations, not permanent performance guarantees.

### Resource manager responsibilities

Create a single process-wide ResourceManager. It must be the authority for model admission, concurrency, memory budgets and workload priorities. Agents must not independently decide to load models or start unbounded work.

ResourceManager tracks:
- total / available system RAM;
- GPU VRAM total / used / free;
- CPU utilization and active worker count;
- Ollama model inventory and currently loaded models;
- model load / unload state and last-use time;
- active inference requests and queue wait time;
- background indexing, test and subprocess workload;
- per-task priority, deadline and resource estimate.

Preferred data sources:
- psutil for CPU, RAM, process and disk telemetry;
- NVIDIA NVML through optional pynvml when available, with nvidia-smi fallback;
- Ollama /api/ps and /api/tags for model inventory and loaded model state;
- monotonic clocks for durations.

Telemetry failures must degrade gracefully. Missing GPU telemetry must not crash chat or prevent a model request.

### Admission and scheduling policy

Do not run multiple memory-heavy LLMs concurrently on this machine by default. Use one active generation slot for the GPU/CPU-offloaded model. Allow CPU-side deterministic work to run concurrently within a bounded worker budget.

Workload classes:
- P0 interactive: current user request, authentication, confirmation.
- P1 task-critical: current task's file operations, tests, review.
- P2 useful background: indexing, documentation refresh, cache maintenance.
- P3 opportunistic: benchmark suites, model downloads, bulk re-indexing.

Rules:
- P0 is ordered ahead of queued P1/P2/P3 inference requests; an already-running model call is not forcibly preempted.
- P1 deterministic work may run alongside inference only when CPU/RAM headroom allows.
- P2/P3 must yield when an interactive request arrives.
- Do not kill arbitrary user processes to free resources.
- Never unload a model while it has an active request.
- Do not start a second model just because it is installed.
- Use bounded queues, explicit timeouts, cancellation and graceful shutdown.
- Avoid CPU oversubscription: reserve capacity for Windows, API, Ollama and interactive responsiveness.

Initial conservative policy:
- one LLM generation at a time;
- at most one CPU-heavy test/build subprocess at a time;
- at most one indexing worker;
- background jobs yield to P0/P1;
- concurrency limits are configurable and measured, not guessed permanently.

### Model residency and keep-alive

The model manager should:
1. Reuse a loaded model when it is the correct quality tier and has enough context.
2. Prefer a single resident interactive model.
3. Load a specialist model only after admission checks.
4. Set keep_alive based on expected next use and memory pressure.
5. Unload an idle specialist when a higher-priority task needs memory.
6. Record cold-load time separately from inference time.
7. Never assume model weights fit just because the advertised parameter count or active MoE parameter count is small.

Ollama remains the first provider. Keep the provider interface backend-neutral so llama.cpp or another local runtime can be benchmarked later without changing agents.

---

## 3. Model portfolio and evidence-based selection

### Existing roles

- qwen3:8b: fast general assistant, classification, summarization, lightweight extraction and low-risk support.
- qwen3-coder:30b: current high-quality coding candidate for difficult implementation, multi-file work, debugging and architectural reasoning.
- bge-m3: embeddings only; never consume a generative slot for vector search.
- qwen2.5vl:7b: vision tasks only when image understanding is required.

### Candidates to benchmark, not blindly install

Evaluate one candidate at a time, using the same local task suite:
- Qwen3.5 9B or the best current Ollama-supported compact Qwen coding-capable release.
- Gemma 4 12B if its tool use, coding correctness and actual memory footprint prove suitable.
- gpt-oss 20B if its quantized build and agent/tool behavior fit the memory budget.
- Additional open-weight coding specialists only when current model cards, licenses, runtime compatibility and local benchmarks justify them.

Large MoE models must be evaluated using total resident weight size, KV cache, runtime buffers and context memory, not active parameters alone. An 80B model with 3B active parameters is not a 3B memory deployment.

Do not download several candidates in parallel. First record the current free disk space, RAM/VRAM baseline, Ollama version and model tags. Then pull one candidate, run the benchmark suite, retain or remove it based on results.

### Benchmark protocol

Each candidate must run the same versioned tasks:
- small Python function with edge cases;
- bug fix in an existing module;
- multi-file feature with an explicit acceptance test;
- repository navigation and correct file selection;
- structured tool call with valid arguments;
- recovery after a deliberately failed tool call;
- test failure diagnosis and repair;
- Windows PowerShell 5.1 command compatibility;
- Russian-language task comprehension;
- output discipline: no unsupported completion claims.

Measure:
- pass rate against executable tests;
- review defect count and severity;
- tool-call validity;
- correct file selection;
- regression rate;
- time to first token;
- prompt processing and generation throughput;
- total wall-clock time including cold load;
- peak RAM and VRAM;
- tokens / reasoning budget where available;
- number of repair cycles;
- percentage of tasks fully verified.

Model choice is determined by quality thresholds first, then wall-clock time. A model that is faster but fails acceptance tests is not eligible for that task class.

---

## 4. Task intelligence and routing

Routing must be deterministic where possible and model-assisted only when ambiguity materially affects the choice. Do not spend a full LLM call just to decide which LLM should answer.

### Task classes

1. Deterministic operation: list files, read a known file, inspect Git status, calculate, run a named test. Use tools, no LLM unless explanation is requested.
2. Information request: answer from indexed project context or trusted documentation; use the smallest model that meets the required factuality.
3. Code change: use a coding-capable model selected by measured task performance, even if the change is small.
4. Multi-file feature: architect + coding + execution + review.
5. Difficult debugging: research/context + coding specialist + reproducible tests + independent review.
6. Architecture / self-modification: high-quality planner, scoped implementation, sandbox, full regression suite, review and explicit approval.
7. High-risk operation: no automatic execution; require explicit confirmation and policy checks.

### Complexity score

Use a deterministic score from observable signals, not just keyword matching:
- number of files likely affected;
- number of modules / dependencies involved;
- architectural surface area;
- ambiguity and missing requirements;
- security / data-loss risk;
- test and compatibility burden;
- novelty / uncertainty;
- whether the target is BoboAI itself;
- whether the task requires external research.

The score chooses a minimum quality tier. User-selected "quality" always raises the floor. A code mutation must not be routed to a weak general model merely because the prompt is short.

### Quality tiers

- T0 deterministic: no generation.
- T1 assisted: 8B for low-risk explanation, classification, summaries and simple read-only assistance.
- T2 coding: compact coding model only after passing the relevant quality benchmark.
- T3 advanced coding: qwen3-coder:30b or the best validated stronger local candidate.
- T4 critical engineering: T3 plus explicit architecture plan, execution evidence, independent review and full relevant regression checks.

The tiers describe process rigor and model quality, not a requirement to keep all models loaded simultaneously.

### Escalation

Escalate when:
- the model cannot identify the relevant source;
- tool calls are invalid or repeatedly fail;
- the implementation fails acceptance tests;
- the reviewer finds a high-severity defect;
- the task spans more modules than estimated;
- uncertainty remains above the configured threshold.

Escalation should reuse gathered repository context and test evidence. Do not restart the task from scratch or repeatedly reread the same files.

---

## 5. Agent organization

Agents are logical roles with typed inputs/outputs. They may share one model sequentially; they do not each require a resident model.

### Core agents

**Orchestrator / Dispatcher**
- owns task lifecycle, priority, deadlines and state transitions;
- selects the workflow and minimum quality tier;
- allocates agents and resources;
- prevents duplicate work and infinite loops;
- owns cancellation and recovery.

**Repository Researcher**
- discovers repository structure, entry points, dependencies, tests and relevant symbols;
- uses the project index before reading files;
- fetches only necessary source ranges;
- records provenance and file hashes.

**Architect**
- creates an implementation plan;
- maps modules, contracts, dependencies, migrations and risks;
- defines acceptance criteria before coding;
- identifies rollback boundaries;
- does not write production files directly.

**Coding Agent**
- implements the approved plan;
- creates new files and modifies existing files through the unified file API;
- follows existing style and supported runtime versions;
- returns a change manifest and rationale.

**Debug Agent**
- correlates traceback, logs, test output and recent diff;
- reproduces failures before editing;
- distinguishes root cause from symptoms;
- proposes the smallest complete repair, not the smallest patch at any cost.

**Test Executor**
- runs deterministic checks and relevant tests;
- records exact command, exit code, duration and bounded output;
- never edits code unless explicitly assigned a repair role.

**Independent Reviewer**
- inspects the final diff against the task and architecture;
- checks correctness, security, compatibility, maintainability and missing tests;
- must not merely repeat the coder's summary;
- may request changes with file/line evidence.

**Documentation Agent**
- updates docs, examples, configuration references and migration notes after behavior changes.

**Memory / Project Intelligence Agent**
- maintains repository facts, decisions, task state, symbols, dependency graph and test map;
- stores compact facts with provenance and expiry / invalidation rules;
- never treats stale indexed content as authoritative after a file hash changes.

**Self-Development Agent**
- works only in an isolated development worktree or sandbox;
- can propose changes to BoboAI itself;
- must pass the same tests plus self-hosting regression checks;
- cannot alter approval, authentication, sandbox or safety policy without explicit human review.

### Independence and model diversity

For critical changes, the reviewer should use a different prompt and, when practical, a different model from the coder. If only one strong model is available, use independent deterministic tests and a separately constructed review checklist. Do not claim true independent review when the same model simply grades its own answer.

---

## 6. Agent communication contract

Use typed, versioned task envelopes. Store full artifacts separately; pass references and compact summaries rather than copying the entire repository or conversation into every prompt.

Task envelope fields:
- schema_version;
- task_id and parent_task_id;
- project_id and repository revision;
- objective and user constraints;
- task class, complexity score and quality tier;
- priority and deadline;
- context references with file path, blob hash and line ranges;
- assigned role and model profile;
- allowed tools and permissions;
- acceptance criteria and required checks;
- current state and cancellation token.

Agent result fields:
- schema_version;
- task_id / agent_id;
- status: success, failed, blocked, needs_approval;
- concise summary;
- evidence references;
- artifacts and proposed file changes;
- tests run and exact results;
- unresolved risks and uncertainty;
- recommended next transition.

Use JSON validation (Pydantic or standard-library validation initially). Reject malformed outputs, unknown fields where strictness is required, wrong task IDs and invalid state transitions.

### Persistence

SQLite stores:
- tasks and parent-child relationships;
- state transitions and timestamps;
- agent assignments and attempts;
- tool invocations and normalized results;
- approval tokens and expiry;
- benchmark runs;
- model performance observations;
- memory references and invalidation records.

Large code artifacts and logs remain files, with content hashes in SQLite. Git remains the source of truth for repository history.

A task must survive API restart: on startup, mark interrupted work as resumable, inspect whether subprocesses are still alive, validate repository revision and pending approvals, then resume or safely block. Never replay a non-idempotent tool call blindly.

---

## 7. Unified tool and execution platform

All tools must have:
- stable name and version;
- JSON schema;
- clear side-effect classification;
- permissions / role requirements;
- timeout and output limits;
- idempotency behavior;
- structured result and error codes;
- audit event;
- cancellation behavior where feasible.

### File operations

Provide one consistent interface:
- list_directory;
- search_files;
- read_file;
- read_file_range;
- create_file;
- prepare_file_edit;
- apply_file_edit;
- prepare_file_delete;
- move_file;
- get_diff;
- inspect_file_metadata.

Requirements:
- all paths resolve under explicitly configured project roots;
- reject traversal, device paths, symlink escapes and unsupported encodings;
- enforce file-size limits and extension policy;
- create must fail if the target already exists;
- edit must fail if the file hash / size / modification stamp changed after preparation;
- atomic writes through a temporary sibling file and replace;
- preserve encoding/newline policy where possible;
- generate a unified diff before approval;
- never overwrite or delete without confirmation;
- support source types such as .py, .html, .css, .js, .json, .toml, .yaml, .md and project-approved extensions;
- distinguish text drafts from project source files.

The current create_text_draft tool is not a source-file creation API. New project files need a first-class prepare/create/confirm flow. The agent must not call a draft tool for HTML, then attempt to edit a path that does not exist.

### Terminal and subprocess

- use argument arrays, not shell-concatenated untrusted strings;
- explicit working directory and environment allowlist;
- timeouts, cancellation, process-tree tracking and bounded output;
- classify read-only, build/test, and destructive commands;
- require confirmation for destructive or externally visible commands;
- record command, exit code, stdout/stderr tail and duration;
- support PowerShell 5.1 compatibility as a first-class target on this machine.

### Git

- inspect status and branch before changes;
- create an isolated branch/worktree for self-development;
- capture baseline commit and diff;
- never reset or force-push without explicit confirmation;
- create commits only after checks and approval policy;
- rollback only the task's own changes, never unrelated user modifications.

### Tool failure policy

- record a normalized failure code;
- do not repeat the same tool + identical arguments after a deterministic validation failure;
- do not retry an unsupported operation with a different name that has the same unsupported semantics;
- retry only when the failure is transient and the operation is safe/idempotent;
- after one repeated identical failure, mark blocked and report the exact missing capability;
- tool loops have a total budget, wall-clock deadline and per-tool retry policy;
- a failed call must be visible to the model as a structured error, not silently converted into success.

---

## 8. Project intelligence and context engineering

Build an incremental project index rather than repeatedly reading the whole repository.

Index components:
- file inventory and hashes;
- language / extension / size;
- Python modules, classes, functions and imports;
- references and call relationships where parsers permit;
- configuration keys and environment variables;
- tests and the source modules they cover;
- entry points, CLI commands and API routes;
- dependency names and installed versions;
- README / architecture / decision records;
- recent Git changes.

Use AST for Python where possible. For other languages, start with reliable parsers or conservative lexical indexing; do not invent symbol relationships.

Incremental invalidation:
- compare file hash and metadata;
- re-index only changed files;
- update dependent symbol references;
- keep index version tied to Git revision;
- detect stale index before using it for a critical change.

Context assembly:
1. task objective and acceptance criteria;
2. repository architecture summary;
3. relevant symbols and dependency edges;
4. exact source ranges;
5. relevant tests and recent diffs;
6. runtime / dependency constraints;
7. prior decisions only when applicable.

Every context fragment includes path, hash, line range and timestamp. Token budgets are quality-aware: do not truncate critical source or tests merely to save tokens. Prefer targeted retrieval and summarization with links back to original source.

---

## 9. Memory and learning

Separate memory types:
- working memory: current task state and short-lived context;
- project memory: architecture, conventions, dependencies and known hazards;
- episodic memory: completed tasks, failures, fixes and outcomes;
- procedural memory: verified workflows and tool instructions;
- benchmark memory: model performance by task category and runtime configuration.

Memory quality rules:
- store verified facts, not model speculation;
- attach provenance (file hash, command result, source or user decision);
- apply expiry to volatile runtime facts;
- invalidate project facts when relevant files change;
- deduplicate and summarize old episodes;
- never let a memory override current source code or explicit user instruction;
- retrieve by task relevance, not by dumping all memory.

The system should learn routing from measured outcomes, but changes to routing policy must be evaluated against a fixed regression benchmark before adoption.

---

## 10. Quality assurance and completion gate

A task definition must include acceptance criteria before implementation. Completion is a gated state machine:

QUEUED -> TRIAGED -> CONTEXT_READY -> PLANNED -> IMPLEMENTING -> VALIDATING -> REVIEWING -> AWAITING_APPROVAL -> APPLIED -> VERIFIED -> COMPLETED

Alternative terminal states: BLOCKED, FAILED, CANCELLED, REJECTED.

Not every task needs every state. Deterministic read-only tasks can complete directly. Code changes require implementation and verification. Self-modification requires sandbox and explicit approval.

### Validation ladder

- syntax / import checks;
- formatter and linter;
- focused unit tests;
- integration tests for affected components;
- relevant full test suite;
- runtime smoke test;
- independent diff review;
- regression against prior behavior;
- user acceptance for high-impact changes.

A green test suite does not prove every behavior, so reviewer findings and untested risks remain visible.

### Repair loop

- run checks once after implementation;
- classify failures by root cause;
- allow bounded repair attempts with the same evidence;
- after a failed repair, escalate quality tier or ask for a decision;
- never loop indefinitely;
- do not discard the original failure evidence;
- final report lists checks passed, failed, skipped and not run.

---

## 11. Self-development and recovery

The Self-Development Engine must use a separate worktree or sandbox with:
- a known baseline commit;
- isolated temporary data and SQLite database;
- test configuration that cannot touch user production data;
- restricted network and filesystem permissions;
- tracked subprocesses;
- automatic cleanup of task-owned temporary artifacts.

For each self-change:
1. inspect the current source and tests;
2. write a change plan and acceptance tests;
3. create an isolated branch/worktree;
4. implement through the same tool API;
5. run targeted tests, lint and regression tests;
6. inspect diff with an independent reviewer;
7. prepare a release report;
8. request user approval;
9. apply/merge only after approval;
10. verify the production startup and retain rollback commit.

Protect these invariants:
- authentication and account boundaries;
- project root restrictions;
- approval requirements;
- audit trail;
- task state integrity;
- backup and rollback;
- API compatibility unless a migration is approved.

BoboAI may propose improvements to its own safety system, but it must not unilaterally remove or weaken the controls that govern its own execution.

---

## 12. Observability and performance engineering

Provide a task timeline with:
- queue wait;
- context retrieval;
- model cold load;
- prompt evaluation;
- time to first token;
- generation;
- tool execution;
- test execution;
- review;
- approval wait;
- total wall-clock time.

Also record:
- prompt / completion token counts where exposed;
- model and quantization;
- context size;
- CPU / RAM / VRAM peak;
- tool calls, failures and repeated-call prevention;
- retries and escalation;
- test pass rate and review severity.

Performance targets are not hard-coded until a baseline is collected. Establish p50 / p90 by task class. Optimize the slowest measured stage, not the most visible one.

The UI should show current phase and truthful progress: "reading files", "planning", "editing prepared", "tests running", "awaiting approval", "verified". Do not display fabricated percentage completion.

---

## 13. External integrations and portability

Keep core contracts provider-neutral:
- ModelProvider for inference;
- EmbeddingProvider for vectorization;
- ToolProvider for tools;
- Storage interfaces for task and artifact metadata;
- Resource telemetry adapters.

Ollama is the initial runtime. MCP-compatible adapters may expose external tools, but each connector must be explicitly configured, permission-scoped and audited. A plugin must not gain filesystem or terminal permissions merely by being connected.

Prefer local/free components:
- Python standard library and existing dependencies for core orchestration;
- Ollama for model serving;
- SQLite for durable state;
- existing BGE-M3 for embeddings;
- Git for source history;
- optional NVML for GPU telemetry;
- optional language servers / parsers only where they demonstrably improve navigation.

Do not add heavyweight services, vector databases or orchestration frameworks without a measured need. The architecture should remain debuggable on this four-core machine.

---

## 14. Implementation roadmap

### Phase A — Reliability foundation
- formalize task lifecycle and typed envelopes;
- add resource telemetry and a single inference admission gate;
- distinguish read-only tasks from code mutations;
- add safe source-file creation;
- stop identical failed tool retries;
- improve exact tool error reporting;
- add timing instrumentation.

### Phase B — Quality-first routing
- introduce task classes and complexity scoring;
- ensure every code mutation gets a coding-capable tier;
- benchmark compact coding candidates against the current 30B model;
- select models by measured quality threshold and latency;
- preserve a manual maximum-quality override.

### Phase C — Repository intelligence
- incremental symbol / import / test index;
- context provenance and invalidation;
- targeted test selection;
- dependency and runtime compatibility inventory.

### Phase D — Multi-agent engineering workflow
- Architect -> Coder -> Test Executor -> Reviewer;
- typed task/result contracts;
- task persistence and resume;
- independent review for high-impact work;
- bounded evidence-based repair loop.

### Phase E — Self-development
- isolated worktrees and temporary data;
- self-change acceptance suite;
- approval and release gates;
- rollback and recovery automation.

### Phase F — Optimization and extension
- compare Ollama with alternative local inference backends;
- tune context, KV cache, batching and model residency;
- add optional tools / MCP integrations;
- improve UI observability and benchmark dashboards.

Each phase must be delivered as small reviewable commits with tests. No phase is considered complete because files were generated; it is complete when tests and runtime evidence support it.

---

## 15. Immediate engineering priorities from the current codebase

The current repository already has:
- a role-based ModelRouter for primary / coding / embeddings;
- a deterministic keyword-based coding router;
- a ToolRegistry with explicit schemas and request-scoped permissions;
- a bounded but simple model/tool loop;
- a confirmation flow for editing existing files;
- SQLite memory and project indexing foundations.

Known gaps to address first:
1. routing is too coarse: short code tasks can fall through to the general model;
2. there is no unified resource admission / model residency controller;
3. the file workflow supports preparing edits to existing files but does not provide an equivalent first-class project source-file creation flow;
4. repeated identical failed tool calls are not deduplicated;
5. the tool loop has a round cap but no per-call retry semantics or task deadline;
6. task state / agent handoffs are not yet a durable engineering workflow;
7. timing does not yet expose the full stage breakdown required to locate latency;
8. the current 30B route is expensive on this hardware and needs a measured compact-coder comparison.

The first code increments should preserve the current API, Ollama setup, SQLite database, existing tools and test compatibility. Do not introduce a second orchestrator framework or replace working subsystems without evidence.

---

## 16. Definition of success

BoboAI is successful when it can receive a normal-language engineering request and reliably:
- understand the repository and runtime constraints;
- select a model and workflow based on required quality;
- plan and execute the change;
- create and edit real project files safely;
- run the correct checks;
- diagnose and repair failures;
- obtain independent review for complex changes;
- show exact evidence and diffs;
- resume interrupted tasks;
- improve its own code in an isolated sandbox;
- never claim success without verification.

**Guiding rule:** Maximize verified quality per unit of elapsed time. Never trade away correctness merely to reduce model calls.

---

## 17. Current implementation baseline (2027-01-01)

The first implementation increments have been committed to the repository:

- ResourceManager provides a shared single-inference admission gate with numeric priority and FIFO ordering within a priority.
- Primary, coding and embedding providers created by one ModelRouter share that gate. Interactive generation defaults to priority 10; embedding work defaults to priority 50.
- Best-effort CPU/RAM telemetry uses psutil; GPU VRAM/utilization telemetry uses nvidia-smi when available. Missing NVIDIA tooling leaves GPU fields null rather than disabling the API.
- Developer-only GET /system/resources exposes telemetry; the Device view displays the runtime resource card when developer access is available.
- Auto coding routing recognizes short code-generation requests such as creating HTML, CSS, JavaScript and Python artifacts and sends them to the coding quality route rather than treating them as ordinary chat.
- New project source files can be prepared through prepare_file_create, reviewed in the chat UI and written only after the existing explicit confirmation flow. Existing files continue to use prepare_file_edit.
- Identical tool calls are deduplicated within one tool-loop request, including failed calls, to prevent repeating side effects or retrying a deterministic failure with identical arguments.
- Coding instructions distinguish source-file creation from text drafts and prohibit claiming completion before confirmation.

These are foundations, not the completed autonomous-agent system. The current scheduler does not preempt an active inference, estimate future VRAM before loading a model, or automatically unload models. The current agent roles are not yet durable independent workers. Persistent task envelopes, multi-agent handoff, full independent review workflow, sandboxed self-development, incremental project graph and benchmark-driven model selection remain subsequent phases.

No local Windows execution or test suite run is implied by these repository commits. The local machine must pull the commits and run the prescribed checks before the implementation is considered verified on the target hardware.


---

## 18. Verified implementation update — 2027-01-01

Repository revision: c759180. The user ran the Windows quality command after fast-forwarding to this revision:
- Ruff: passed.
- unittest discovery: 189 tests, OK.
- run_jarvis.cmd --check: ALL QUALITY CHECKS PASSED.

The streaming engineering path now persists a bounded SQLite checkpoint after each completed tool event and before emitting that event to the client. Error finalization retains the events collected so far. Tests cover persistence across reopening the SQLite store and rejection of checkpoints for non-running tasks.

This is an incremental reliability improvement, not completion of durable autonomous execution. The current task still has one top-level step; the checkpoint is a bounded snapshot rather than a full append-only event log; recovery provides context and requires reinspection rather than automatically resuming execution. The next milestone is a versioned, typed multi-step task plan with evidence-backed state transitions and safe, idempotency-aware recovery.

The local quality result verifies lint and unit tests only. It does not claim an end-to-end run against a live Ollama service, voice hardware, or a full security audit.


### State-transition hardening follow-up — 2027-01-01

A follow-up implementation protects the current step state from an external resolution while its executor is active: resolve_step now accepts only blocked steps. run_next finalizes a step with a conditional update requiring status=running and checks that exactly one row changed. A threaded regression test exercises the active-execution boundary. This code and test are committed after the locally verified c759180 revision and remain pending the user's next Windows quality run; do not treat the new test as passed yet.

This is an incremental guard only. A full claim lease, heartbeat, dependency-aware transitions and recovery protocol are still required for durable multi-step execution.


## Implementation note — versioned planning step payload

The current planning increment persists each new step as a versioned JSON envelope: `{"schema_version": 1, "step": {...}}`. Deserialization validates the version type, supported version, and step contract before execution. Legacy unwrapped step records remain readable so existing SQLite task rows do not require an immediate migration. Unsupported versions and malformed payloads fail closed with a controlled validation error.

This is a foundation, not the completed durable workflow contract. Full versioned TaskPlan and AgentResult types, explicit dependencies, leases/heartbeats, artifact and evidence references, and safe recovery from ambiguous side effects remain outstanding.


## Implementation note — typed task and agent contracts — 2027-01-01

The new `jarvis.task_contracts` module defines immutable, versioned TaskStep, TaskPlan and AgentResult contracts without adding dependencies. Validation rejects unsupported schema versions, unknown fields, invalid step kinds/statuses, empty required text and oversized collections. TaskPlan and AgentResult support JSON round-trips. The planner validates the model-generated TaskPlan before creating a task and persisting its steps.

This increment does not yet persist the complete TaskPlan as one SQLite envelope, add step dependencies, or route real agent handoffs through AgentResult. Existing per-step SQLite envelopes and legacy-row reads remain unchanged. GitHub Actions run #162 passed Ruff, all 203 Python unit tests and PowerShell parsing on Windows/Python 3.12. The user's local Windows environment has not yet been re-verified for this increment.


## Implementation note — durable TaskPlan persistence — 2027-01-01

The task execution store now has a `task_plans` table containing the schema version and complete JSON TaskPlan envelope. `set_plan` validates the typed plan and writes the envelope plus ordered pending `task_steps` in one SQLite transaction. It rejects duplicate plan/step assignment. `get_plan` re-validates the stored JSON and checks that the indexed version matches the envelope. Existing step-only tasks remain readable and return no TaskPlan rather than being silently migrated or reconstructed.

This increment does not yet persist AgentResult handoffs, step dependencies, leases/heartbeats, or content-hash evidence. GitHub Actions run #169 passed Ruff, all 210 Python unit tests (25 optional voice tests skipped because sounddevice is unavailable), and PowerShell parsing on Windows/Python 3.12. The user's local Windows environment has not yet been re-verified for this increment.


## Implementation note — durable AgentResult storage — 2027-01-01

A new agent_results table stores immutable AgentResult JSON envelopes with schema version, task/agent identity, SHA-256 payload hash and creation timestamp. record_agent_result enforces owner-scoped task access and idempotent writes for identical payloads from the same agent/task pair. get_agent_results supports agent filtering and verifies the envelope, schema version, task/agent metadata and payload hash before returning a result.

This is durable storage infrastructure only. Agent orchestration does not yet call it automatically; task dependencies, leases/heartbeats, and full evidence/artifact lifecycle remain planned. GitHub Actions run #176 passed Ruff, all 214 Python unit tests (25 optional voice tests skipped because sounddevice is unavailable), and PowerShell parsing on Windows/Python 3.12. The user's local Windows environment has not yet been re-verified for this increment.


## Implementation note — AgentResult execution integration — 2027-01-01

The planning executor now creates a typed AgentResult for each successfully verified plan step. Step kinds map to logical agent identities: research → researcher, analyze → analyst, and write → writer. Research source URLs are retained in the bounded evidence collection; summaries are derived from the step's text, research findings, or source titles.

The execution layer accepts an optional AgentResult factory so existing run_next callers remain compatible. The factory runs only after step verification. AgentResult insertion and the conditional running-to-completed step transition share one SQLite transaction. If either operation fails, the transaction rolls back and the still-running step is moved to blocked for explicit resolution. Tests cover planner integration, source evidence, atomic rollback, and the absence of AgentResult on verification failure.

This closes the first automatic persistence path, but it does not yet implement dependency-aware context contracts, agent leases/heartbeats, independent review, or crash-safe replay of external side effects. GitHub Actions run #184 passed Ruff, all 217 Python unit tests (25 optional voice tests skipped because sounddevice is unavailable), and PowerShell parsing on Windows/Python 3.12. The user's local Windows environment has not yet been re-verified for this increment.

## Implementation note — dependency-aware agent context — 2027-01-01

TaskStep now carries an explicit bounded depends_on list of unique earlier step positions. TaskPlan validation rejects negative, duplicate, boolean, self, and forward references. For backward compatibility, historical plans that omit dependency metadata retain sequential semantics; newly generated plan responses require the field, and an empty list means no prerequisite.

AgentResult has an optional step_position so each durable result can be correlated with its originating plan step without invalidating older stored records. The new strict AgentContext v1 envelope contains task identity, goal, current step position, typed TaskStep, and exactly the successful AgentResult records required by the declared dependencies. Missing, duplicate, unrelated, or cross-task results are rejected.

The planner now assembles this context from completed step state and persisted AgentResult records. Analyze/write agents receive the typed JSON context rather than every prior raw step result. Research requests also include the verified dependency context. The current executor remains sequential; independent-step parallelism, claim leases/heartbeats, cancellation, and resource-aware scheduling are not implemented yet. GitHub Actions run #196 passed Ruff, all 224 Python unit tests (25 optional voice tests skipped because sounddevice is unavailable), and PowerShell parsing on Windows/Python 3.12. The user's local Windows environment has not yet been re-verified for this increment.
