# Документация BoboAI

Документы проекта собраны в этой папке. Для актуальности ориентируйтесь на STATUS.md; история — в CHANGELOG.md.

| Документ | Назначение |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | Текущая структура модулей и архитектурные потоки |
| [BOBOAI_AUTONOMOUS_ENGINEERING_BLUEPRINT.md](BOBOAI_AUTONOMOUS_ENGINEERING_BLUEPRINT.md) | Целевая архитектура автономного AI-инженера, контракты, безопасность и этапы реализации |
| [MODULAR_ARCHITECTURE.md](MODULAR_ARCHITECTURE.md) | Целевая архитектура самостоятельного ядра и подключаемых модулей |
| [REQUIREMENTS.md](REQUIREMENTS.md) | Исходное полное техническое задание и целевые требования |
| [STATUS.md](STATUS.md) | Единственный актуальный сводный статус реализации |
| [ROADMAP.md](ROADMAP.md) | Порядок развития проекта |
| [QUALITY.md](QUALITY.md) | Известные пробелы, сверка с ТЗ и исторические результаты проверок |
| [OPERATIONS.md](OPERATIONS.md) | Установка, запуск и эксплуатационные команды |
| [DEVELOPMENT.md](DEVELOPMENT.md) | Правила разработки и рабочие команды |
| [CHANGELOG.md](CHANGELOG.md) | Хронология изменений |
| [cognitive-memory/README.md](cognitive-memory/README.md) | Отдельное ТЗ, архитектура, статусы, журнал действий и тест-план когнитивной памяти |

## Правило ведения документации

- Общий статус проекта ведётся в STATUS.md; статус когнитивной памяти — в cognitive-memory/STATUS.md.
- Новые общепроектные требования добавлять в REQUIREMENTS.md, требования памяти — в cognitive-memory/SPECIFICATION.md.
- Архитектурные изменения отражать в соответствующих архитектурных документах.
- Результаты завершённых изменений добавлять в CHANGELOG.md и cognitive-memory/IMPLEMENTATION_LOG.md по области работ.
- Устаревшие аудиты не считать подтверждением текущего состояния.
