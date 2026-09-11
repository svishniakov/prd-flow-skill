# PRD Flow Skill

PRD Flow v2 - skill для одного PRD, одного пользователя и одного активного чата. Главный чат работает как Senior iGaming Product Manager: собирает недостающие вводные, пишет PRD, проводит проверки и доводит документ до решения Chief Architect. Первая пара «вопрос - ответ» сохраняется как `initial_turn`.

Публичная точка входа всегда явная:

```text
$prd-flow <idea, document, or action>
```

При выборе PRD Flow через список скиллов Codex передаёт этот же явный запуск как `[$prd-flow](.../SKILL.md)`.

## Что делает

- Создаёт PRD из идеи или Jira-задачи.
- Проверяет существующий PRD.
- Продолжает незавершённую работу.
- Обновляет канонические PRD Template, Product Areas и Metric Tree.
- Прогоняет обязательные проверки: `check-template`, Devil's Advocate PM, AI Slops Hunter и Chief Architect.
- Публикует PRD в Confluence только после `approved` и отдельного подтверждения пользователя.

Не входит: проектирование реализации, backlog, Jira-записи, UI/UX, код, параллельные чаты, двусторонняя синхронизация и скрытые внешние записи.

## Публичные сценарии

- `CREATE` - `$prd-flow <идея>` или `$prd-flow https://<site>.atlassian.net/browse/<KEY>`.
- `$prd-flow <ссылка или путь>` - проверить существующий PRD.
- `$prd-flow Продолжи работу над <prd-id>` - продолжить работу.
- `$prd-flow sync canonical sources` - принудительно обновить канонические источники.

Для CREATE первое видимое сообщение - один релевантный продуктовый вопрос. До этого PRD Flow не запускает продуктовые проверки и не синхронизирует канонические источники. При пустом CREATE ответ на открыватель сохраняется как `initial_request`; при готовой постановке `session-create` также сохраняет первую пару «вопрос - ответ» в `initial_turn`.

До следующего вопроса агент получает адреса PRD Template, Product Areas и Metric Tree через `intake-status`, обрабатывает их через `sync-canonical-sources --prd-id` и повторно читает содержание через `intake-status`. Источники связываются с выбранной сессией; сохранённые ответы сверяются с ними и остаются на месте. Если источник недоступен, агент использует предусмотренный кэш или встроенный шаблон и сохраняет неопределённость. Справочник не подтверждает выбор пользователя.

Пользовательский документ - `prd.md`. Полный текст PRD в чате не дублируется, вместо этого показывается ссылка на файл.

## Устройство

Публичный entrypoint держится коротким. Детали вынесены в `references/**`:

- [references/workflow.md](/Users/ucnlejumper/Sites/prd-flow-skill/references/workflow.md)
- [references/quality-gates.md](/Users/ucnlejumper/Sites/prd-flow-skill/references/quality-gates.md)
- [references/role-packets.md](/Users/ucnlejumper/Sites/prd-flow-skill/references/role-packets.md)
- [references/igaming-review.md](/Users/ucnlejumper/Sites/prd-flow-skill/references/igaming-review.md)

Главная роль описана в [agents/orchestrator.md](/Users/ucnlejumper/Sites/prd-flow-skill/agents/orchestrator.md). Три проверяющие роли - в отдельных файлах рядом. Они не пишут PRD, не меняют состояние и не делают внешние записи.

## Локальная проверка

Установленный скилл запускается напрямую; настройка окружения не входит в PRD-сеанс. Полный контракт всех команд и JSON находится в [references/runtime-contract.md](references/runtime-contract.md).

Проверка установленного скилла:

```bash
"<skill-root>/.venv/bin/python" -I -B -m prd_flow pre-check
```

Быстрая валидация skill:

```bash
python /Users/ucnlejumper/.codex/skills/.system/skill-creator/scripts/quick_validate.py <skill-root>
```

Конфигурация, снимки канонических источников, состояние сессий и цели публикации живут вне Git-репозитория.
