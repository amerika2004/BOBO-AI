# Архитектура реализации когнитивной памяти BoboAI

## 1. Текущая исходная точка

По состоянию репозитория на момент создания документации существует пакет `src/jarvis/memory/`:
- `store.py` — SQLite persistence;
- `context.py` — сборка контекста;
- `retrieval.py` — лексическое/семантическое ранжирование;
- `semantic.py` — локальный кеш векторов памяти;
- `project_index.py` и `project_semantic.py` — индекс и семантический поиск по проекту;
- `commands.py`, `suggestions.py` — команды и предложения записей;
- `learning.py` находится на уровне `src/jarvis/` и требует отдельного анализа вместе с call sites.

Это инвентаризация имён модулей, а не подтверждение полного соответствия целевой спецификации. В частности, наличие семантического кеша не доказывает полноценный dense retrieval, а learning suggestions не равны автономному scaffold learning.

## 2. Целевая декомпозиция

| Домен | Ответственность | Существующая точка интеграции |
|---|---|---|
| Working context | Бюджет, приоритеты, компрессия | memory/context.py |
| Episodic | События, outcome, causal links | memory/store.py + task lifecycle |
| Semantic | Факты, сущности, отношения, версии | memory/store.py, semantic.py |
| Procedural | Версионированные стратегии и guardrails | новый модуль после аудита |
| Retrieval | Sparse+dense+graph, score и trace | memory/retrieval.py |
| Consolidation | Judge, extraction, validation, promotion | существующая learning.py — проверить |
| Governance | Scope, trust, provenance, audit, forgetting | store.py и отдельные сервисы после анализа |
| Observability | метрики и retrieval traces | API + UI |

## 3. Рекомендуемая стратегия

- Сначала сохранять SQLite как локальный источник истины; не вводить Postgres/Qdrant без измеренного bottleneck.
- Не дублировать project index и personal memory: это разные домены с разными scope и политиками.
- Все новые схемы версионировать; миграции должны быть идемпотентны и проверяться на legacy fixtures.
- Все retrieval-запросы должны принимать явный scope, а не полагаться на фильтрацию только в UI.
- Разделить scoring и hard authorization filters. Высокий similarity не может вернуть запрещённую запись.
- Процедурные записи хранить отдельно от фактов и требовать promotion gate.
- Audit events проектировать так, чтобы они не копировали чувствительное содержимое без необходимости.
- Обеспечить атомарность между статусом задачи, AgentResult и событием консолидации там, где они связаны.

## 4. Потоки данных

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

## 5. Нефункциональные требования

- Local-first, Windows-compatible, Python 3.12.
- Не добавлять обязательные платные API.
- Ограничивать CPU/RAM/VRAM и длительность фоновых работ.
- Не блокировать интерактивный чат длительной консолидацией.
- Все фоновые операции имеют cancellation, timeout, bounded batch и status.
- Crash recovery и повторный запуск должны быть идемпотентны.
- Логи не должны раскрывать секреты или приватное содержимое.
- Adapter boundaries не должны привязывать доменную модель к конкретному LLM framework.

## 6. Миграционный подход

1. Снять schema/code baseline и сохранить legacy behavior.
2. Ввести контракты и миграции additive-first.
3. Добавить тесты совместимости существующих баз.
4. Переключать чтение/запись поэтапно, без двойного источника истины.
5. Сравнивать retrieval на фиксированном dataset.
6. Удалять legacy путь только после доказанной эквивалентности и отдельного решения.

## 7. Решения, которые нельзя принимать до baseline

- Замена SQLite на Postgres/Qdrant/graph DB.
- Изменение embedding model или размерности существующего индекса.
- Автоматическое удаление или массовая миграция пользовательских memories.
- Автоматическая запись процедур в активный scaffold.
- Дообучение весов основной модели.
