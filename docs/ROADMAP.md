# Дорожная карта BoboAI

Обновлено: 1 января 2027 г.  
Основание: локальная проверка пользователя на 283ca92 (Ruff + 190 unit-тестов). GitHub Actions run #162 подтвердил typed contracts; durable TaskPlan persistence прошёл GitHub Actions run #169: Ruff, 210 unit-тестов (25 optional voice tests skipped) и PowerShell parsing. AgentResult storage прошёл GitHub Actions run #176: Ruff, 214 unit-тестов (25 optional voice tests skipped) и PowerShell parsing. Локальный Windows-прогон новой ревизии не заявляется.

Статус реализации и доказательства находятся в STATUS.md. Целевая архитектура автономного инженера описана в BOBOAI_AUTONOMOUS_ENGINEERING_BLUEPRINT.md.

## P0 — Надёжный многошаговый инженерный workflow (текущий приоритет)

Уже реализовано:
- Базовое создание инженерной задачи и верхнеуровневого шага.
- Состояния running, completed и blocked.
- Обнаружение задач от предыдущего процесса.
- Scoped recovery context с требованием проверить фактическое состояние файлов/Git до повтора side effects.
- Streaming checkpoint-и: tool events сохраняются в SQLite до отправки события клиенту.
- Ограничение размера снимка и событий.
- Сохраняемые шаги планировщика записываются с `schema_version: 1`; чтение legacy-строк сохранено.
- Добавлены версионированные контракты TaskStep, TaskPlan и AgentResult с проверкой структуры, типов, статусов и ограничений размера.
- Полный TaskPlan сохраняется в `task_plans`; `set_plan` атомарно записывает envelope и упорядоченные `task_steps`, `get_plan` проверяет версию; legacy step-only задачи поддерживаются.
- AgentResult schema v1 сохраняется в `agent_results` идемпотентно по SHA-256 payload hash; чтение проверяет hash и metadata, поддерживает фильтр по agent_id.
- Локально на 283ca92: Ruff и 190 unit-тестов прошли. Изменения versioned plan прошли GitHub Actions run #142; typed task contracts прошли run #162: Ruff, 203 Python unit-теста и PowerShell parsing.

Осталось:
1. Подключить AgentResult storage к реальным agent handoff; добавить зависимости шагов и evidence/artifact lifecycle.
2. Реальные шаги плана отдельно от исходного пользовательского запроса.
3. Завершение шага уже защищено условным переходом running → completed; resolve_step допускает ручное разрешение только blocked. Осталось ввести атомарные claim/lease/heartbeat и полный набор transition API.
4. Evidence и артефакты каждого шага с привязкой к версии файлов.
5. Восстановление с проверкой идемпотентности и неоднозначных side effects.
6. Тесты на сбои между переходами, повторный запуск, конкурирующие обновления и recovery.
7. Достоверное отображение этапов и подтверждений в UI.

Критерий завершения: многошаговая задача переживает остановку процесса; после запуска система различает завершённые, незавершённые и требующие проверки шаги, не повторяет side effects вслепую и продолжает только после проверки критериев шага.


### Task Evidence / Artifact lifecycle — 2027-01-01

В ветке feat/task-evidence-artifacts добавлены типизированные evidence/artifact contracts, SQLite metadata с payload hash, content-addressed output files и атомарная фиксация metadata вместе с AgentResult/step completion. Researcher evidence включает URL/title/content hash; agent outputs сохраняются как локальные Markdown artifacts. Добавлены owner-scoped API чтения и integrity-checked download. Осталось связать реальные изменённые файлы/diff и точные результаты тестовых команд с artifacts/evidence, добавить provenance repository revision/file hash/line ranges там, где источник — код, и завершить UI E2E.

## P1 — Качество инженерных изменений

- Типизированные роли Architect, Researcher, Coder, Test Executor, Reviewer и Debugger.
- Независимая проверка diff и критериев приёмки для многофайловых и рискованных изменений.
- Привязка команд, exit code, длительности и вывода к задаче/шагу.
- Ограниченный repair loop с остановкой при повторяющейся ошибке и эскалацией качества.
- Сохранение preview/confirmation для файловых и критических операций.

## P2 — Понимание репозитория

- Индекс символов, импортов, тестов и связей модулей.
- Инкрементальная инвалидация по хешу содержимого, не только mtime/размеру.
- Контекст с provenance: путь, content hash, строки и ревизия.
- Точечный выбор тестов по изменённым модулям и зависимостям.
- Обновление индекса после записи, Git pull и смены ветки.

## P3 — Модельная маршрутизация и ресурсы

- Фиксированный набор русскоязычных задач: чат, инструменты, код, multi-file и debugging.
- Оценка качества по тестам и reviewer findings.
- Сравнение компактных coding-моделей с текущей coding-моделью.
- Метрики cold load, TTFT, tokens/sec, wall time, RAM/VRAM и repair cycles.
- Настройка admission, приоритетов и фоновых задач по измерениям текущего ПК.
- Не загружать несколько тяжёлых моделей без подтверждённого ресурса.

## P4 — Обучение и инженерный опыт

- Сохранять подтверждённые решения, ошибки и исправления с источниками.
- Разделять факты, гипотезы, выводы и пользовательские предпочтения.
- Дедупликация, поиск противоречий, актуальность и оценка полезности знаний.
- Версионирование повторно используемых навыков и регрессионные сценарии для них.

## P5 — Безопасность и эксплуатационная зрелость

- Проверить инструменты по модели разрешений и уровню риска.
- Изолировать команды и файловые операции в пределах зарегистрированного проекта.
- Аудит действий и отмена/откат там, где это возможно.
- Защита от prompt injection в файлах, страницах и tool outputs.
- Отдельный security review; unit-тесты не считать аудитом.
- Переносимая конфигурация и процедура восстановления без обязательных платных сервисов.

## P6 — Голос, зрение и интеграции

- E2E голоса на текущем оборудовании и задержка до первого звука.
- Проверка vision на реальных скриншотах и документах.
- LinkoArts через ограниченные проектные профили и подтверждаемые операции.
- Единые контракты между web, voice, research и engineering workflow.

## Правила

1. Не начинать следующий крупный этап до проверяемых критериев завершения текущего.
2. Не создавать второй orchestrator или параллельное хранилище без доказанной необходимости.
3. Каждое изменение сопровождается тестами и синхронным обновлением документации.
4. Готовым считать только то, для чего есть evidence.
5. После существенных обновлений пересматривать приоритеты и roadmap.
6. Оптимизировать качество и полное время выполнения, а не количество вызовов модели.


Последнее изменение после проверенной ревизии c759180: активный шаг нельзя разрешить, пока он находится в running; завершение шага теперь условное и проверяет, что состояние не изменилось. Добавлен regression test. Тест конкурентного перехода прошёл на c8afec4; Ruff нашёл две проблемы оформления/стиля в самом тесте. Исправление опубликовано в ee495a3 и подтверждено GitHub Actions run #131: Ruff, Python unit tests и PowerShell parsing прошли.


### Инкремент typed contracts — 2027-01-01

TaskStep, TaskPlan и AgentResult реализованы как immutable dataclasses с schema v1, строгой валидацией и JSON round-trip. Интеграция пока ограничена проверкой плана перед сохранением; SQLite по-прежнему хранит шаги отдельно, а агентный handoff ещё не использует AgentResult. Следующий шаг — durable envelope плана и привязка результата к task/step lifecycle.


### Durable TaskPlan persistence — 2027-01-01

Новый `task_execution.set_plan` валидирует TaskPlan и в одной SQLite-транзакции сохраняет JSON envelope в `task_plans` вместе с упорядоченными шагами в `task_steps`. `get_plan` повторно валидирует payload и версию. Старые задачи с шагами без plan envelope продолжают читаться без миграции. GitHub Actions run #169 подтвердил Ruff, 210 unit-тестов (25 optional voice tests skipped) и PowerShell parsing на Windows/Python 3.12.

### Durable AgentResult storage — 2027-01-01

Добавлены record_agent_result и get_agent_results: task ownership проверяется через MemoryStore; повторная идентичная запись идемпотентна по SHA-256; чтение проверяет payload hash, schema version и task/agent metadata. Фактический agent handoff ещё не подключён. GitHub Actions run #176 подтвердил Ruff, 214 unit-тестов (25 optional voice tests skipped) и PowerShell parsing на Windows/Python 3.12.


### AgentResult handoff integration — 2027-01-01

Реальное выполнение плановых шагов подключено к AgentResult: роли research/analyze/write фиксируются как researcher/analyst/writer, а evidence исследования сохраняет URL источников. AgentResult записывается в одной транзакции с переводом шага в completed; провал записи не оставляет ложного completed-состояния. Результат создаётся только после успешной проверки шага. Добавлены интеграционные и транзакционные regression tests.

Следующий этап после проверки этого increment: явные зависимости шагов и типизированная передача результатов между этапами вместо сбора произвольных JSON результатов из task_steps; затем — claim lease/heartbeat и безопасное восстановление после неоднозначного прерывания. GitHub Actions run #184 подтвердил Ruff, 217 unit-тестов (25 optional voice tests skipped из-за отсутствия sounddevice) и PowerShell parsing на Windows/Python 3.12.

### Dependency-aware typed agent context — 2027-01-01

Добавлены явные зависимости TaskStep и типизированный AgentContext. Каждый агент получает только verified AgentResult из позиций, перечисленных в depends_on; результаты привязаны к позиции исходного шага. Старые планы без dependency metadata сохраняют последовательную семантику. Новая JSON schema требует явного depends_on; пустой массив означает независимый шаг. Проверки запрещают forward/cyclic references и некорректные индексы.

Планирование и выполнение пока остаются последовательными. Следующий этап: claim lease/heartbeat и атомарный захват задач с безопасным recovery; затем — параллельное выполнение независимых шагов с ограничением ресурсов, cancellation и dependency-aware failure propagation. GitHub Actions run #196 подтвердил Ruff, 224 unit-теста (25 optional voice tests skipped из-за отсутствия sounddevice) и PowerShell parsing на Windows/Python 3.12.

### Task Lease / Heartbeat — 2027-01-01

Реализованы SQLite lease records, атомарный claim, heartbeat с fencing token, release, чтение состояния аренды и recovery истёкших lease. Плановое выполнение через complete_goal и защищённый API требует активную lease; run_next проверяет fencing до старта и перед commit результата. Истёкшая задача блокируется для проверки, а не автоматически повторяется. Добавлены четырнадцать unit-тестов конкурентности, владения, heartbeat и recovery; планировщик поддерживает автоматический keepalive активной lease.

Осталось перед закрытием этапа: проверить Windows/Python CI, провести API integration tests, проверить все legacy/internal task execution callers на обход lease и закрыть найденные race conditions. Параллельный scheduler пока не входит в этот этап.
Инженерный coding lifecycle также переведён на lease: активные процессы сохраняют ownership, stale/legacy running задачи блокируются для review, checkpoints и финализация fenced. Длительный streaming/non-stream coding loop поддерживает heartbeat keeper.
