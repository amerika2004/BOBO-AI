## 2027-01-02 — CI follow-up — Windows SQLite test cleanup

**Finding:** GitHub Actions run 53211935153 passed JavaScript syntax and Ruff, then failed one test: `test_schema_initialization_is_idempotent`. The test used `with sqlite_connection`, which commits/rolls back but does not close the connection. Windows therefore refused to remove the temporary SQLite file.

**Fix:** The test now uses the cognitive store's `_session()` context manager, which closes the connection deterministically. This is a test resource-lifecycle fix; production behavior is unchanged.

**Validation:** Awaiting the next Windows CI run.

---

## 2027-01-02 — IMPL-007 — Atomic dialogue suggestion review

**Статус:** Реализация внесена; локальные проверки/CI текущего head ещё не подтверждены.

**Изменено:**
- `suggestions.py`: review переведён на одну транзакцию `BEGIN IMMEDIATE`; проверка owner/pending, memory insert/update и финальный status update теперь атомарны.
- Повторная конкурентная операция получает `False`, если suggestion уже обработан; замена памяти также проверяет owner и kind внутри той же транзакции.
- `test_memory_advanced.py`: добавлены проверки двух конкурентных accept и reject без создания memory.

**Проверки:** предыдущий CI выявил 4 Ruff findings; исправлены три класса проблем в последующих коммитах. Новый CI run пока не появился. Полный тестовый gate не заявляется.

---

# Журнал инженерных действий

## 2027-01-02 — IMPL-006 — Migration dry-run CLI

**Статус:** В ПРОЦЕССЕ; read-only inventory доступен как Python API и CLI, локальный запуск не подтверждён.

**Изменено:**
- `migration.py`: добавлен CLI `python -m jarvis.memory.migration <database>` с JSON-отчётом; покрыты auxiliary tables `memory_vectors` и `learning_decisions`, а также старые схемы без owner columns.
- `test_memory_migration.py`: добавлены тесты owner attribution для vectors/decisions и JSON CLI.

**Проверки:** source/diff просмотрены; локальные тесты не запускались.

---

## 2027-01-02 — IMPL-005 — Versioned cognitive schema v2

**Статус:** В ПРОЦЕССЕ; migration step и regression test добавлены, фактический тестовый запуск не подтверждён.

**Изменено:**
- `cognitive.py`: schema version увеличена до 2; DB trigger вынесен в явный upgrade step v1→v2 и проверяет self-links, owner consistency и allowlisted relation types.
- `test_cognitive_memory.py`: проверяется повторный upgrade v1→v2, восстановление trigger и идемпотентная повторная инициализация.

**Проверки:** исходники/diff просмотрены через GitHub; Ruff/unit tests/CI не запускались.

---

## 2027-01-02 — IMPL-004 — Read-only migration inventory

**Статус:** ГОТОВО на уровне read-only dry-run реализации; фактический локальный запуск теста не подтверждён.

**Изменено:**
- Добавлен `src/jarvis/memory/migration.py`: инвентаризация legacy tables, подсчёт строк по owner/category/status, warnings для отсутствующих таблиц и записей без owner.
- Подключение к SQLite выполняется в `mode=ro` с `PRAGMA query_only=ON`; никакие legacy/cognitive таблицы не создаются и не изменяются.
- Добавлен `tests/test_memory_migration.py`: fixture с несколькими владельцами, подсчёт строк, отсутствие write effects и обработка отсутствующей базы.
- `MIGRATION_PLAN.md` синхронизирован с текущей границей dry-run.

**Проверки:** код и тест прочитаны через GitHub; локальный unittest/Ruff/CI не запускались. Тест неизменности БД написан, но его фактический PASS не заявляется.

---

## 2027-01-02 — IMPL-003 — Candidate lifecycle и UI review boundary

**Статус:** В ПРОЦЕССЕ; lifecycle primitives и reject path реализованы, release gate не запускался.

**Изменено:**
- `cognitive.py`: добавлены атомарные reject/supersede переходы с audit; supersession фиксируется графовой связью `supersedes`; promotion gates проверяют именно boolean `True`; provenance обязателен и не может быть пустым; episode timestamp требует ISO-8601 timezone; JSON сериализация запрещает NaN/Infinity.
- `api.py`: добавлен owner-scoped POST `/cognitive-memory/candidates/{id}/reject`; read endpoints возвращают только данные профиля.
- `interface/index.html` и `app.js`: Learning view показывает когнитивные кандидаты/эпизоды и позволяет явно отклонить draft; активная promotion из UI/API недоступна.
- `tests/test_cognitive_memory.py`: добавлены проверки idempotency/collision, timestamp timezone, строгих promotion gates и reject/supersede transitions.

**Граница безопасности:** независимый evaluator/replay pipeline ещё отсутствует, поэтому promotion не предоставлен через HTTP. UI не может активировать непроверенный candidate.

**Проверки:** GitHub diff и changed-file list просмотрены. GitHub Actions runs не появились; локальные Ruff, unittest, JavaScript syntax и Windows full gate не запускались.

---

## 2027-01-02 — IMPL-002 — Capture-only consolidation и идемпотентная когнитивная запись

**Статус:** В ПРОЦЕССЕ; кодовая интеграция worker выполнена, локальный/CI release gate ещё не подтверждён.

**Изменено:**
- `src/jarvis/memory/cognitive.py`: идемпотентная запись episodes/candidates; повторный ID с другим owner или содержимым отклоняется; добавлен bounded `list_episodes`; `list_candidates` получил лимит; DB trigger проверяет owner-consistent links и запрещает self-link.
- `src/jarvis/automatic_learning.py`: старый авто-accept web/task/dialogue suggestions удалён. Worker теперь записывает завершённые task episodes и staging draft candidates. Он не может продвигать их в активную память.
- `tests/test_automatic_learning.py`: старый тест, который требовал автоматического принятия без review, заменён на проверку draft-only/episode capture и повторного запуска.
- `docs/cognitive-memory/STATUS.md` и `ARCHITECTURE.md`: состояние и поток обучения синхронизированы с реализацией.

**Почему:** фоновый цикл не является независимым evaluator и не может считать совпадение текста доказательством истинности. Capture/staging отделены от promotion; активная память требует отдельного validation pipeline.

**Проверки:** diff просмотрен через GitHub. Локальные Ruff/unit tests и CI для текущего head SHA пока не получены; PASS не заявляется.

**Дополнительно:** добавлены owner-scoped `GET /cognitive-memory/episodes` и `GET /cognitive-memory/candidates` с bounded limit и разбором provenance/validation JSON; Learning UI показывает draft candidates и последние episodes; пользователь может явно отклонить draft через owner-scoped POST endpoint. Promotion endpoint намеренно не добавлен до реализации независимого evaluator.

**Остаточные риски:** UI показывает когнитивные данные и поддерживает reject; promote/revise/supersede UI controls ещё не подключены; task episode capture пока ограничен completed tasks; worker и legacy input tables работают параллельно. Не выполнена миграция уже сохранённых пользовательских memories.

**Следующий этап:** добавить HTTP owner-scope tests и candidate lifecycle/review controls; затем атомарный suggestion review и migration runner с dry-run.

---

## 2027-01-02 — IMPL-001 — Cognitive memory foundation

**Статус:** В ПРОЦЕССЕ; первый изолированный foundation внесён, интеграция и проверки ещё впереди.

**Изменено:**
- Добавлен `src/jarvis/memory/cognitive.py`: owner-scoped SQLite schema v1 для эпизодов, learning candidates, графовых связей и hash-chained audit.
- Добавлен `tests/test_cognitive_memory.py`: проверки owner isolation, promotion gate, audit chain и idempotent schema initialization.
- Добавлен `MIGRATION_PLAN.md`: mapping legacy data, dry-run, idempotent import, verification, shadow mode, cutover и rollback.
- README cognitive-memory обновлён: legacy behavior не является нормативным, совместимость означает только контролируемую миграцию.

**Ключевое решение:** кандидаты не становятся активными из-за автообработки, точного совпадения quote или confidence. Promotion требует replay, regression, независимой проверки и evidence refs. Переходы validated/promoted фиксируются внутри одной транзакции.

**Границы текущего изменения:** новый модуль пока не подключён к API или legacy worker; пользовательские данные не мигрировались и не изменялись; старый автоматический worker пока остаётся в приложении. Это намеренно изолированный первый этап, а не готовая замена.

**Проверки:** тесты добавлены, но пока не запускались. Ruff/полный проектный gate/CI не запускались. Никакого PASS не заявляется.

**Следующий этап:** проверить новый модуль и тесты, затем развить lifecycle, provenance и migration runner до интеграции с API.


Журнал фиксирует реальные действия в репозитории. Новые записи добавляются сверху. Не записывать план как выполненное действие.

## 2027-01-02 — AUDIT-003 — API scope, learning transactions и community boundaries

**Статус:** В ПРОЦЕССЕ (API/learning/community pass завершён на просмотренных маршрутах; полный stage 0 ещё открыт).

**Изучено:**
- `api.py` — auth/session helper и handlers для `/memory`, `/memory/page`, `/memory/suggestions`, `/learning`, `/learning/review`, `/memory/archive`, `/memory/suggestions/review`, `/shared/*`, `/preferences`;
- `memory/suggestions.py` полностью;
- `learning.py` полностью;
- `community.py` полностью;
- `store.py` — схема и начало lifecycle методов;
- `test_api_security.py`, `test_memory_advanced.py`, `test_automatic_learning.py`.

**Подтверждено:**
- `_require_auth()` формирует `MemoryStore` с owner_id текущей сессии; просмотренные memory/learning handlers используют этот профильный store. POST handlers проходят same-origin guard.
- `learning.review()` — полезный атомарный образец: `BEGIN IMMEDIATE`, candidate lookup, memory insert и status update внутри одной транзакции.
- `review_suggestion()` остаётся неатомарной: pending SELECT, create/update memory и status UPDATE происходят в разных sessions. Конкурентные accept способны создать дубликаты; конфликт accept/reject также не сериализован.
- Shared knowledge намеренно доступна между профилями, `mine` вычисляется по owner; import создаёт отдельную personal copy. Preferences изолированы по owner. Shared context помечает опубликованный контент как непроверенный.
- Удаление conversation не удаляет `conversation_records`; существующий тест явно закрепляет сохранение host record. Поэтому удаление чата и полное забывание данных — разные операции.
- API `/memory` create и archive, suggestion review и learning review используют owner-scoped `self.user_memory`; exact DELETE routes и полная цепочка forget propagation ещё требуют проверки.

**Проверки:** чтение исходников/тестов через GitHub. Локальные тесты и CI не запускались.

**Production code:** не менялся.

## 2027-01-02 — AUDIT-004 — Delete/archive semantics и UI asset mapping

**Статус:** В ПРОЦЕССЕ.

**Изучено:** `MemoryStore.set_memory_archived`, `delete_memory`, `delete_conversation`, API `do_DELETE`, `interface/assets/boboui-lab-v2/app.js` и список UI assets.

**Подтверждено:**
- Archive — reversible flag, данные остаются в основной SQLite таблице и не участвуют в default retrieval.
- Hard delete memory удаляет owner-scoped row; vector cache FK cascade возможен при включённых foreign keys, но полная проверка всех derived indexes/caches ещё нужна.
- Delete conversation не является full forget: messages переносятся в `conversation_records`, tool actions отвязываются, затем удаляется active conversation/messages. Существующий behavior сохраняет host history.
- Frontend memory/learning orchestration находится в `app.js` и дополнительных UI modules; полный mapping всех JS API calls ещё не завершён.

**Проверки:** исходники просмотрены через GitHub; локальные тесты/CI не запускались. Production code не менялся.

## 2027-01-02 — AUDIT-003 — API scope, learning transactions и community boundaries

**Статус:** В ПРОЦЕССЕ (дополнительный проход завершён; stage 0 ещё открыт).

**Изучено дополнительно:**
- `memory/project_index.py`, `project_semantic.py`;
- `interface/index.html` — разметка Memory/Learning и project index;
- API route inventory в `src/jarvis/api.py`;
- `test_memory.py`, `test_memory_advanced.py`, `test_memory_history.py`, `test_automatic_learning.py`, `test_project_context.py`, `test_project_index_refresh.py`, `test_project_semantic.py`, `test_api_security.py`.

**Новые подтверждённые факты:**
- Project source index — отдельная SQLite база с files/chunks/hash и отдельным chunk vector cache; lexical + semantic результаты объединяются RRF.
- Project refresh удаляет stale chunks и files; отдельный async refresh path запускает daemon thread.
- UI сейчас содержит базовые Memory/Learning views, фильтры и project index refresh, но не полноценные cognitive/observability dashboards из ТЗ.
- API route inventory охватывает memory CRUD/page/archive, suggestions/review, learning collect/review, project index и task lifecycle.
- `test_automatic_learning.py` содержит `test_consolidates_once_without_manual_review`, то есть авто-принятие не просто случайное поведение worker, а закреплённый текущим тестом контракт.
- `suggestions.review_suggestion` использует отдельные DB sessions для чтения pending row, записи memory и обновления status. Есть окно гонки при параллельном accept; требуется атомарная транзакция и regression test.
- Existing tests cover базовые owner isolation, archive, semantic cache invalidation, project index refresh и learning provenance, но не доказывают long-horizon recall, causal graph, replay gate, TTL/supersession или end-to-end forget propagation.

**Проверки:** только чтение исходников и тестов через GitHub. Локальные Ruff/unit tests/CI не запускались; результаты не заявляются.

**Изменённые файлы:** `docs/cognitive-memory/STATUS.md`, `ARCHITECTURE.md`, этот журнал. Production code не менялся.

**Следующий шаг:** закончить полный API auth/scope и community/context audit, изучить schema migration and deletion paths, затем подготовить gap matrix и локальный baseline checklist.

## 2027-01-02 — AUDIT-001 — Первичный code-level audit memory core

**Статус:** В ПРОЦЕССЕ (первый проход по core завершён; stage 0 не закрыт).

**Изучены исходники:** `memory/store.py`, `context.py`, `retrieval.py`, `semantic.py`, `commands.py`, `suggestions.py`, `learning.py`, `automatic_learning.py`, частично `api.py`.

**Изучены тесты:** `test_memory_retrieval.py`, `test_memory_page.py`, `test_learning.py`.

**Подтверждённые наблюдения:**
- SQLite store хранит conversations/messages, memories, tasks, tool_actions; memory kinds: long_term/project/knowledge/experience.
- Memory records имеют owner scope, source, confidence, tags, timestamps, archive flag. Отдельной first-class event/episode schema и процедурного слоя в изученном store не найдено.
- Retrieval объединяет lexical overlap и optional embedding cosine; semantic cache находится в SQLite и обновляется background thread.
- Context budget — символы, default 2400; context builder добавляет community/style и project source context.
- Learning candidates из web/task имеют provenance/evidence/observed_at и доступны для review.
- Критичный gap: API startup автоматически запускает `automatic_learning.start()` с периодом 60 секунд. Consolidator автоматически принимает определённые web/task candidates и dialogue suggestions без независимого replay/regression validation. Это противоречит требованию promotion gate.
- Semantic vector table имеет FK cascade при hard delete memory rows; archived records исключаются из обычного retrieval. Обновлённые записи переиндексируются через fingerprint mismatch.

**Проверки:** исходники и тестовые файлы прочитаны через GitHub. Локальные Ruff/unit tests/CI в этом шаге не запускались. Поэтому никакого PASS по тестам не заявляется.

**Изменённые файлы:** только документация `docs/cognitive-memory/STATUS.md` и этот журнал. Production code не менялся.

**Риски/ограничения:** ещё не проверены UI, project index, все API branches, concurrency, full schema migrations, owner isolation across all tables, benchmark/security coverage. Обнаруженное авто-принятие не исправлялось до завершения baseline и оценки тестов/совместимости.

**Следующий шаг:** продолжить stage 0 аудит UI, project index, community context, API и всех связанных тестов; затем оформить полный gap matrix и решение по безопасному promotion gate.

## 2027-01-02 — DOC-001 — Создание документационного пакета

**Статус:** ГОТОВО (создание файлов); проверка всей документационной навигации — В ПРОЦЕССЕ.

**Действия:**
- Проверена корневая структура репозитория и существующая папка `docs/`.
- Изучены README, DEVELOPMENT, STATUS и архитектурное описание.
- Найден существующий пакет `src/jarvis/memory/`: store, context, retrieval, semantic, project index, suggestions.
- Создана отдельная папка `docs/cognitive-memory/`.
- Добавлены спецификация, целевая архитектура, статусы, журнал, план тестирования и решения.

**Результат:** документационная основа создана. Код приложения на этом шаге не менялся. Тесты приложения не запускались, поскольку изменения относятся только к Markdown.

## Шаблон следующей записи

- Дата / ID:
- Область:
- Статус: ГОТОВО / В ПРОЦЕССЕ / НЕ ГОТОВО
- Исходное состояние:
- Изменённые файлы:
- Причина и решение:
- Проверки (точные команды и результаты):
- Diff/reviewer:
- Риски и остаточные ограничения:
- Следующий этап:


## 2027-01-02 — RET-001 — Изолированный cognitive retrieval

**Статус:** реализация добавлена; CI-проверка новых изменений ожидается.

**Изменения:**
- Добавлен `CognitiveMemory.retrieve_promoted()` для sparse lexical recall активных promoted candidates.
- Scope и lifecycle filtering выполняются в SQL до ранжирования: только записи текущего owner со state `promoted`; draft/rejected/superseded не попадают в кандидаты.
- Добавлен explainable result trace: score, matched terms, lexical/graph reason, source candidate и relation.
- Реализован ровно один graph hop по `related_to`, `supports`, `derived_from`; graph expansion не использует `contradicts` или `supersedes` и не рекурсивен.
- Добавлены тесты на owner isolation, draft exclusion, supersession, bounded graph expansion и invalid inputs.

**Ограничения:** retrieval не подключён к chat context/API/UI; dense fusion, temporal validity, BM25/FTS, negative evidence, trace исключённых кандидатов и calibration ещё не реализованы. Это первый проверяемый sparse baseline, а не завершённый retrieval subsystem.

**Проверки:** commit `71116cfd` до этих изменений прошёл GitHub Actions run #584 (JS syntax, Ruff, Python unit tests, PowerShell parse). Новые commits `bbf46a3`, `d7d8552`, `5249ce2` ещё не имеют подтверждённого CI результата. Локальные тесты не запускались.

**Следующий шаг:** дождаться/запустить CI на актуальном head, исправить замечания, затем реализовать dense+sparse fusion и temporal filtering с измеримым test corpus.


## 2027-01-02 — RET-002 — Temporal validity for cognitive candidates

**Статус:** реализация и regression tests добавлены; CI для текущего head ожидается.

**Изменения:**
- Cognitive schema поднята с v2 до v3. Идемпотентная миграция добавляет nullable valid_from и valid_until и индекс для owner/state/validity.
- create_candidate() принимает ISO-8601 validity boundaries, требует timezone, нормализует timestamp в UTC и отклоняет пустые/некорректные интервалы.
- Повторное создание с тем же ID теперь также проверяет validity boundaries.
- retrieve_promoted() исключает future и expired candidates до lexical scoring; те же temporal filters применяются к graph neighbours.
- Candidate listing возвращает validity metadata.
- Добавлены tests на UTC normalization, future/expired filtering, invalid intervals и временную валидность graph expansion; schema migration tests обновлены до v3.

**Ограничения:** validity задаётся при создании и пока не имеет отдельной audited update API; retrieval остаётся sparse lexical и не подключён к chat context. Часы берутся из системного UTC clock; injectable clock для полностью контролируемых TTL tests — следующий hardening step.

**Проверки:** CI run #597 успешно завершился на предшествующем head 802eb3f4, до RET-002. Для новых изменений CI ещё не запускался; локальный Windows gate не запускался. PASS для текущего head не заявляется.

**Следующий шаг:** проверить текущий head на Windows CI, исправить lint/test regressions, затем реализовать audited validity updates и dense+sparse retrieval baseline.


## 2027-01-02 — RET-003 — Audited validity updates

**Статус:** реализация и regression tests добавлены; CI для актуального head ожидается.

**Изменения:**
- Вынесена общая UTC-нормализация validity boundaries с timezone-aware ISO-8601 validation.
- Добавлен set_candidate_validity(): owner-scoped transactional update для draft/active promoted candidates с обязательной причиной и audit event.
- Отклонённые и superseded candidates не могут быть изменены через этот путь; invalid interval не записывается.
- Добавлены тесты на изменение active retrieval, owner isolation, terminal lifecycle protection, invalid intervals и audit-chain integrity.

**Проверки:** CI run #618 проверяет head 00e31d49 (до RET-003); его результат ещё не завершён. Текущий head 8be1adea не имеет подтверждённого CI результата. Локальный Windows gate не запускался.


## 2027-01-02 — GOV-001 — Explicit cognitive candidate forgetting

**Статус:** реализация и regression tests добавлены; CI для актуального head ожидается.

**Изменения:**
- Добавлен forget_candidate(): owner-scoped hard delete candidate в одной транзакции.
- Перед удалением очищаются все incoming/outgoing graph links текущего owner; candidate исчезает из candidate listing и retrieval.
- Audit chain сохраняет только ID события, SHA-256 digest причины и число удалённых links; текст причины и candidate payload не копируются в новый audit event.
- Добавлены tests на полное удаление связей, owner isolation, минимизацию audit details и целостность hash chain.

**Ограничения:** cognitive candidate vectors/caches пока не существуют; после появления производных индексов forget propagation должна расшириться на них. Эпизоды, которые могут упоминать candidate ID в provenance, пока не редактируются автоматически; отдельная политика episode redaction нужна до полного forget cutover.


## 2027-01-02 — replay artifact prototype и timestamp normalization

- Нормализованы timestamps эпизодов к UTC до записи и сравнения при идемпотентном повторе; добавлен timezone regression test.
- Добавлен модуль memory/evaluation.py: replay получает и текст candidate, и входной пример; artifact связывает candidate content hash, evaluator version, reviewer identity, case outcome hashes и три результата (replay/regression/independent review).
- verify() перепроверяет artifact digest, owner/candidate binding, candidate content hash и согласованность JSON с relational pass flags.
- Добавлен tests/test_cognitive_evaluation.py для candidate binding, content mutation, owner isolation, tamper detection и fail-closed results.
- Важно: pipeline пока не интегрирован с CognitiveMemory.promote_candidate; callbacks остаются доверенными локальными адаптерами, поэтому независимость reviewer и production promotion gate ещё не подтверждены. Не считать prototype завершённой системой promotion.
- Исправлена устаревшая документация о неатомарности suggestions.review_suggestion: текущая реализация и конкурентные тесты используют одну транзакцию.

- Promotion больше не принимает caller-supplied PromotionEvidence booleans. Теперь он требует persisted artifact ID, проверяет artifact digest, owner/candidate binding, все три pass flags и canonical snapshot полного candidate в транзакции; изменение validity/title/provenance/content/confidence/kind аннулирует ранее созданный artifact.
- Добавлен DB trigger, запрещающий UPDATE evaluation artifacts; тест подтверждает отказ изменения и сохранность валидности исходного artifact.
- Переписаны cognitive memory tests: lifecycle/retrieval scenarios теперь получают artifacts через replay pipeline; добавлен regression test на mutation между evaluation и promotion.

- Evaluation artifacts now carry a bounded TTL (default one hour, maximum seven days); verification rejects expired artifacts. Legacy artifact rows without the new expiry column are migrated fail-closed by setting expiry to their original creation time.

- Добавлен OllamaCandidateReviewer: использует отдельный ModelRouter reviewer role, structured JSON output, bounded inputs, prompt-injection-aware system instruction и fail-closed behavior при одинаковой с primary модели, malformed decision, risks или недоступности reviewer. Требует JARVIS_REVIEWER_MODEL, отличный от JARVIS_MODEL.
- Добавлены unit tests на distinct-model enforcement, malformed review, material risks, reviewer failure и input bounds.


## 2027-01-02 — GOV-002 — Evaluation session closure and reviewer audit detail

- Все SQLite-соединения в ReplayEvaluationPipeline теперь закрываются явно через contextlib.closing; транзакционный context manager оставлен для commit/rollback. Исправление направлено на Windows CI, где незакрытые connection handles блокировали удаление временных SQLite файлов.
- OllamaCandidateReviewer возвращает валидированное structured decision с rationale и risks, а не только boolean. Evaluation artifact включает это решение в canonical JSON и digest; verify() проверяет структуру решения и соответствие review pass flag.
- Structured risks блокируют passing review даже при approved=true. Некорректные/неподдерживаемые ответы преобразуются в fail-closed rejection с безопасной диагностикой.
- Добавлены тесты на сохранение rationale/risks, tamper-resistant verification и блокировку review с рисками.
- Production orchestration всё ещё не подключена: callbacks остаются внутренними доверенными адаптерами, поэтому это не объявляется завершённым production promotion service.


## 2027-01-02 — RET-004 — Owner-scoped FTS5/BM25 retrieval

- Добавлен FTS5 индекс cognitive_candidate_fts для candidate title/content; candidate ID и owner ID хранятся как unindexed fields.
- Insert/update/delete triggers синхронизируют индекс в той же SQLite транзакции, что и основную запись. Initial backfill выполняется один раз через cognitive_fts_metadata.
- Retrieval использует FTS5 BM25 с повышенным весом title и комбинирует BM25 rank с прежним title/body lexical score и confidence. Trace включает bm25_rank, bm25_score, matched terms и reason.
- Owner, promoted state и temporal validity применяются в SQL до выдачи FTS hits. Graph expansion остаётся ограниченным одним hop и не создаёт unanchored results.
- При SQLite build без FTS5 или operational error сохраняется lexical fallback; FTS5 не становится обязательной runtime dependency.
- Candidate forgetting очищает FTS row через delete trigger в той же транзакции; добавлен тест на owner isolation и индексный lifecycle.
- Dense retrieval, calibrated hybrid fusion, live chat integration и retrieval quality benchmarks остаются открытыми задачами.


## 2027-01-02 — RET-005 — Bounded cognitive recall in chat context

- Добавлен cognitive_memory_context(): запрашивает только owner-scoped promoted candidates через cognitive retrieval, ограничивает форматируемый фрагмент по символам и не выводит provenance payload.
- Chat context теперь включает этот блок после legacy memory/style/shared context; отсутствующие/повреждённые cognitive storage paths не ломают обычный разговор.
- Вставка явно маркирует candidate content как данные, а не инструкции, чтобы снижать риск instruction laundering из сохранённого текста.
- Для owner_id=None используется отдельный legacy/default cognitive namespace, совпадающий с namespace фоновой консолидации.
- Добавлен tests/test_cognitive_context.py: promotion-only inclusion, draft exclusion, owner isolation, bounded output и default owner path.
- Context budget пока character-based, а не tokenizer-aware; global budget allocator и dense retrieval остаются отдельными задачами.


## 2027-01-02 — RET-006 — Read-only cognitive schema detection on chat path

- Added CognitiveMemory(..., initialize=False) for read paths that must not run schema DDL or rebuild indexes on every conversation turn.
- The non-initializing path detects schema-v3 tables/columns and FTS availability only; retrieval returns an empty result when the cognitive schema is absent.
- cognitive_memory_context() now uses this read-only initialization mode, so legacy databases are not modified merely because a chat context is assembled.
- Added a regression test proving that calling cognitive recall does not create cognitive tables in a legacy-only database.
- Worker/explicit store initialization continues to own schema migration and FTS backfill.


## 2027-01-02 — GOV-003 — Project-scoped cognitive memory

- Cognitive schema поднята до v4; добавлена nullable project колонка и индекс owner/state/project/validity. Миграция v3→v4 идемпотентна и сохраняет существующие записи как global (project=NULL).
- create_candidate() принимает project scope; повторное использование ID с другим project отклоняется. Полный candidate snapshot включает project, поэтому прежнее evaluation evidence не может быть повторно использовано после изменения scope.
- retrieve_promoted() фильтрует owner, promoted state, project scope и temporal validity до ранжирования. В контексте проекта доступны global и записи этого проекта; записи других проектов исключены. Graph expansion соблюдает тот же scope.
- supersede_candidate() не позволяет кандидату из одного проекта supersede запись другого проекта, чтобы не скрывать глобальные/чужие по scope знания.
- Chat context передаёт активный project в cognitive retrieval; Learning UI показывает project/global scope.
- Добавлены миграционные, retrieval, idempotency, supersession и chat-context tests.


## 2027-01-02 — EPI-003 — Causal and temporal episode relationships

- Cognitive schema поднята до v5; добавлена cognitive_episode_links с owner-scoped source/target, relation allowlist и индексами по обоим направлениям.
- DB trigger запрещает self-links, cross-owner links и неизвестные relation types. Supported relations: followed_by, caused_by, part_of, related_to.
- link_episodes() атомарно проверяет ownership, вставляет idempotently и добавляет audit event только при фактическом создании связи; list_episode_links() проверяет owner до выдачи.
- API добавляет owner-scoped GET `/cognitive-memory/episode-links`. Background consolidation теперь фиксирует отдельные task.step.completed episodes с hash инструкции вместо raw step text/results и связывает шаги в порядке выполнения; последний шаг связывается с task.completed episode.
- Добавлены тесты на owner isolation, self/unknown links, idempotency, audit integrity и end-to-end capture упорядоченных task steps.
- Отдельные tool-call episodes, per-step timestamps и причинные links для tool actions остаются следующим этапом; текущая реализация не копирует сырые аргументы/результаты инструментов.


## 2027-01-02 — EPI-004 — Tool-action episode capture

- Background consolidation now includes owner-scoped tool_actions, including tool name, completed/failed status, argument-key metadata, conversation/session provenance and outcome.
- Raw tool arguments and raw summary text are not copied into cognitive episode payloads; only a SHA-256 digest of the summary is retained.
- Tool-only owners are included in run_cycle owner discovery, so tool events are not skipped when no task/learning row exists.
- Added regression coverage proving tool summary text is absent from the cognitive episode while the digest and safe metadata are present.


## 2027-01-02 — EPI-005 — Episode link explorer surface

- list_episodes() now returns owner-scoped link metadata for each listed episode; source/target queries are split to stay below conservative SQLite parameter limits.
- GET /cognitive-memory/episode-links exposes the links for one owned episode. The Learning UI shows causal-link counts and identifies tool events by tool name.
- Added regression coverage that episode listing includes the causal links created by consolidation.
- Full interactive Knowledge Graph visualization and edge editing remain future UI work; the current surface is read-only.


## 2027-01-02 — UI-003 — Cognitive retrieval debugger

- Added owner-scoped GET /cognitive-memory/retrieve with query, optional project scope and bounded top-k.
- The endpoint returns active promoted candidates only and includes retrieval reason, score, matched terms, BM25 rank/score and graph provenance.
- Learning view now has a retrieval query control and renders the trace using DOM textContent (no HTML injection); Enter and button submission are supported.
- Added documentation/test-plan criteria. Full project selector, Knowledge Graph visualization and richer observability panels remain open.


## 2027-01-02 — RET-007 — Explainable retrieval score components

- Each sparse result now exposes title/body term-hit counts, lexical score, confidence multiplier and BM25 rank bonus alongside total score.
- Graph-expanded neighbours expose their seed score and graph weight separately, with the source candidate/relation already present.
- Retrieval Debugger renders the score breakdown using textContent; no client-side HTML interpolation.
- Added regression assertion for score-component trace and updated the test plan.


## 2027-01-02 — RET-008 — Dense cognitive recall and vector cache

- Cognitive schema поднята до v6; добавлена cognitive_candidate_vectors с owner_id, candidate_id, embedding model, content fingerprint, JSON vector, dimension и updated_at.
- Candidate deletion trigger удаляет все derived vectors в той же транзакции; candidate fingerprint включает title/content/project, а cache hit требует точного fingerprint/model/owner match.
- semantic.py добавляет background batch indexing (8 candidates), bounded retries и synchronous indexing helper для offline consolidation/tests. Query embedding имеет timeout 15s; invalid/non-finite/dimension-mismatched vectors отклоняются.
- Cognitive retrieval объединяет FTS5/BM25 + title/body lexical score + confidence + optional dense cosine bonus; dense-only candidates могут попасть в top-k даже без lexical overlap.
- Project and owner filters applied before candidate vector retrieval; stale/superseded/expired records excluded. Chat context passes the configured embedding client; Retrieval Debugger can use it where the API handler exposes one.
- Added regression test for semantic-only retrieval and vector-cache deletion on explicit forget. Score weights are provisional and require local retrieval benchmark calibration before claiming quality gains.


## 2027-01-02 — GOV-004 — Forget propagation tombstones

- Cognitive schema поднята до v7; добавлена таблица cognitive_tombstones, хранящая только owner, record type, SHA-256 source fingerprint, reason digest и timestamp.
- Explicit candidate/episode forget создаёт tombstones для stable record ID и source provenance (learning entry, dialogue suggestion, task, task step или tool action). Raw source IDs и forgotten content в tombstone не сохраняются.
- create_candidate() и record_episode() проверяют tombstones до записи и возвращают None для запрещённого повторного импорта; worker учитывает этот результат и не строит links к отсутствующим шагам.
- Episode forget блокируется, если другие owner-scoped candidate/episode provenance records ссылаются на забываемый episode; зависимые записи требуется удалить явно. Episode graph edges удаляются атомарно.
- Candidate forget удаляет candidate, pending legacy learning-entry/dialogue-suggestion source rows, graph links, evaluation artifacts и vector derivatives; episode forget удаляет tool_action source row. FTS triggers очищают sparse index. Tombstones сохраняются, поэтому background worker не восстановит candidate из legacy learning entry или dialogue suggestion.
- Added tests for tombstone persistence, dependency blocking, and worker non-recreation after explicit forget.

## 2027-01-02 — Forget propagation and read-path hardening

- Candidate creation now checks owner-scoped forget tombstones before insertion. Re-import is blocked both when a forgotten candidate ID is reused and when a new candidate ID points to a previously forgotten source identity.
- Candidate forget responses now expose an explicit `deleted: true` result alongside the lifecycle state and cleanup counters.
- Cognitive read APIs construct the store with `initialize=False`; list/retrieval methods return empty results when the cognitive schema has not yet been initialized. A GET request therefore does not create or migrate the cognitive database.
- Added regression tests for source-ID tombstones, candidate-ID tombstones and read-only behavior against a nonexistent cognitive database.
- GitHub Actions was not observed for the latest commits at the time of this update; no current-head CI pass is claimed.

## 2027-01-02 — Strict evaluation evidence

- Independent reviewer callbacks must return a bounded structured decision (`approved`, `rationale`, `risks`). Bare booleans fail closed and cannot create passing review evidence.
- Artifact verification now validates the exact top-level payload schema, replay-case structure and hash shapes, replay outcome consistency, reviewer-decision structure and stored gate values in addition to owner/candidate binding, expiry and digest.
- Updated evaluation fixtures to use structured decisions and added a regression test proving that a boolean reviewer result is rejected.
- This hardens the persisted evidence boundary; it does not create a production evaluator orchestrator or enable HTTP promotion.

## 2027-01-02 — Prompt-boundary hardening

- Chat context now serializes recalled cognitive records as compact JSON inside an explicit untrusted-data boundary.
- JSON string delimiters and control characters prevent recalled text from injecting new prompt lines or closing the data boundary; content remains bounded by the existing context budget.
- Added a regression test with an embedded closing-tag and newline payload.


## 2027-01-02 — Reviewer identity normalization

- Reviewer and primary model identities are normalized for whitespace, case and the `:latest` tag before independence checks. This closes simple alias bypasses in the local reviewer boundary.
- Added regression coverage for mixed-case and whitespace-padded aliases.


## 2027-01-02 — Governed procedural versioning

- Added schema v8 `cognitive_procedure_versions` with owner-scoped monotonic version numbering, immutable identity, candidate snapshot hashes and draft/active/retired lifecycle.
- Added explicit version registration, artifact-gated activation, atomic previous-version retirement, audited retirement and owner-scoped listing.
- Candidate forget now removes linked procedure-version rows together with evaluation artifacts.
- Added migration, activation, rollover, owner-isolation, key-validation and forget-propagation tests.
- No HTTP/UI activation endpoint or automatic procedure extraction was added; activation remains a trusted local API operation guarded by persisted evaluation evidence.

- Added SQLite-level invariants: one active version per owner/key, immutable identity columns and legal draft→active→retired state transitions. Added a direct database regression for an invalid transition.

- Added audited rollback staging from a retained historical version into a new draft version; rollback activation still requires a fresh matching persisted evaluation artifact. Added a full version-1→2→3 rollback regression.
- SQLite also freezes evaluation-artifact/activation fields after activation and retirement timestamps after retirement; a regression rejects direct artifact rewriting.
- Evaluation pipeline also compares reviewer/evaluator identities case-insensitively after trimming whitespace; a regression rejects aliases of the evaluator identity.

- Supersession now retires any active procedure version bound to the superseded candidate atomically. Rollback staging only accepts a retained retired target, and version registration is limited to draft/promoted procedure candidates. Procedure list limits reject booleans/non-integers.

- Hardened rollback: it creates a new draft candidate copied from a retained historical snapshot, preserves lineage in provenance, checks forget tombstones, and requires the new candidate to pass promotion before its new version can activate. This supports rollback even after the original candidate has been superseded without mutating terminal candidate state.


## 2027-01-02 — Trusted candidate promotion service

- Added owner-scoped `CognitiveMemory.get_candidate()` to retrieve one exact candidate without depending on the first page of a bounded list.
- Added `CandidatePromotionService` with mandatory injected replay, regression and structured independent-review adapters. It snapshots the complete candidate, persists immutable evaluation evidence, fails closed on any failed gate and invokes atomic promotion only for the unchanged draft.
- Added `CandidatePromotionRejected` carrying the evaluation result; failed attempts leave candidate state as draft. No HTTP promotion endpoint or permissive default runner was introduced.
- Added unit coverage for successful three-gate promotion, regression failure, and missing/aliased reviewer identity.
- Adapter timeout/resource isolation and production wiring remain explicit follow-up work; this service must only receive trusted bounded infrastructure callbacks.


## 2027-01-02 — Automatic procedural draft extraction

- Completed multi-step tasks (two or more valid completed instructions) now stage an owner-scoped, project-scoped `procedure` draft with ordered steps and bounded content.
- Candidate IDs include a content digest so a changed workflow stages a distinct revision rather than colliding with a prior snapshot. Provenance binds the draft to its task and completion episode.
- No candidate is promoted or activated by background consolidation. Replay, regression and independent-review gates remain unchanged.
- Added regressions for ordered extraction/idempotent consolidation, single-step exclusion and explicit-forget tombstone propagation preventing re-import. 

## 2027-01-02 — Repeated successful strategy discovery

- Added `memory/strategy_consolidation.py`: groups completed task workflows by exact normalized ordered step sequence and project; requires at least three distinct task IDs by default; records task/episode provenance and stages a stable owner-scoped procedure draft.
- Integrated the pass into the background consolidation cycle after ordinary task/learning capture. It never promotes a candidate.
- Added tests for insufficient recurrence, idempotence, preserved step order, project isolation and invalid bounds.
- CI validation is pending for the resulting branch head. No local test run is claimed.
- Follow-up hardening: strategy candidate IDs now bind the supporting task-ID set as well as workflow/project digest. New supporting tasks produce a new immutable evidence snapshot; added regressions for evidence growth and strict argument types. Corrected Ruff TRY004 findings to use `TypeError` for invalid argument types.

## 2027-01-02 — Audit verification hardening

**Finding:** `verify_audit_chain()` correctly detected digest/hash mismatches, but malformed `details_json` raised a JSON decoding exception instead of returning a verification failure. Callers therefore had to distinguish corruption exceptions from a normal failed integrity check.

**Change:** Audit verification now fails closed and returns `False` for malformed/non-decodable audit detail payloads. Added a regression test that corrupts a stored audit payload and asserts verification returns `False`. Database access errors remain visible rather than being silently treated as valid/invalid audit content.

**Validation:** GitHub Actions for head `0f4fd6a02871c84464f24cda4752580924ce95d0` was still running when this entry was drafted. No local Windows test run is claimed.

## 2027-01-02 — CI-discovered procedure serialization defect

**Finding:** Full Windows CI on `89b445573364f46bfb9e2900853d3b36de6b71b4` ran 380 tests and exposed one failure in repeated-strategy consolidation. Procedure content contained literal backslash-`n` sequences rather than newline characters. The strategy/evidence digest separators likewise used literal backslash-`0` text instead of a NUL separator.

**Impact:** This affected the stored SOP representation and canonical digest construction, so it was a product defect rather than an assertion-only issue.

**Change:** Replaced the escaped textual separators with actual Python newline and NUL escape sequences. The existing test asserting the exact multiline procedure content now exercises the corrected behavior.

**Validation:** On the failing head, JavaScript syntax and Ruff passed; Python unit tests failed with 1 failure / 380 tests / 25 skipped, and PowerShell parsing was skipped after the failure. A new full CI run was started for commit `235a2e6af6c289a35ab66d730ed53e1e18591944`; results were pending at the time of this entry. No local test run is claimed.


## 2027-01-02 — Повторный полный CI после исправления сериализации

- На head `77ca92ef4d4e485f36e03966c0a8f8336c5707ba` завершились успешными оба независимых workflow run: push `53298113640` и pull_request `53298117434`.
- В обоих прогонах прошли JavaScript syntax, Ruff, полный Python unit suite и PowerShell parsing. Предыдущая ошибка процедуры с буквальными разделителями устранена; regression test проверяет реальное многострочное содержимое.
- Локальный Windows release gate не запускался; успешный CI не подменяет его. PR #16 остаётся Draft, `main` не затрагивалась.


## 2027-01-02 — Candidate relationship explorer

- Added owner-scoped read-only GET /cognitive-memory/candidate-links?candidate_id=..., backed by CognitiveMemory.list_candidate_links() and the authenticated session owner.
- Candidate cards now expose a relationship inspector that renders relation names and counterpart titles using DOM textContent; it does not interpret candidate content as HTML.
- This is a small Knowledge Graph inspection capability, not a full graph visualization or graph editing interface.
- CI is required on the resulting branch head; no local Windows run is claimed.

- Added `tests/test_cognitive_api.py` HTTP integration coverage for owner isolation and foreign candidate non-disclosure; the schema-absent read-only case is covered at the store unit-test layer.

## 2027-01-02 — Replay bounds and bidirectional legacy-memory forgetting

- Bounded replay evaluation payloads before invoking trusted adapters: candidate snapshot ≤64,000 characters; 1–500 cases; case IDs ≤128 characters; each input/expected output ≤16,000 characters; aggregate input/expected text ≤1 MB. Replay outputs above 16,000 characters are recorded as failed outcomes without hashing the oversized value.
- Hardened the independent Ollama reviewer so unexpected provider/transport exceptions fail closed; added a regression for an unexpected TypeError.
- Closed a legacy-source deletion gap in both directions. Forgetting a cognitive candidate now deletes its owner-matched legacy memory row; deleting a legacy memory through MemoryStore.delete_memory() atomically removes every cognitive candidate derived from that source, its graph links, evaluation artifacts, procedure versions and source tombstones. Dependent cognitive records or malformed provenance block deletion. FTS/vector triggers and foreign-key cascades clean derived indexes.
- Preserved default-profile mapping (owner_id IS NULL ↔ cognitive owner default) and strict owner isolation. The API returns a validation error when dependency checks prevent deletion.
- Added regressions for bounded replay inputs/outputs, legacy-memory source deletion, promoted-candidate cleanup, artifact removal, vector cascade, default profile mapping, owner isolation, malformed source IDs and dependency fail-closed behavior.
- Existing suggestions.review_suggestion() atomicity was re-confirmed: BEGIN IMMEDIATE covers owner/pending claim, memory write and status transition; concurrent double-accept test ensures one write. Architecture documentation was corrected to reflect this implemented behavior.
- CI validation: GitHub Actions run 53308728857 on implementation commit 894b3d77da436bd326e66648b5c8baf582dfd51a completed SUCCESS: JavaScript syntax, Ruff, 395 Python tests, and PowerShell parsing all passed.
- Local BoboAI runtime/database smoke tests have not been run. Production replay/regression adapters and protected regression corpus remain unconnected; no automatic promotion was enabled.

## 2027-01-02 — Atomic invalidation of derived knowledge on source edits/archive

- Added a transaction-aware CognitiveMemory invalidation operation. It validates owner-scoped legacy-memory provenance, supersedes every derived draft/promoted candidate, clears validation metadata and persisted evaluation artifacts, and appends a hash-chained audit event with a reason digest.
- MemoryStore.update_memory now performs source read/validation/update and cognitive invalidation under one BEGIN IMMEDIATE transaction. No-op updates do not invalidate candidates. Timestamp precision is monotonic to microseconds.
- MemoryStore.set_memory_archived applies the same atomic invalidation on archive and restore. Archived source rows remain stored; restore does not reactivate old candidate/evaluation evidence.
- Automatic consolidation now includes the source revision timestamp in the stable candidate ID. After restore or edit, the worker can stage a new draft snapshot without colliding with a superseded prior revision. Tombstones remain source-scoped and continue to block re-import after explicit forget.
- Legacy deletion now detects any existing cognitive schema and upgrades older schemas before applying the full forget contract, rather than relying on latest-column detection.
- Added regressions for edited source restaging, archive/restore lifecycle, promoted candidate retrieval revocation, evaluation artifact deletion, and owner isolation.
- GitHub Actions run 53314386007 on head d2977acc2717af6cf481f579740d917e4506713f completed SUCCESS: Ruff, 399 Python tests, JavaScript syntax, and PowerShell parsing.
- User-provided local regression checks on the previous head passed: Ruff and 95 targeted tests. The current head still requires a local targeted run and a safe runtime/database smoke test; no automatic promotion was enabled.


## 2027-01-02 — Atomic task-source lifecycle invalidation

- Added transaction-aware task invalidation: edits and deletion of an owned task invalidate all linked task episodes and episode links, supersede task-procedure and repeated-strategy candidates, remove persisted evaluation artifacts, retire active procedure versions and remove stale draft procedure versions.
- Task invalidation tombstones only the concrete episode revision IDs. It deliberately does not tombstone the task source ID, allowing a later edited/re-completed task to produce a fresh revision.
- Repeated-strategy identity now incorporates supporting completion-episode IDs as well as task IDs, so changed task revisions cannot collide with superseded strategy snapshots.
- Added regression tests for completed-task edit and deletion. CI and local targeted validation remain required before acceptance.
