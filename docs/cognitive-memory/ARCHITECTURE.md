# Архитектура реализации когнитивной памяти BoboAI

## 1. Текущая исходная точка — подтверждённый baseline

### Storage

`src/jarvis/memory/store.py` использует SQLite. Изученная схема содержит:

- `conversations`: id, owner_id, project, started/updated/ended timestamps;
- `messages`: conversation_id, role, content, created_at;
- `conversation_records`: отдельная копия сообщения для record/history path;
- `memories`: owner_id, kind, title, content, project, source, confidence, tags, created_at, updated_at, archived_at;
- `tasks`: owner_id, title/description/project/status и lifecycle timestamps;
- `tool_actions`: tool name/status, argument keys, summary, timestamp, optional conversation link.

Дополнительные таблицы создаются модулями: `memory_vectors`, `memory_suggestions`, `learning_entries`, `learning_decisions`. Схема мигрируется additive SQL при инициализации, но отдельный versioned migration registry в проверенном store не обнаружен.

Типы `memories.kind`: `long_term`, `project`, `knowledge`, `experience`. Это смешанные категории, а не полноценная когнитивная онтология: first-class episodes, entities/relations и procedural strategies не представлены отдельными контрактами.

### Context and retrieval

- `context.py` проверяет conversation owner и project, затем вызывает memory retrieval, community style/shared context и optional project source context.
- `retrieval.py` ранжирует по lexical token overlap (title/metadata/body), preference boost и optional cosine similarity. Это эвристический hybrid lexical+vector retrieval, не полноценный BM25 + graph retrieval.
- `semantic.py` хранит vectors в SQLite по memory_id/model/fingerprint; cosine query embeddings рассчитываются через configured client. Недостающие vectors строятся background daemon thread, батчами по 8. Ошибка откладывает повтор на 300 секунд.
- `memory_context` имеет default budget 2400 символов. Это bounded context formatting, но не token-aware context management.
- `project_index.py` — отдельный индекс исходников проекта; не смешивать с персональной memory domain.

### Learning/consolidation

- `learning.py` сохраняет кандидаты web/task в `learning_entries` с owner, fingerprint, kind, source_type/ref/title, evidence, observed_at, status, memory_id и review timestamps.
- Ручное принятие требует явного `confirmed=True`; web source сохраняется URL, task source — `task:<id>`.
- `suggestions.py` создаёт dialogue candidates из явных пользовательских формулировок/LLM extraction, проверяет точную quote substring и сохраняет owner-scoped pending suggestions.
- `automatic_learning.py` запускается из API startup и повторяет consolidation примерно каждые 60 секунд. Он автоматически принимает web candidates при `content == evidence`, task candidates и dialogue suggestions при совпадении quote/content и отсутствии найденных related memories. Это автоматический promotion path без независимого replay/benchmark gate. Не считать его соответствующим целевой системе безопасного обучения.
- В изученных модулях не обнаружено parameter-level fine-tuning, PEFT/LoRA, held-out replay pipeline или sleep scheduler с отдельным validation report.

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

1. **Promotion safety:** периодический worker способен записывать кандидатов в активную память без независимой проверки качества. Нужен режим candidate-only до promotion gate; изменение требует тестов обратной совместимости и решения о судьбе уже созданных записей.
2. **Temporal semantics:** есть created/updated/observed timestamps, но в memory record нет valid_from/valid_to, supersedes, contradiction links.
3. **Episodic semantics:** tool_actions — operational log с ограниченными полями, не полноценные episodes с structured outcome/causal links.
4. **Procedural memory:** отдельного versioned skill/strategy store не обнаружено.
5. **Retrieval observability:** нет подтверждённого per-result score breakdown/retrieval trace; текущие веса/порог эвристические.
6. **Context budget:** бюджет символов, а не tokenizer-aware token budget.
7. **Governance:** owner filtering есть в основных queries, но все auxiliary tables/background worker и cross-profile paths требуют отдельного security audit.
8. **Forget propagation:** vector FK cascade покрывает hard delete memory rows; нужно отдельно проверить derived project indexes, community copies, caches, audit/history records и explicit forget semantics.

## 4. Рекомендуемая стратегия

- Сначала сохранять SQLite как локальный источник истины; не вводить Postgres/Qdrant без измеренного bottleneck.
- Не дублировать project index и personal memory: это разные домены с разными scope и политиками.
- Все новые схемы версионировать; миграции должны быть идемпотентны и проверяться на legacy fixtures.
- Все retrieval-запросы должны принимать явный scope, а не полагаться на фильтрацию только в UI.
- Разделить scoring и hard authorization filters. Высокий similarity не может вернуть запрещённую запись.
- Процедурные записи хранить отдельно от фактов и требовать promotion gate.
- Audit events проектировать так, чтобы они не копировали чувствительное содержимое без необходимости.
- Обеспечить атомарность между статусом задачи, AgentResult и событием консолидации там, где они связаны.

## 5. Потоки данных

### Capture
Input/tool outcome → normalized event → provenance/scope validation → episodic store → audit event.

### Recall
Request + scope → policy filters → sparse/dense candidates → graph expansion → scoring → bounded context → retrieval trace.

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

1. Снять schema/code baseline и сохранить legacy behavior.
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
