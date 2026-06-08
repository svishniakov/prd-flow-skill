# PRD Flow Skill

[English](#english) | [Русский](#русский)

## English

PRD Flow is a skill for AI agents that turns a rough product idea into a clear, compact PRD.

It does more than write from the user's first message. It asks product questions, can research public sources, checks competitors and recent market signals, pressure-tests the product logic, cleans AI-shaped text, and stops with one final artifact: a PRD ready for engineering review.

Use it when you need to understand whether a product idea is worth building, what the first product slice should be, and how to describe it so a team can start from a shared product brief.

## What PRD Flow Does

- Clarifies the product idea through focused Q/A.
- Infers the likely niche or domain, then asks the user to confirm it.
- Offers a research flow before drafting the PRD.
- Scans public resources through available search/browser tools and companion research skills.
- Compares similar products, alternatives, competitor patterns, recent public discussions, and evidence quality.
- Turns findings into PRD implications, product questions, or explicit assumptions.
- Writes a Russian PRD that explains the problem, audience, solution, scenarios, scope, constraints, and success criteria.
- Runs a bounded Devil's Advocate review gate: at most two review passes before returning to the user with explicit product choices.
- Gives a final readiness decision through the Chief Architect role.

PRD Flow does not create implementation plans, backlog, code, UI designs, deployment steps, or separate research reports. The only user-facing output is the PRD. Internal notes stay inside `.agent-work/`.

## Research Flow

The research flow helps turn an idea into a PRD, not merely polish text.

Before drafting, the agent asks whether research is needed:

- short market scan;
- recent public discussion scan for the last 30 days;
- deeper competitor research;
- skip research.

When research runs, it looks for demand signals, complaints, alternatives, competitor choices, patterns worth copying, practices to avoid, differentiation options, and weak spots in the evidence. The result is a practical product view: whether the idea has a real problem behind it, what should be built first, what risks need user decisions, and which claims are safe enough to put into the PRD.

## Subagents

PRD Flow ships role files in `agents/*.md`. Each role can use its own model, reasoning level, escalation model, escalation reasoning level, and skill list. This lets you control cost: cheap models can handle cleanup, stronger models can handle product forks, research, and final readiness.

- `orchestrator`: owns the route, Q/A, delegation packets, manual gates, and final handoff.
- `product-manager`: turns raw intent into product framing, MVP scope, assumptions, and user questions.
- `market-researcher`: investigates competitors, alternatives, market patterns, recent signals, and source-backed PRD implications.
- `documenter`: writes and edits the PRD in clear Russian from confirmed decisions.
- `ai-slops-hunter`: removes filler, repetition, vague claims, machine-like wording, and unnecessary anglicisms.
- `devils-advocate-pm`: pressure-tests the PRD as a senior product manager, looking for ambiguity, weak logic, duplicates, and product risks.
- `chief-architect`: decides whether the PRD is clear enough to hand to engineering.

Model and reasoning settings live in each role frontmatter:

- `model`;
- `reasoning_effort`;
- `escalation_model`;
- `escalation_reasoning_effort`;
- `escalation_triggers`;
- `skills`.

If your agent runtime uses different field names, map these settings to the closest equivalent.

## Recommended Skill Bundle

Install the whole companion skill set described in `registries/agent-skills.json` whenever possible. PRD Flow can work with fewer skills, but the full set makes research, product framing, editing, and readiness review much stronger.

Minimum core skills:

- `brainstorming`;
- `create-prd`;
- `humanizer-ru`;
- `chief-architect`.

Strongly recommended skills:

- `ajtbd-research`;
- `browser-use`;
- `competitor-analysis`;
- `competitor-alternatives`;
- `competitive-battlecard`;
- `copy-editing`;
- `grammar-check`;
- `job-stories`;
- `last30days`;
- `pre-mortem`;
- `product-strategy`;
- `value-proposition`.

Optional skills in the registry add deeper governance, market sizing, SEO, browser debugging, technical writing, architecture, and review support.

## Installation Prompt

Give this prompt to your AI agent.

```text
Install PRD Flow Skill from https://github.com/svishniakov/prd-flow-skill.

Adapt it to my agent environment. If my agent supports skills or reusable instructions, install PRD Flow as a global skill by default. If this should be limited to one project, install it locally in that project.

Read `SKILL.md` first. Preserve the trigger rule: PRD Flow starts only when my request begins with `prd-flow`, `$prd-flow`, `PRD Flow`, or `прд-флоу`.

Register or adapt the subagents from `agents/*.md`. Preserve each role's model, reasoning effort, escalation settings, tools, and skills where my agent runtime supports them. If field names differ, map them to the closest available settings.

Install the full companion skill bundle from `registries/agent-skills.json` when possible. At minimum, enable the core skills: `brainstorming`, `create-prd`, `humanizer-ru`, and `chief-architect`. Use bundled snapshots from `vendor/` where available.

Keep `references/`, `templates/`, `registries/`, `agents/`, and `vendor/` available to the skill. Do not replace the PRD-only boundary with implementation planning, backlog creation, code generation, UI design, or deployment instructions.

After installation, tell me where PRD Flow was installed, which subagents were enabled, which companion skills are missing, and how I should invoke it.
```

## Usage

Start the user request with one of the trigger forms:

```text
prd-flow help me create a PRD for <product idea>
```

Other valid triggers:

```text
$prd-flow <product idea>
PRD Flow <product idea>
прд-флоу <идея продукта>
```

Mentioning `prd-flow` later in the message does not start the workflow.

## Repository Map

- `SKILL.md`: main workflow rules and boundaries.
- `agents/*.md`: subagent role definitions and runtime preferences.
- `references/prd-workflow.md`: full route and gates.
- `references/roles.md`: role responsibilities.
- `references/quality-gates.md`: PRD quality rules.
- `templates/prd.md`: PRD template.
- `templates/review-report.md`: internal review format.
- `registries/agent-skills.json`: companion skill bundle.
- `vendor/`: bundled snapshots and role/persona references.

## Русский

PRD Flow - skill для AI-агентов, который превращает сырую продуктовую идею в понятный и компактный PRD.

Он не пишет документ по первому сообщению пользователя. Сначала skill задаёт продуктовые вопросы, при необходимости исследует публичные источники, смотрит конкурентов и свежие рыночные сигналы, проверяет продуктовую логику, чистит текст от машинных формулировок и останавливается на одном итоговом артефакте: PRD, готовом к инженерной оценке.

Используйте его, когда нужно понять, стоит ли делать продукт, с какого первого среза начать и как описать идею так, чтобы команда работала от общей продуктовой постановки.

## Что делает PRD Flow

- Уточняет продуктовую идею через короткие Q/A-вопросы.
- Определяет вероятную нишу или домен и просит пользователя подтвердить выбор.
- Предлагает research flow до написания PRD.
- Разбирает публичные ресурсы через доступные поисковые, браузерные и research-инструменты.
- Сравнивает похожие продукты, альтернативы, конкурентные паттерны, свежие обсуждения и качество доказательств.
- Превращает выводы в PRD-следствия, продуктовые вопросы или явные допущения.
- Пишет PRD на русском языке: проблема, аудитория, решение, сценарии, границы, ограничения и критерии успеха.
- Проводит ограниченный Devil's Advocate gate: максимум два review-прохода, затем возвращается к пользователю с явными продуктовыми вариантами.
- Даёт финальное решение Chief Architect: готова ли постановка к передаче в разработку.

PRD Flow не создаёт план реализации, backlog, код, UI-дизайн, deploy-инструкции или отдельные research-отчёты. Единственный документ для пользователя - PRD. Внутренние заметки остаются в `.agent-work/`.

## Research Flow

Research flow помогает превратить идею в PRD, а не просто отредактировать текст.

Перед драфтом агент спрашивает, нужно ли исследование:

- короткий market scan;
- срез публичных обсуждений за последние 30 дней;
- глубокий competitor research;
- пропустить исследование.

Если research запускается, он ищет сигналы спроса, жалобы, альтернативы, решения конкурентов, паттерны, которые стоит учесть, практики, которых лучше избегать, варианты дифференциации и слабые места доказательств. На выходе получается практичная продуктовая картина: есть ли за идеей реальная проблема, что стоит делать первым, какие риски требуют решения пользователя и какие утверждения достаточно надёжны для PRD.

## Subagents

PRD Flow включает роли в `agents/*.md`. Для каждой роли можно задать свою модель, уровень reasoning, escalation-модель, escalation-reasoning и список skills. Так можно контролировать стоимость: дешёвые модели отдать на чистку текста, сильные модели - на продуктовые развилки, research и финальную проверку готовности.

- `orchestrator`: ведёт маршрут, Q/A, пакеты делегирования, ручные gates и финальную передачу результата.
- `product-manager`: превращает сырую идею в продуктовую постановку, границы MVP, допущения и вопросы пользователю.
- `market-researcher`: изучает конкурентов, альтернативы, рыночные паттерны, свежие сигналы и выводы с источниками для PRD.
- `documenter`: пишет и правит PRD на понятном русском языке по подтверждённым решениям.
- `ai-slops-hunter`: убирает воду, повторы, размытые заявления, машинный стиль и лишние англицизмы.
- `devils-advocate-pm`: проверяет PRD как senior product manager, ищет двусмысленность, слабую логику, повторы и продуктовые риски.
- `chief-architect`: решает, достаточно ли PRD понятен, чтобы передать его инженерной команде.

Настройки модели и reasoning лежат во frontmatter каждой роли:

- `model`;
- `reasoning_effort`;
- `escalation_model`;
- `escalation_reasoning_effort`;
- `escalation_triggers`;
- `skills`.

Если ваш агент использует другие названия полей, сопоставьте их с ближайшими аналогами.

## Рекомендуемый набор skills

По возможности установите весь набор companion skills из `registries/agent-skills.json`. PRD Flow может работать и с меньшим набором, но полный комплект заметно усиливает research, продуктовую постановку, редактуру и проверку готовности.

Минимальное ядро:

- `brainstorming`;
- `create-prd`;
- `humanizer-ru`;
- `chief-architect`.

Очень рекомендуемые skills:

- `ajtbd-research`;
- `browser-use`;
- `competitor-analysis`;
- `competitor-alternatives`;
- `competitive-battlecard`;
- `copy-editing`;
- `grammar-check`;
- `job-stories`;
- `last30days`;
- `pre-mortem`;
- `product-strategy`;
- `value-proposition`.

Optional skills из registry добавляют governance, оценку рынка, SEO, browser debugging, technical writing, architecture и review-поддержку.

## Промпт для установки

Дайте этот промпт своему AI-агенту.

```text
Установи PRD Flow Skill из https://github.com/svishniakov/prd-flow-skill.

Адаптируй его под мою agent-среду. Если мой агент поддерживает skills или переиспользуемые инструкции, по умолчанию установи PRD Flow как глобальный skill. Если skill нужен только одному проекту, установи его локально в этот проект.

Сначала прочитай `SKILL.md`. Сохрани правило запуска: PRD Flow начинается только когда мой запрос начинается с `prd-flow`, `$prd-flow`, `PRD Flow` или `прд-флоу`.

Зарегистрируй или адаптируй subagents из `agents/*.md`. Сохрани model, reasoning effort, escalation-настройки, tools и skills каждой роли там, где моя agent-среда это поддерживает. Если поля называются иначе, сопоставь их с ближайшими доступными настройками.

По возможности установи полный набор companion skills из `registries/agent-skills.json`. Минимум включи core skills: `brainstorming`, `create-prd`, `humanizer-ru` и `chief-architect`. Используй bundled snapshots из `vendor/`, где они есть.

Сохрани для skill доступ к `references/`, `templates/`, `registries/`, `agents/` и `vendor/`. Не превращай PRD-only маршрут в implementation planning, backlog, code generation, UI design или deploy-инструкции.

После установки скажи, куда установлен PRD Flow, какие subagents включены, каких companion skills не хватает и как мне запускать skill.
```

## Использование

Начните запрос с одной из форм запуска:

```text
prd-flow помоги создать PRD для <идеи продукта>
```

Другие допустимые варианты:

```text
$prd-flow <идея продукта>
PRD Flow <идея продукта>
прд-флоу <идея продукта>
```

Упоминание `prd-flow` в середине сообщения не запускает workflow.

## Структура репозитория

- `SKILL.md`: главные правила маршрута и границы работы.
- `agents/*.md`: роли subagents и runtime-предпочтения.
- `references/prd-workflow.md`: полный маршрут и gates.
- `references/roles.md`: обязанности ролей.
- `references/quality-gates.md`: правила качества PRD.
- `templates/prd.md`: шаблон PRD.
- `templates/review-report.md`: формат внутреннего review.
- `registries/agent-skills.json`: набор companion skills.
- `vendor/`: bundled snapshots и role/persona references.
