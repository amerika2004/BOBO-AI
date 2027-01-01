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
