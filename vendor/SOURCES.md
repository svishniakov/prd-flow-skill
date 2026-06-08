# Источники vendor-снимков

Дата снимков: 2026-05-25.

Файлы в `vendor/` — локальные снимки инструкций на указанную дату. Они не обновляются автоматически при изменении исходных файлов. Абсолютные пути ниже остаются источниками и fallback, если локальный снимок отсутствует.

| Источник | Локальный снимок |
| --- | --- |
| `/Users/ucnlejumper/.agents/skills/brainstorming/SKILL.md` | `vendor/skills/brainstorming/SKILL.md` |
| `/Users/ucnlejumper/.claude/skills/humanizer-ru/SKILL.md` | `vendor/skills/humanizer-ru/SKILL.md` |
| `/Users/ucnlejumper/.claude/skills/chief-architect/SKILL.md` | `vendor/skills/chief-architect/SKILL.md` |
| `/Users/ucnlejumper/.codex/agents/ai-slops-hunter.md` | `vendor/agents/ai-slops-hunter.md` |

Копирование agent markdown, например `vendor/agents/ai-slops-hunter.md`, не устанавливает subagent registry и не регистрирует агента в Codex. Оно только делает persona и инструкции доступными локально для этого skill.
