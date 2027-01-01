# Статус проекта: когнитивная память BoboAI

Обновлено: 2 января 2027 г.
Базовый репозиторий: `amerika2004/BOBO-AI`, ветка `main`.

## Сводка

| Этап | Статус | Комментарий |
|---|---|---|
| Документационная структура и ТЗ | **ГОТОВО** | Пакет документации создан и связан из `docs/README.md` |
| Этап 0: baseline-аудит памяти | **В ПРОЦЕССЕ** | Прочитаны ключевые store/context/retrieval/semantic/suggestions/learning и первые API/test call sites; аудит UI, project index и полного набора тестов ещё не завершён |
| Этап 1: Memory Foundation | **НЕ ГОТОВО** | Нужны формализованные schema contracts, migrations и episodic event model |
| Этап 2: Retrieval & Governance | **НЕ ГОТОВО** | Есть lexical + optional cosine retrieval, но нет доказанного graph retrieval, retrieval trace и полного governance |
| Этап 3: Consolidation & Scaffold Learning | **НЕ ГОТОВО** | Есть автоматический promotion некоторых кандидатов без отдельного replay/regression gate — это важный baseline risk |
| Этап 4: Operations UI | **НЕ ГОТОВО** | API routes найдены; UI и полнота operational panels не проверены |
| Этап 5: Sleep / Parameter Learning | **НЕ ГОТОВО** | Периодический consolidation worker есть; parameter-level learning не обнаружен в проверенных модулях |
| Этап 6: Recursive Harness Improvement | **НЕ ГОТОВО** | Поздний этап после устойчивых regression/security gates |

## Подтверждённые факты исходного кода

- `MemoryStore` использует SQLite. Основные таблицы: `conversations`, `messages`, `conversation_records`, `memories`, `tasks`, `tool_actions`. Для `memories` есть owner, kind, title/content, project, source, confidence, tags, created/updated timestamps и archived_at.
- Типы memory ограничены `long_term`, `project`, `knowledge`, `experience`. Отдельных first-class episodic/procedural/entity/relationship records в изученной схеме не обнаружено.
- Owner/profile scoping применяется в основных store queries. При этом часть вспомогательных таблиц learning/suggestions использует строковый owner (пустая строка для None), что требует отдельного security review.
- Archive исключает запись из обычного iter/search/page; hard delete удаляет строку из memories. Векторный cache имеет FK `ON DELETE CASCADE`; update приводит к fingerprint mismatch и последующей переиндексации, но не мгновенно удаляет старую vector row.
- Retrieval: лексические токены + title/metadata/body overlap; optional Ollama embeddings дают cosine scores. Semantic vectors кэшируются в SQLite и индексируются фоновым daemon thread. Graph expansion, sparse BM25/FTS pipeline и per-result explanation trace в проверенных модулях не обнаружены.
- Chat context ограничен бюджетом по символам (default 2400) и включает durable memories, community/style context и при наличии — project source context. История диалога отдельно передаётся API.
- `learning.py` создаёт reviewable candidates из web excerpts и completed tasks. Ручной accept требует confirmed=True; записи сохраняют source/evidence/observed_at.
- Но `automatic_learning.py` запускает цикл каждые 60 секунд при старте API. Он автоматически принимает web entries, если content==evidence, task entries, а также некоторые dialogue suggestions, без независимого replay/benchmark gate. Это не соответствует целевому безопасному promotion gate и должно быть первым предметом исправления после завершения аудита.
- `automatic_learning.py` — периодический background consolidation, а не sleep-based cognitive consolidation и не обучение параметров модели.
- `api.py` содержит routes `/learning`, `/learning/collect`, `/learning/review`, `/memory`, `/memory/page`, `/memory/suggestions`, `/memory/archive`; startup запускает automatic-learning worker.

## Проверенные исходники и тесты

- `src/jarvis/memory/store.py`
- `src/jarvis/memory/context.py`
- `src/jarvis/memory/retrieval.py`
- `src/jarvis/memory/semantic.py`
- `src/jarvis/memory/commands.py`
- `src/jarvis/memory/suggestions.py`
- `src/jarvis/learning.py`
- `src/jarvis/automatic_learning.py`
- `src/jarvis/api.py` — route inventory и learning/startup snippets
- `tests/test_memory_retrieval.py`
- `tests/test_memory_page.py`
- `tests/test_learning.py`

## Следующий этап

Продолжить stage 0: изучить весь memory UI, project_index/project_semantic, community/style context, оставшиеся API call paths, все memory/learning tests и schema migration tests. Проверить concurrency/atomicity в `learning.review` и suggestions review; проверить owner isolation в background worker; определить все deletion/cache invalidation paths. Затем зафиксировать полный gap matrix и baseline test run из целевого локального checkout.

До этого не менять production memory behavior и не запускать массовые migrations.
