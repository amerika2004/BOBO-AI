# Дорожная карта BoboAI

Обновлено: 1 января 2027 г.  
Основание: локальная проверка пользователя на 283ca92 (Ruff + 190 unit-тестов). GitHub Actions run #162 подтвердил typed contracts; durable TaskPlan persistence прошёл GitHub Actions run #169: Ruff, 210 unit-тестов (25 optional voice tests skipped) и PowerShell parsing. AgentResult storage прошёл GitHub Actions run #176: Ruff, 214 unit-тестов (25 optional voice tests skipped) и PowerShell parsing. Локальный Windows-прогон новой ревизии не заявляется.

Статус реализации и доказательства находятся в STATUS.md. Целевая архитектура автономного инженера описана в BOBOAI_AUTONOMOUS_ENGINEERING_BLUEPRINT.md.

## P0 — Надёжный многошаговый инженерный workflow

Реализовано в текущей линии разработки:
- Durable TaskPlan и AgentResult с versioned schema, проверкой payload hash и идемпотентной записью.
- Реальный handoff между research/analyze/write шагами: verified AgentResult создаётся только после успешной проверки и атомарно сохраняется с completed state.
- Явные зависимости TaskStep и dependency-scoped AgentContext: следующий агент получает только verified результаты объявленных зависимостей.
- SQLite Task Lease: атомарный claim, heartbeat, fencing token, защищённая фиксация шагов, release и recovery просроченных lease.
- Engineering coding lifecycle использует lease/checkpoints; legacy running tasks без аренды блокируются для review.
- Ветка feat/task-monitor-ui добавляет мониторинг lease, heartbeat/expiry и прогресса шагов в Web UI. Первая ревизия проходила CI; текущая ревизия с локализацией проверяется отдельно.
- Ветка также добавляет per-user язык интерфейса/ответов: автоматический язык браузера/устройства либо ru/en/ka; профильные настройки хранятся в SQLite.

Осталось:
1. Ввести типизированные evidence/artifact records с content hash, provenance, путём/URL, revision и привязкой к task/step.
2. Связать фактические тестовые команды, exit code, duration и краткие результаты с AgentResult и шагом.
3. Завершить API integration tests и аудит всех legacy/internal task execution callers на обход lease/fencing.
4. Проверить recovery после прерывания на каждом переходе и не допускать повторения неоднозначных side effects без проверки.
5. Довести UI до отображения evidence, artifacts, тестовых результатов и review/approval; выполнить browser E2E на локальном экземпляре.
6. Расширить локализацию на все динамические сообщения UI и проверить совместимость языка с voice/STT/TTS.

Критерий завершения: многошаговая задача переживает остановку процесса; система различает подтверждённые, незавершённые и требующие проверки шаги, сохраняет проверяемые evidence/artifact/test records и продолжает только после проверки критериев шага. UI показывает состояние, прогресс и доказательства без раскрытия секретов/fencing tokens.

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


### Индивидуальная локализация профиля — 2027-01-01

Добавлены per-user язык device/ru/en/ka, выбор автоматического языка устройства, серверное хранение настроек в SQLite и передача выбранного языка в системный prompt ответов. Начальные UI-переводы RU/EN/KA подключены к основным навигационным элементам и настройкам. Осталось: расширить покрытие всех статических/динамических UI сообщений, проверить голосовой синтез и локализацию ошибок/уведомлений, добавить browser/API integration tests и проверить восстановление настроек после очистки cache/site data и повторного входа.

### Task Monitor UI — 2027-01-01

Панель мониторинга активных/заблокированных инженерных задач реализована в ветке feat/task-monitor-ui; отображает lease/heartbeat/expiry и прогресс шагов, не раскрывая fencing token. Первая ревизия прошла CI; финальная ревизия с локализацией ожидает проверки.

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


### Task Monitor UI — реализация в ветке

В разделе задач добавлена панель состояния активных/заблокированных инженерных задач с lease heartbeat/expiry и прогрессом шагов. Автообновление выполняется только при открытом разделе; fencing token не передаётся в UI. После CI требуется ручная проверка в браузере, включая пустой список, истёкшую аренду и несколько задач.

### Task Lease / Heartbeat — 2027-01-01

Реализованы SQLite lease records, атомарный claim, heartbeat с fencing token, release, чтение состояния аренды и recovery истёкших lease. Плановое выполнение через complete_goal и защищённый API требует активную lease; run_next проверяет fencing до старта и перед commit результата. Истёкшая задача блокируется для проверки, а не автоматически повторяется. Добавлены четырнадцать unit-тестов конкурентности, владения, heartbeat и recovery; планировщик поддерживает автоматический keepalive активной lease.

Осталось перед закрытием этапа: проверить Windows/Python CI, провести API integration tests, проверить все legacy/internal task execution callers на обход lease и закрыть найденные race conditions. Параллельный scheduler пока не входит в этот этап.
Инженерный coding lifecycle также переведён на lease: активные процессы сохраняют ownership, stale/legacy running задачи блокируются для review, checkpoints и финализация fenced. Длительный streaming/non-stream coding loop поддерживает heartbeat keeper.


### Language locale negotiation hardening — 2027-01-01

Backend принимает упорядоченные browser/device locales и выбирает первую поддерживаемую локаль; ручной выбор профиля остаётся приоритетным, legacy одиночное поле API поддерживается. Персональный system context (имя, роль, приветствия и формы обращения) формируется на выбранном языке. Task Monitor использует локализованный формат прогресса и дат. Следующий этап локализации — покрытие оставшихся статических/динамических сообщений интерфейса и voice/TTS, затем browser E2E и проверка повторного входа после очистки site data.


### Language support — follow-up

Основные web UI views и динамические статусы локализованы на RU/EN/KA; Web STT следует выбранной локали, TTS использует XTTS для RU/EN и браузерный fallback для KA. Осталось проверить все редкие ветви UI и voice на Windows/browser E2E, проверить наличие грузинского системного голоса в целевых браузерах и при необходимости расширить набор локалей/голосовых моделей.

### Task Evidence / Artifact lifecycle — 2027-01-01

Реализованы typed AgentResult/TaskEvidence/TaskArtifact, owner-scoped API и integrity-checked downloads; Task UI показывает шаги, источники, summaries и артефакты. Engineering coding сохраняет project check reports и Git diff; независимый reviewer блокирует завершение при failed checks, malformed/truncated diff или major/blocker findings. Git diff evidence привязан к HEAD revision и SHA-256 файлов staged/working tree, с diff-section hash fallback. MIME headers и provenance agent_id fenced активной lease.

Осталось: browser E2E на локальном Windows экземпляре, line-range provenance для repo evidence и оценка reviewer quality на regression set. Untracked UTF-8 text files уже включаются в diff; нечитабельные/oversized/binary paths блокируют review.


### Mandatory diff snapshot gate — 2027-01-01

Каждая инженерная задача обязана завершаться полным git_diff snapshot, включая задачи без изменений. Отсутствующий/failed/truncated snapshot блокирует finish; пустой complete diff разрешает завершение read-only задачи без reviewer pass.
