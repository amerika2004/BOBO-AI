# Состояние проекта BoboAI

Обновлено: 1 января 2027 г.  
Последняя локально проверенная кодовая ревизия: 283ca92 (ветка main). Пользователь подтвердил на Windows: Ruff прошёл, 190 unit-тестов прошли, `ALL QUALITY CHECKS PASSED`. После этой проверки добавлены versioned step schema и типизированные TaskStep/TaskPlan/AgentResult schema v1. GitHub Actions run #142 подтвердил versioned steps; run #162 подтвердил typed contracts; run #169 — durable TaskPlan; run #176 — durable AgentResult storage. Последний CI: Ruff, 214 unit-тестов (25 optional voice tests skipped) и PowerShell parsing прошли на Windows/Python 3.12. Локальный Windows-прогон пользователя после этих изменений отдельно не выполнялся.

Это единственная актуальная сводка реализации. История изменений находится в CHANGELOG.md, целевая архитектура автономного инженера — в BOBOAI_AUTONOMOUS_ENGINEERING_BLUEPRINT.md, последовательность работ — в ROADMAP.md.

## Последняя проверка

Пользователь выполнил из D:\myLLM:

    git pull --ff-only origin main
    .\run_jarvis.cmd --check

Результат на ревизии c759180 (исторический baseline до последующих изменений task lifecycle):
- Ruff для src и tests: успешно.
- unittest discovery: 189 тестов, OK.
- Итог: [PASS] ALL QUALITY CHECKS PASSED.

Это подтверждает статический анализ и unit-тесты на локальной Windows-среде. Это не подтверждает полный ручной E2E-сценарий, голосовой цикл, реальный tool-call с Ollama или нагрузочный тест.

## Рабочая среда

- Репозиторий: amerika2004/BOBO-AI, ветка main.
- Локальный проект: D:\myLLM.
- Python: 3.12; виртуальное окружение: .venv.
- ОС: Windows 10.
- API/Web UI: http://127.0.0.1:8765.
- Ollama: http://127.0.0.1:11434.
- Модели: qwen3:8b (primary), qwen3-coder:30b (coding), bge-m3 (embeddings), qwen2.5vl:7b (vision).
- Оборудование: Intel Core i7-4790, RTX 3060 12 GB, 32 GB RAM.

Версии моделей, доступность устройств, свободные ресурсы и состояние процессов нужно перепроверять перед измерениями. Конфигурация выше — зафиксированная рабочая среда, а не телеметрия текущего запуска.

## Реализовано и покрыто тестами

| Область | Текущее состояние | Граница подтверждения |
|---|---|---|
| Локальный чат и API | Реализованы | Unit-тесты API и клиента; полный пользовательский сценарий отдельно не запускался в этой проверке |
| Маршрутизация моделей | Primary / coding / embeddings, общая точка допуска inference | Unit-тесты маршрутизации и ResourceManager; автоматический benchmark моделей ещё не реализован |
| Инструменты | Реестр схем, диспетчеризация, scoped permissions | Unit-тесты; не означает безусловного доступа к ОС |
| Безопасность веба | Проверки Origin и account/session boundaries | Unit-тесты; полный security audit не проводился |
| Память | SQLite, диалоги, записи, задачи, поиск, проектный индекс и семантические компоненты | Unit-тесты; полнота извлечения требует отдельного benchmark |
| Планирование | Сохранение планов и результатов базового планировщика | Unit-тесты; не эквивалентно автономному долговременному оркестратору |
| Coding workflow | Отдельная coding-модель, tool loop, подтверждаемая подготовка файлов, проверки проекта | Unit-тесты маршрутизации, инструментов и проверок |
| Engineering task lifecycle | Создание задачи, состояния running/completed/blocked, обнаружение прерываний и scoped recovery context | Базовый жизненный цикл покрыт тестами; автоматическое продолжение с точной точки ещё не реализовано |
| Streaming checkpoints | Tool events сохраняются в SQLite по мере streaming выполнения; при ошибке сохраняется накопленный журнал | Тесты проверяют persistence и запрет записи в не-running задачу; 189 тестов прошли локально |
| Исследователь | Поиск DuckDuckGo и чтение публичных HTTP-страниц | Unit-тесты; интерактивный браузер и JavaScript не поддерживаются |
| Голос и vision | Имеются отдельные реализации и тесты | Полный E2E на оборудовании не подтверждён текущим прогоном |
| Git / Windows tools | Ограниченные операции чтения, статуса и безопасного запуска allowlisted действий | Unit-тесты; произвольное выполнение команд не является разрешённой возможностью |

## Последние изменения: streaming checkpoint-и и защита переходов

В src/jarvis/task_execution.py формируется ограниченный JSON-снимок промежуточного ответа и tool events. record_engineering_progress обновляет результат только у первого шага задачи со статусом running. Streaming Code Mode записывает checkpoint после получения события инструмента и до передачи события клиенту. Обработчики ошибок завершают задачу с уже собранными событиями.

Ограничения:
- Сохраняется ограниченный снимок до 20 tool events, а не неограниченный append-only журнал.
- Текущая инженерная задача представлена одним верхнеуровневым шагом с исходным запросом.
- Восстановление передаёт сохранённое состояние следующему запросу как контекст и требует повторно проверить файлы/Git; это не автоматическое продолжение исполнения с точной точки.
- Checkpoint не доказывает, что изменения файлов были применены или проверены.

## Что ещё предстоит

1. Durable engineering workflow: TaskPlan и AgentResult schema v1 теперь сохраняются в SQLite; TaskPlan и ordered steps пишутся атомарно, AgentResult хранится идемпотентно с SHA-256 integrity check. Реальная интеграция AgentResult в agent handoff, зависимости, leases/heartbeats и evidence/artifact lifecycle ещё предстоят.
2. Безопасное возобновление: классификация уже выполненных действий, идемпотентность, защита от повторения side effects.
3. Независимая проверка: reviewer, критерии приёмки, привязка тестов и результатов к шагам.
4. Repository intelligence: символы, импорты, граф зависимостей, точечный выбор тестов, инвалидация по содержимому.
5. Documentation lifecycle: синхронное обновление архитектуры, требований, статуса, roadmap и changelog вместе с кодом.
6. Измерение качества: повторяемый benchmark моделей и E2E сценариев, метрики latency/RAM/VRAM и регрессий.
7. Security hardening: модель разрешений, изоляция, аудит, подтверждение критических действий и проверка восстановления.

## Следующий инженерный приоритет

Развить текущую одношаговую инженерную задачу в типизированный многошаговый workflow: план и шаги должны сохраняться отдельно, иметь проверяемые переходы состояний, результаты и ссылки на доказательства. Сначала изучить planning.py, task_execution.py, схемы SQLite и API-интеграцию, затем расширять существующие механизмы без создания второго параллельного orchestrator.

## Правила достоверности

- Реализовано не означает проверено в целевой среде.
- Локально подтверждены только проверки, явно указанные выше.
- Исторические измерения скорости не являются текущим benchmark.
- Наличие UI или модуля не доказывает полноценность E2E-сценария.
- Не публиковать секреты, PIN, токены или приватную память.
- Резервную систему не возвращать без отдельной просьбы пользователя.


### Дополнительное изменение после последней локальной проверки

В task_execution.py усилены переходы состояния шага:
- resolve_step теперь разрешает ручное разрешение только для шага со статусом blocked; активный running шаг нельзя сбросить или завершить извне во время выполнения.
- run_next завершает шаг условным UPDATE только если он всё ещё running и проверяет rowcount. Это защищает от перезаписи состояния, изменённого конкурентной операцией.
- Добавлен потоковый unit-тест: пока исполнитель удерживает шаг в running, попытка resolve_step отклоняется; после завершения исполнитель успешно переводит шаг в completed.

На ревизии c8afec4 пользовательский прогон подтвердил все 190 unit-тестов, включая новый конкурентный сценарий. Ruff завершился с двумя замечаниями в самом тесте: порядок импортов и BLE001 из-за перехвата Exception. В ee495a3 тест переведён на ThreadPoolExecutor/Future, чтобы исключение передавалось в основной поток без широкого except; импорты упорядочены. После исправления ee495a3 GitHub Actions run #131 подтвердил успешные Ruff, Python unit tests и PowerShell script parsing. На c8afec4 локально были подтверждены 190 тестов; локальный Windows-прогон именно ee495a3 ещё не выполнялся.


## Версионирование шагов планировщика

В `src/jarvis/planning.py` сохраняемые шаги нового плана теперь записываются в JSON-конверте с `schema_version: 1`. Чтение проверяет версию и структуру до исполнения. Старые строки вида `{"kind": "...", "instruction": "..."}` продолжают читаться для совместимости. Неизвестные версии и некорректные типы отклоняются как контролируемая ошибка плана. Это первый миграционный шаг; полные контракты TaskPlan, TaskStep и AgentResult добавлены отдельно; зависимости шагов, persistence полного плана и интеграция AgentResult в handoff ещё не реализованы.

Проверка versioned step schema: GitHub Actions run #142 (`61febc5`) успешно выполнил Ruff, Python unit tests и PowerShell parsing. Последняя локальная проверка пользователя относится к 283ca92 (190 тестов + Ruff); локальный Windows-прогон новых изменений ещё не выполнялся.


## Типизированные контракты задач и агентов — 2027-01-01

Добавлен модуль `src/jarvis/task_contracts.py` без внешних зависимостей:
- `TaskStep` проверяет тип шага, инструкцию, точную структуру и ограничения длины.
- `TaskPlan` проверяет schema version, цель, число шагов и каждый TaskStep; поддерживает JSON round-trip.
- `AgentResult` задаёт статусы success/failed/blocked/needs_approval, ограниченные summary, evidence, artifacts, tests и risks; поддерживает JSON round-trip.
- `planning.create_plan` валидирует ответ модели через TaskPlan до создания задачи и сохранения шагов. Существующий формат SQLite и чтение legacy step rows сохранены.

Граница реализации: TaskPlan теперь сохраняется в отдельной таблице task_plans вместе с schema_version и JSON payload; set_plan атомарно записывает envelope и упорядоченные pending steps в task_steps. get_plan проверяет payload и совпадение версии в колонке. Legacy step-only задачи остаются читаемыми и возвращают None из get_plan. AgentResult schema v1 сохраняется в agent_results с idempotency key на основе SHA-256 payload hash, проверкой payload hash и task/agent/version metadata; чтение поддерживает фильтр по агенту. Это durable storage API, но фактический agent handoff пока не вызывает его автоматически. Зависимости, leases/heartbeats, evidence с content hash и lifecycle handoff остаются следующими этапами. GitHub Actions run #176 успешно выполнил Ruff, 214 unit-тестов (25 optional voice tests skipped) и PowerShell parsing на Windows/Python 3.12. Локальная проверка пользователя отдельно не выполнялась.


## Durable TaskPlan persistence — следующий increment

В `src/jarvis/task_execution.py` добавлены `set_plan` и `get_plan`. `set_plan` проверяет TaskPlan через контрактную схему и в одной SQLite-транзакции сохраняет полный JSON envelope в `task_plans` и соответствующие шаги в `task_steps`. Повторная запись плана/шагов запрещена. `get_plan` повторно валидирует JSON и сверяет schema_version из payload с колонкой таблицы. Старые задачи, где есть только task_steps, не мигрируются автоматически и возвращают `None` из `get_plan`. GitHub Actions run #169: Ruff, 210 unit-тестов (25 optional voice tests skipped) и PowerShell parsing — успешно на Windows/Python 3.12. Локальная проверка пользователя отдельно не заявляется.

## Durable AgentResult storage — следующий increment

Добавлены функции record_agent_result и get_agent_results в task_execution.py. Запись требует AgentResult и принадлежность task текущему owner profile. Одинаковый результат одного агента для задачи сохраняется идемпотентно по SHA-256 payload hash. При чтении повторно проверяются контракт, schema_version, task_id, agent_id и hash. Результаты можно читать по задаче или фильтровать по agent_id. Автоматический вызов этих API из реальных агентов/handoff ещё не подключён. GitHub Actions run #176: Ruff, 214 unit-тестов (25 optional voice tests skipped) и PowerShell parsing — успешно на Windows/Python 3.12. Локальная проверка пользователя отдельно не выполнялась.
.

## AgentResult execution integration — 2027-01-01

Планировщик теперь преобразует результат каждого успешно проверенного шага в типизированный AgentResult и сохраняет его автоматически: research → researcher, analyze → analyst, write → writer. Для исследовательского шага в evidence попадают URL найденных страниц; summary содержит текстовый результат, выводы или названия источников. Неверифицированный шаг не создаёт AgentResult.

Запись AgentResult и перевод task_step в completed выполняются в одной SQLite-транзакции. Если запись результата не удаётся, транзакция откатывается, шаг переводится в blocked и требует явного разрешения перед повтором. Существующий API record_agent_result/get_agent_results и legacy вызовы run_next без фабрики результата сохранены. Добавлены интеграционные тесты планировщика, evidence URL, атомарности записи и отказа при неуспешной проверке.

Изменение подготовлено в ветке feature/agent-result-execution-integration. GitHub Actions run #184 на Windows/Python 3.12 прошёл: Ruff, 217 unit-тестов (25 optional voice tests skipped из-за отсутствия sounddevice) и PowerShell parsing. Локальная проверка пользователя отдельно не выполнялась.

## Dependency-aware planning and typed agent context — 2027-01-01

TaskStep теперь содержит depends_on — ограниченный список индексов более ранних шагов. TaskPlan валидирует граф: запрещены отрицательные, повторные, boolean, текущие и будущие индексы. Для старых TaskPlan без dependency metadata сохраняется прежняя последовательная семантика; новые планы обязаны явно указывать массив зависимостей, включая пустой массив для независимых шагов.

Добавлен AgentContext schema v1: task_id, цель, позиция текущего шага, TaskStep и строго проверенные AgentResult от объявленных зависимостей. AgentResult связывается с позицией шага через необязательное поле step_position, поэтому старые записи остаются читаемыми. Planner передаёт агенту только успешные типизированные результаты указанных зависимостей; нерелевантные результаты не попадают в prompt. Research-шаг также получает verified dependency context в поисковом запросе.

Планировщик по-прежнему выполняет шаги последовательно; это изменение вводит граф зависимостей и фильтрацию контекста, но не параллельное выполнение. Добавлены тесты графа, обратной совместимости, валидации AgentContext и выборочной передачи контекста. GitHub Actions run #196 на Windows/Python 3.12 прошёл: Ruff, 224 unit-теста (25 optional voice tests skipped из-за отсутствия sounddevice) и PowerShell parsing. Локальная проверка пользователя отдельно не выполнялась.


## Task Monitor UI — реализация в ветке

В разделе «Задачи» добавлена панель «Инженерные процессы»: она показывает активные и заблокированные задачи, состояние lease без fencing token, agent_id, время последнего heartbeat и expiry, а также статусы и прогресс сохранённых шагов. Данные обновляются вручную и автоматически раз в 5 секунд, только пока открыт раздел задач. Истёкшая аренда явно помечается как требующая проверки; UI не пытается автоматически перезапустить задачу. Изменения находятся в ветке feat/task-monitor-ui; CI и ручная проверка в браузере ещё не подтверждены.


## Task Monitor UI — 2027-01-01 (ветка feat/task-monitor-ui)

В разделе «Задачи» добавлена панель активных и заблокированных инженерных процессов: состояние lease без fencing token, agent_id, heartbeat/expiry, прогресс и статусы шагов. Ручное и автоматическое обновление раз в 5 секунд работает только при открытом разделе. Истёкшие аренды требуют ручной проверки; UI не запускает side effects повторно. GitHub Actions run #253 для первой ревизии панели прошёл; последующие изменения локализации ещё требуют отдельного CI.

## Индивидуальные языковые настройки — 2027-01-01 (ветка feat/task-monitor-ui)

Добавлена настройка языка профиля device/ru/en/ka, хранящаяся в существующем SQLite profile_preferences по owner_id. Режим device определяет язык через navigator.languages/navigator.language; клиент передаёт locale в /chat, сервер разрешает язык по сохранённому выбору профиля и добавляет инструкцию в системный prompt. Ручной выбор имеет приоритет над языком устройства. Добавлены начальные UI-каталоги RU/EN/KA и настройки в профиле. Настройки переживают очистку браузерного кеша, поскольку источник истины — серверная SQLite, а не localStorage. Полный перевод всех динамических сообщений интерфейса и voice/TTS пока требует отдельной проверки/доработки; CI для этой ревизии ожидается.

## Task Lease / Heartbeat — 2027-01-01 (реализация в ветке)

Добавлен durable lease слой в существующий SQLite task store:
- task_leases хранит owner profile, agent_id, случайный fencing token, heartbeat timestamp и срок действия.
- claim_task сериализует захват через SQLite BEGIN IMMEDIATE и уникальный task_id; конкурентный исполнитель получает отказ.
- heartbeat_task продлевает только ещё действующую аренду с точным owner/agent/token; истёкшую аренду нельзя оживить.
- run_next принимает необязательные agent_id + lease_token и проверяет владение перед запуском и атомарной фиксацией результата/завершения шага.
- planning.execute_plan поддерживает fencing; автономный complete_goal получает lease до запуска, а API /tasks/{id}/run требует claim credentials.
- API добавляет claim, heartbeat, release, чтение lease status без выдачи fencing token и scoped recovery истёкших lease.
- recover_expired_leases и повторный claim переводят истёкшую задачу и все её незавершённые steps в blocked. Потенциально выполненные side effects автоматически не повторяются: требуется проверка и явное разрешение.
- Release разрешает только blocked/completed: pending без review запрещён; устаревший токен не может освободить аренду.

Добавлено 14 unit-тестов на конкурентный claim, owner/agent/token fencing, heartbeat, истечение, recovery, legacy running tasks и release. Для долгих плановых шагов включён keepalive thread.  Проверки GitHub Actions и локальный Windows прогон для этой ветки пока не заявляются.

Дополнительно подключён тот же lease/fencing к инженерному coding lifecycle: begin_engineering_task захватывает lease; streaming checkpoints и finish требуют точный agent/token; старые running tasks без lease блокируются для review, а активные lease другого процесса не прерываются. Для non-stream и streaming coding chat запущен keepalive heartbeat на время модели/tool loop; tool checkpoints также продлевают аренду.


## Language preference hardening — 2027-01-01 (ветка fix/device-language-negotiation)

Уточнено определение языка устройства: клиент передаёт упорядоченный список navigator.languages, сервер проверяет до 10 локалей и выбирает первую поддерживаемую (ru/en/ka), не переходя преждевременно на English из-за неподдерживаемого первого языка. Сохранена совместимость со старым одиночным device_language; пустой список использует legacy значение. Ручной выбор профиля всегда имеет приоритет. Контекст пользователя, приветствия и формы обращения добавляются в system prompt на том же языке, что и ответ. Прогресс Task Monitor и даты heartbeat форматируются на выбранной локали.

Настройка уже хранится в owner-scoped SQLite profile_preferences и переживает очистку кеша после повторного входа. PR #10 с Task Monitor и базовой индивидуальной локализацией смержен; GitHub Actions run #273 прошёл. Эта ветка закрывает fallback локалей и язык персонального обращения; её CI ещё ожидается. Ручной browser E2E на локальном экземпляре не заявляется.


### Дополнение: локализация интерфейса и web voice

Основные статические разделы интерфейса и динамические состояния чата, памяти, задач, исследований, устройств, Coding Mode, Composer, Vision, Community и журнала действий переведены на RU/EN/KA. Изменение языка обновляет открытые динамические представления. Web STT теперь получает язык профиля (ru/en/ka); XTTS синтезирует ru/en, а для ka используется браузерный SpeechSynthesis, если он доступен. Если в браузере нет голоса для выбранного языка, показывается локализованная ошибка. Это не меняет отдельный локальный desktop voice manager.

## Task Evidence / Artifact lifecycle — 2027-01-01

Добавлены typed TaskEvidence/TaskArtifact contracts schema v1, owner-scoped SQLite metadata и SHA-256 payload integrity. Research steps сохраняют URL/title/content hash; результаты research/analyze/write сохраняются как immutable content-addressed Markdown artifacts. Metadata AgentResult/evidence/artifact фиксируются одной транзакцией с завершением шага. API предоставляет owner-scoped metadata для evidence/artifacts/results и integrity-checked download из выделенного task_artifacts root. UI задач показывает шаги, agent summaries, источники, hashes и скачивание результатов.

Engineering coding сохраняет полные project check reports (точная команда, exit code, duration, stdout/stderr) и Git diff artifacts. Git diff теперь включает HEAD revision и SHA-256 содержимого изменённых staged/working-tree файлов; если file hash недоступен, сохраняется hash diff-секции. Неуспешные/timeout проверки блокируют задачу. Перед сохранением артефактов и checkpoints выполняется redaction credentials/bearer/private-key. MIME type проверяется перед выдачей HTTP Content-Type, а agent_id evidence/artifact обязан совпадать с владельцем активной lease.

Добавлен независимый reviewer pass: полный Git diff, user request, author summary и project check outputs; reviewer возвращает строгий JSON approve/block с findings. Любой непустой diff требует успешный project check и approve reviewer; malformed response, provider failure, truncated diff и major/blocker finding блокируют задачу. Отчёт сохраняется как review_report.

GitHub Actions run #478 прошёл: JavaScript syntax, Ruff, 277 unit tests (25 optional voice tests skipped) и PowerShell parsing. Локальный Windows/browser E2E пользователя ещё не выполнялся.


### Git diff completeness hardening — 2027-01-01

Engineering review diff now compares the full working tree against HEAD (staged + unstaged), includes non-ignored untracked UTF-8 text files and records SHA-256 content hashes. Binary, oversized, unreadable, symlink/escaping, invalid-path or over-limit untracked changes mark the diff truncated so the independent reviewer fails closed. Explicit staged-only mode also reports an incomplete diff when untracked files are present. GitHub Actions run #479 passed the combined evidence/localization branch (280 tests, 25 optional voice tests skipped); run #483 validates this additional hardening.


Engineering completion now requires a successful complete `git_diff` snapshot even when the task is read-only or no changes are expected. An empty non-truncated diff is accepted as proof of no modifications; missing, failed or truncated snapshots block completion. The Coding Mode prompt explicitly requires this final snapshot.
