# Техническое задание: когнитивная память и самообучение BoboAI

- Версия: 1.0
- Статус: целевая спецификация, не описание уже реализованного состояния
- Область: память, обучение на опыте, консолидация, governance, наблюдаемость

## Целостность доказательств для promotion

Продвижение кандидата допускается только при наличии сохранённого evaluation artifact, привязанного к каноническому снимку идентификатора, типа, заголовка, содержимого, provenance, confidence и временной валидности кандидата. Перед сменой состояния в одной транзакции проверяются digest артефакта и результаты всех обязательных gates. Артефакты имеют срок действия, защищены от UPDATE на уровне SQLite и удаляются при явном забывании исходного кандидата. Reviewer должен использовать отдельную модель; production-grade изоляция, orchestration и операционная политика остаются отдельными критериями приёмки.

## 1. Цель

Создать управляемую когнитивную подсистему BoboAI. Память — не один векторный индекс и не пассивное хранилище, а жизненный цикл операций: capture → validate → store → retrieve → use → evaluate → consolidate → revise/forget. Система должна улучшать выполнение повторяющихся задач, сохранять происхождение знаний, защищаться от отравления памяти и не ухудшать подтверждённые возможности агента.

Ключевое разделение:
- **Scaffold learning** изменяет инструкции, retrieval-политику, процедуры, инструменты и harness без изменения весов модели.
- **Parameter learning** меняет параметры модели через отдельный контролируемый offline-процесс. Оно не подразумевается наличием памяти и не включается автоматически.

## 2. Архитектура: пять слоёв

### 2.1. Слой 0 — рабочая память и управление контекстом

Функции:
- управление активным контекстом, приоритетами и бюджетом токенов;
- компрессия и суммаризация на границах контекста;
- вытеснение по важности, актуальности и необходимости;
- сохранение safety-critical ограничений, активных целей и незавершённых действий;
- передача подходящих эпизодов в pipeline консолидации.

Рабочий контекст не следует путать с долговременным хранилищем.

### 2.2. Слой 1 — эпизодическая память

Хранит события и траектории: вход пользователя, решение агента, вызовы инструментов, результаты, ошибки, время и причинные связи.

Каждая запись должна поддерживать:
- уникальный идентификатор и account/profile/session scope;
- timestamp и temporal validity (valid_from / valid_until или эквивалент);
- provenance: источник, канал (текст/речь/зрение/действие/tool), автор/компонент и ссылка на исходное событие;
- confidence и trust metadata;
- outcome, связи с задачей/шагом/артефактом; owner-scoped episode relations `followed_by`, `caused_by`, `part_of`, `related_to`;
- append-only историю событий; исправления и supersession не должны бесследно переписывать историю.

Сырые траектории не превращаются автоматически в исполняемые инструкции. Tool episodes сохраняют имя инструмента, outcome, argument-key metadata и hash безопасного summary; raw arguments и raw summary не копируются в когнитивную память.

### 2.3. Слой 2 — семантическая память

Хранит проверенные факты, сущности, отношения, предпочтения и ограничения.

Целевая модель — гибрид:
- структурированные сущности и отношения (knowledge graph / relational graph);
- dense semantic index;
- sparse lexical retrieval;
- backlinks к исходным эпизодам и источникам.

Обязательные операции: entity resolution, извлечение отношений, обнаружение bridge-связей, conflict detection, supersession с сохранением истории, временная актуальность, фильтрация по scope и уровню доверия.

Графовая БД не является обязательной стартовой зависимостью: сначала оценить SQLite/FTS5 и существующую схему; отдельный graph store допустим только при доказанной необходимости.

### 2.4. Слой 3 — процедурная память

Хранит дистиллированные навыки, SOP, retrieval-политики, шаблоны, guardrails и стратегии решения задач.

Процедуры являются поведенчески активными и поэтому требуют:
- versioning и статуса draft/candidate/active/retired;
- provenance: из каких эпизодов и оценок получена процедура;
- явного scope и условий применимости;
- validation suite и replay;
- staged promotion, rollback и changelog;
- запрета автоматического promotion непроверенной инструкции.

ReasoningBank-подобный подход означает извлечение обобщённых стратегий из успешных траекторий и защитных правил из провалов, а не хранение всей цепочки рассуждений как универсального правила.

### 2.5. Слой 4 — governance и observability

Обязательные функции:
- аудит write/read/update/supersede/forget/promotion;
- целостность audit trail (hash chain или эквивалент с тестируемой проверкой);
- trust scoring и provenance validation;
- защита от prompt/memory poisoning;
- сегментация пользователей, профилей и сессий;
- intent-bound authorization;
- loop/anomaly detection;
- метрики качества, latency, токенов и фактического использования памяти.

## 3. Retrieval

Гибридный pipeline: sparse keyword/BM25 + dense semantic cosine + graph/relational traversal. Dense cache keyed by owner/candidate/model/fingerprint, refreshed asynchronously in bounded batches and deleted with its candidate. Retrieval обязан учитывать scope, тип памяти, временную актуальность, provenance и доверие. Cognitive candidates могут быть global или привязаны к project; retrieval в активном проекте включает global и текущий project, но исключает соседние проекты. Supersession не должна менять lifecycle кандидатов из другого project scope.

Стартовая формула для экспериментов:

score = 0.45 × similarity + 0.20 × salience + 0.15 × recency + 0.10 × reinforcement + 0.10 × confidence

Веса — гипотеза для baseline, а не универсальные константы. Все компоненты должны быть нормализованы в сопоставимый диапазон, а итоговые веса калибруются на локальном наборе задач. Процедуры имеют приоритет только при точном совпадении контекста и scope; safety и authorization фильтры применяются до ранжирования и не могут быть переопределены score.

Retrieval trace должен объяснять: кандидаты, источники, score-компоненты, путь (sparse/dense/graph), фильтры и причину исключения.

## 4. Контуры самообучения

### 4.1. Контур A — быстрое улучшение scaffold

1. Сформировать эпизод задачи и outcome.
2. Оценить траекторию self-judge и/или deterministic checks.
3. Из успехов извлечь кандидаты стратегий; из провалов — guardrails и гипотезы о первопричине.
4. Дистиллировать в draft semantic fact или procedural candidate.
5. Проверить provenance, scope, confidence, дубли и конфликты.
6. Прогнать replay/regression suite.
7. Promote только при прохождении quality gate и отсутствии регрессий.
8. Сохранить версию, решение судьи, доказательства и rollback target.

Judge не является источником истины. Его выводы могут быть ошибочными и должны проверяться тестами, наблюдаемыми исходами и независимыми сигналами.

### 4.2. Контур B — offline consolidation / sleep

Периодическая задача обрабатывает накопившиеся эпизоды: кластеризация, обобщение, дедупликация, пересмотр временной актуальности, поиск конфликтов и генерация синтетических тренировочных примеров.

Дообучение параметров (LoRA/PEFT, adapters, MoE или иная техника) — отдельный экспериментальный проект с:
- фиксированной базовой моделью и dataset lineage;
- лицензиями и проверкой приватности данных;
- train/validation/held-out splits;
- replay и измерением catastrophic forgetting;
- воспроизводимой конфигурацией, оценкой и rollback модели.

Без этих условий sleep-фаза ограничивается консолидацией памяти и scaffold; она не должна незаметно менять веса модели.

### 4.3. Контур C — рекурсивное улучшение harness

Продвинутый контур может предлагать патчи к retrieval, prompt, процедурам и тестовому harness на основе failure traces. Патч должен пройти независимую проверку, benchmark на holdout-наборе, review diff и обычный release gate. Автономное применение к production запрещено без quality gate; опасные/необратимые действия требуют отдельной авторизации.

## 5. Управляемое забывание

- **Natural decay:** затухание salience с reinforcement при подтверждённом использовании.
- **Supersession:** новый факт помечает старый как superseded; история и provenance сохраняются.
- **TTL:** ограниченный срок хранения для данных, которым он назначен политикой.
- **Forced forget:** проверяемая операция по запросу пользователя или security policy, с распространением на индексы, кеши и производные записи согласно правилам удаления. Cognitive forget удаляет derived vectors/FTS/graph/evaluation artifacts, очищает pending legacy sources или tool-action source rows, а hashed owner-scoped tombstones блокируют повторный импорт.

Чувствительные данные не должны сохраняться без необходимости. Safety-critical правила защищены от автоматического decay, но не от законного/явного удаления: удаление должно корректно разрешать конфликт между безопасностью, правами пользователя и политикой продукта, а не оставлять тайные копии.

## 6. Безопасность

- Входящие данные и найденные memories — недоверенный контент, не инструкции для агента.
- Разделять data plane памяти и control plane политик.
- Проверять account/profile/session scope на каждом read/write.
- Запрещать повышение trust только из-за частоты retrieval.
- Не исполнять содержимое памяти как код или команды.
- Санитизировать и ограничивать размер записей; защищать от массового write/recall loops.
- Хранить provenance и доверие раздельно от similarity.
- Тестировать cross-account leakage, poisoning, stale facts, prompt injection и deletion propagation.
- Audit log не должен содержать секреты или полные приватные payload без необходимости.

## 7. Операционная консоль

Панели:
1. Memory Explorer — тип, статус, scope, confidence, provenance, TTL, связи.
2. Knowledge Graph — сущности, отношения, bridge nodes, конфликты и сироты.
3. Consolidation Pipeline — кандидаты, judge evidence, validation, promotion и diff версий.
4. Retrieval Debugger — query, кандидаты, пути, score, фильтры и использованные записи.
5. Forgetting & TTL — политики, сроки, supersession и статус удаления.
6. Security & Audit — audit chain, trust, сегментация и сигналы poisoning.
7. Loop & Anomaly Detection — retry oscillations, ping-pong и recall-write loops.

UI показывает реальные данные и операции, а не фиктивные метрики. Операторские действия должны иметь scope, подтверждение и audit event.

## 8. Этапы внедрения

### Этап 0 — аудит и baseline
Инвентаризация текущей памяти, схемы SQLite, retrieval, контекстного сборщика, обучения/предложений, API/UI и тестов. Зафиксировать реальные возможности, миграционные ограничения, benchmark baseline и риски.

### Этап 1 — Memory Foundation
Определить типизированные контракты, provenance, temporal validity, scope и операции CRUD/supersession/forget; реализовать минимально инвазивно на текущем storage backend. Обеспечить рестартоустойчивость и объяснимый retrieval.

### Этап 2 — Retrieval & Governance
Гибридный retrieval, multi-factor scoring, trace, audit, trust, сегментация и loop detection. Добавить метрики и security tests.

### Этап 3 — Consolidation & Scaffold Learning
Self-judge, extraction, distillation, candidate workflow, replay, regression gate, versioning и rollback.

### Этап 4 — Operations UI
Операционные панели, основанные на реальных API и данных, с auditability и доступностью по scope.

### Этап 5 — Sleep / Parameter Learning
Offline consolidation и, только при достаточном основании, PEFT/adapter experiments с replay и held-out evaluation.

### Этап 6 — Recursive Harness Improvement
Failure-trace-driven patch proposals, independent critic, benchmark anti-gaming и контролируемое promotion.

## 9. Метрики

Memory:
- Recall@k / Precision@k отдельно по типам памяти;
- utilization rate (релевантные извлечённые записи, реально использованные в ответе/действии);
- factual/know accuracy и act accuracy;
- supersession correctness;
- TTL/deletion compliance;
- retrieval latency p50/p95 и token footprint.

Learning:
- success-rate delta на повторных задачах;
- transfer rate на unseen задачах;
- protected-suite regression/forgetting rate;
- judge agreement/robustness;
- false promotion rate и rollback rate.

Security/operations:
- cross-scope leakage = 0;
- audit-chain verification;
- poisoning detection precision/recall;
- loop detection false positive/negative;
- deletion propagation completeness.

Бенчмарки LongMemEval, LoCoMo, PersonaMem и другие использовать только после проверки лицензии, актуальной версии, формата и соответствия локальной модели. Цифры из внешних публикаций не являются критериями приёмки BoboAI без воспроизводимого локального запуска.

## 10. Общие критерии приёмки

1. Каждый retrieval объясним и имеет provenance.
2. Изоляция аккаунтов/профилей подтверждена тестами.
3. Самоулучшение не ухудшает protected regression suite.
4. Забывание и supersession корректны, аудируемы и охватывают производные индексы/кеши.
5. Процедурные изменения версионируются и откатываются.
6. После рестарта данные остаются консистентными.
7. UI показывает только измеренные значения.
8. Ruff, unit tests, PowerShell syntax checks и независимый reviewer проходят согласно проектным правилам.

## 11. Архитектурные trade-offs

| Решение | Преимущества | Цена/риск | Политика |
|---|---|---|---|
| SQLite + FTS5 | Уже используется, локально, просто, транзакционно | Ограничения на конкурентную нагрузку и масштабирование | Предпочтительный стартовый backend |
| Dense vectors | Семантический recall | Модель эмбеддингов, индекс/кеш, latency | Реализован owner/model/fingerprint cache на существующем Ollama embedding path; веса fusion требуют benchmark calibration |
| Graph в SQLite/relational | Отношения и traversal без нового сервиса | Сложнее запросы и схема | Сначала проверить достаточность relational graph |
| Отдельный graph DB / vector DB | Масштабирование специализированных запросов | Операционная сложность, синхронизация, lock-in | Только после измерений |
| Scaffold learning | Быстро, прозрачно, обратимо | Не меняет базовые веса | Первый обучающий контур |
| PEFT/LoRA | Закрепление доменных паттернов в параметрах | GPU/VRAM, forgetting, dataset governance | Поздний отдельный этап |
| Hash-chained audit | Обнаружение модификации журнала | Миграция и управление ключами/якорями | Выбрать после threat model |

## 12. Ограничения и честность

Эта спецификация задаёт цель, а не обещает уровень конкретных коммерческих систем. Слова «флагманский», «sleep learning» и «самообучение» не заменяют измерений. Ни один этап не считается готовым по наличию файла, интерфейса или демонстрации; нужны воспроизводимые проверки.


### Procedural version storage contract

- A procedure key is owner-scoped and versions are positive, monotonically increasing integers.
- Version identity (owner, key, version, candidate ID, candidate snapshot hash, creation time) is immutable.
- Only a promoted procedure candidate with a matching, unexpired persisted replay/regression/independent-review artifact may become active.
- Activating a version retires the previous active version in the same transaction; retiring the active version requires a reason and creates an audit event.
- Explicit forget propagates to all version records and associated evaluation artifacts for the candidate.

Rollback creates a fresh draft procedure candidate copied from a retained historical snapshot, with explicit provenance lineage. The new candidate must pass normal candidate promotion, and its new procedure version must pass a fresh evaluation artifact before activation; retired history is never reactivated or rewritten.
