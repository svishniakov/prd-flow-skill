# PRD Flow Skill

Самостоятельный skill-пакет для Codex, который создаёт PRD на русском языке. PRD здесь означает продуктовый документ с постановкой задачи. Границы работы (`scope`) строго ограничены PRD: skill помогает задать продуктовые вопросы, написать документ, пройти проверки и остановиться на утверждённой продуктовой постановке.

Skill запускается только явным префиксом в начале промта: `prd-flow`, `$prd-flow`, `PRD Flow` или `прд-флоу`. Такой префикс считается разрешением использовать subagents для ролей маршрута.

У PRD Flow нет preflight-режима. Запросы без ведущего префикса нельзя загружать, проверять, упоминать или маршрутизировать через PRD Flow.

## Что входит

- `SKILL.md` — назначение, границы и обязательный PRD-only маршрут.
- `agents/*.md` — роли PRD Flow с собственными `model`, `reasoning_effort`, escalation-настройками и списками skills.
- `scripts/resolve-agent-config.py` — JSON-конфиг роли перед `spawn_agent`.
- `scripts/check-agent-deps.py` — post-install wizard для skills, нужных ролям.
- `registries/agent-skills.json` — registry skills: tier, роли, target paths и install notes.
- `references/prd-workflow.md` — этапы маршрута, ручные контрольные этапы и DoD, то есть критерии готовности.
- `references/roles.md` — роли brainstorming, market researcher, documenter, ai-slops-hunter, Devil's Advocate PM и chief-architect.
- `references/quality-gates.md` — правила русского языка, терминов, ELI18, проверки фактов, повторов и избыточности.
- `templates/prd.md` — шаблон PRD без словаря терминов, без разделов `Открытые вопросы`, `Критерии готовности PRD` и `История проверок`.
- `templates/review-report.md` — формат внутреннего рабочего вывода проверяющего и решения архитектора.
- `vendor/` — локальные снимки инструкций зависимостей.

## Зависимости

Зависимости поставляются внутри skill как локальные снимки в `vendor/`. Используйте их первыми; оригинальные абсолютные пути ниже остаются источниками снимков и fallback, если локального файла нет.

- Brainstorming: `vendor/skills/brainstorming/SKILL.md`; источник/fallback: `/Users/ucnlejumper/.agents/skills/brainstorming/SKILL.md`
- Humanizer RU: `vendor/skills/humanizer-ru/SKILL.md`; источник/fallback: `/Users/ucnlejumper/.claude/skills/humanizer-ru/SKILL.md`
- AI Slops Hunter: `vendor/agents/ai-slops-hunter.md`; источник/fallback: `/Users/ucnlejumper/.codex/agents/ai-slops-hunter.md`
- Chief Architect: `vendor/skills/chief-architect/SKILL.md`; источник/fallback: `/Users/ucnlejumper/.claude/skills/chief-architect/SKILL.md`

Отдельный `/Users/ucnlejumper/.codex/agents/devils-advocate.md` не требуется: Devil's Advocate описан как persona внутри этого skill и может быть делегирован через доступного product/reviewer subagent.

Копирование `vendor/agents/ai-slops-hunter.md` не устанавливает subagent registry. Оно только сохраняет локальную persona и инструкции для использования внутри маршрута.

## Установка

Разместите папку skill в каталоге skills, который читает Codex. Для разработки удобнее symlink:

```bash
ln -sfn /Users/ucnlejumper/Documents/prd-flow-skill /Users/ucnlejumper/.codex/skills/prd-flow
python3 /Users/ucnlejumper/.codex/skills/prd-flow/scripts/check-agent-deps.py --post-install
```

Если нужен неизменяемый снимок, скопируйте папку вместо symlink.

Wizard спрашивает, устанавливать ли skills, нужные ролям. Тихой установки нет: bundled snapshots копируются только после ответа `yes`, остальные entries выводятся как инструкции.

## Настройка ролей

Роли лежат в `agents/*.md`. Для каждой роли можно менять:

- `model`;
- `reasoning_effort`;
- `escalation_model`;
- `escalation_reasoning_effort`;
- `escalation_triggers`;
- `skills`.

Проверка конфигов:

```bash
python3 scripts/validate-agent-config.py
python3 scripts/validate-agent-skill-registry.py
```

Получить runtime-конфиг роли:

```bash
python3 scripts/resolve-agent-config.py --role ai-slops-hunter
python3 scripts/resolve-agent-config.py --role product-manager --trigger ambiguous-product
```

## Использование

Запросите создание PRD с префиксом в начале сообщения:

```text
prd-flow помоги создать PRD для <идеи>. Границы только PRD, без плана разработки.
```

Также допустимо:

```text
$prd-flow <идея>
PRD Flow <идея>
прд-флоу <идея>
```

Упоминание `prd-flow` не в начале сообщения не запускает этот маршрут.

Если PRD Flow skill-файлы открыты во время запроса без ведущего префикса, нужно сразу прекратить использовать PRD Flow и продолжить вне этого skill без отдельного статуса о пропуске.

Skill сначала собирает продуктовый контекст через brainstorming и Q/A mode. Если остаются открытые продуктовые вопросы, которые могут изменить конечный документ, PRD не создаётся и не отдаётся как готовый к ревью: агент задаёт вопросы пользователю по одному и закрывает развилки. После первичной постановки skill спрашивает, нужен ли market research похожих решений, конкурентов, рыночных практик или свежих обсуждений за последние 30 дней через `last30days`. Для `last30days` PRD Flow использует проектную память по умолчанию: `${PROJECT_ROOT}/.agent-work/last30days` или `${PROJECT_ROOT}/.agent-work/runs/<run-id>/last30days` для отдельного run. Это не вопрос пользователю. После этого создаётся PRD на современном русском языке: Documenter убирает лишние англицизмы, использует русские термины, а нужные английские термины объясняет при первом употреблении. Затем проходят контрольные этапы humanizer/AI-slop и итеративная проверка Devil's Advocate: reviewer ищет дубликаты, слабые и размытые формулировки, тавтологию, перефразированные повторы, непонятные места, продуктовые развилки и предложения по улучшению. Product Manager превращает это в вопросы или change set; Documenter правит PRD. Цикл повторяется, пока не останется actionable objections. Затем идут ручные подтверждения пользователя и финальное решение chief-architect. Когда `spawn_agent` доступен, role-owned этапы выполняют subagents внутри PRD Flow Skill; оркестратор обсуждает с пользователем только те выводы, где нужен продуктовый выбор.

Ниша или домен продукта подтверждаются через Q/A. PRD Flow сначала собирает несколько ответов о продукте, затем сам предлагает вероятные варианты ниши с короткими пояснениями и вариантом «нет, другая ниша». Без подтверждённой ниши PRD draft не создаётся.

## Важные ограничения

Skill не создаёт:

- план реализации (`implementation plan`);
- список задач разработки (`backlog`);
- архитектурный дизайн;
- UI, Figma, Pencil и дизайн-маршрут;
- код, runtime scripts, тесты, CI/CD или deploy-инструкции;
- отдельные research/review/AI-slop/chief-architect документы в корне проекта или `docs/`.

Единственный итоговый документ — PRD. Рабочие заметки subagents можно хранить только внутри `.agent-work/`; финальный ответ не даёт ссылки на эти внутренние записи.

После утверждения PRD skill останавливается. Переход к разработке возможен только как отдельная новая задача пользователя.
