# Архитектурные решения и открытые вопросы

## Принятые стартовые решения

### ADR-CM-001 — Сохранить текущий SQLite backend на этапе аудита
**Статус:** принято предварительно.

Причина: BoboAI уже использует SQLite, FTS5 и локальные семантические компоненты. Смена backend до измерения bottleneck увеличит миграционный риск и стоимость эксплуатации.

Условие пересмотра: доказанная проблема конкурентности, объёма, latency или traversal, которую нельзя решить текущей архитектурой.

### ADR-CM-002 — Разделить scaffold learning и parameter learning
**Статус:** принято.

Изменение процедур/политик не называется дообучением весов. Parameter-level training имеет отдельный dataset, privacy, licensing, replay и rollback gate.

### ADR-CM-003 — Hard security filters до scoring
**Статус:** принято.

Scope, authorization, provenance validity и policy restrictions не могут быть переопределены высокой similarity или salience.

### ADR-CM-004 — Не повышать procedural memory автоматически
**Статус:** принято.

Новые стратегии остаются кандидатами до replay/regression validation и versioned promotion.

## Открытые вопросы для baseline

- Какие таблицы и поля текущей SQLite схемы уже покрывают episode, provenance, scope, timestamps и audit?
- Как устроены explicit memory commands, suggestions, approvals и learning.py?
- Где именно формируется retrieval query и как смешиваются lexical/semantic scores?
- Как реализована invalidation semantic cache при update/delete?
- Как изолируются account/profile memories во всех API путях?
- Есть ли append-only audit trail или только operational logs?
- Какие данные можно безопасно использовать в synthetic practice?
- Какие реальные ограничения CPU/RAM/VRAM и фоновых задач на целевой машине?
- Какие memory UI routes и API уже существуют, и какие из них можно расширить?

## Правило

Каждое новое архитектурное решение фиксируется с контекстом, альтернативами, последствиями, статусом и условиями пересмотра.

### ADR-CM-005 — Promotion only from persisted, content-bound evaluation artifacts
**Статус:** принято.

Promotion не принимает caller-supplied pass booleans. Evaluation artifact хранит digest, owner/candidate binding, evaluator/reviewer identity, результаты replay/regression/independent review и срок действия. Artifact привязан к каноническому snapshot всех семантически значимых полей candidate; promotion проверяет его в той же транзакции, что и lifecycle transition. Explicit forget удаляет связанные artifacts.

Последствия: кандидаты не могут попасть в active memory через простой внутренний вызов с поддельными флагами. До интеграции настоящего replay runner и изолированного critic pipeline promotion остаётся недоступным через HTTP API.

### ADR-CM-006 — Independent critic must use a distinct model route
**Статус:** принято предварительно.

OllamaCandidateReviewer использует ModelRouter role reviewer и fail-closed отклоняет fallback на primary model, включая очевидный alias с суффиксом :latest. Конфигурация требует JARVIS_REVIEWER_MODEL, отличающийся от JARVIS_MODEL.

Ограничение: разные имена моделей не доказывают независимость весов/поставщика или отсутствие общей уязвимости. Production policy должна учитывать реальную идентичность модели, доверенную конфигурацию, отдельный prompt/context и проверку benchmark gaming.

