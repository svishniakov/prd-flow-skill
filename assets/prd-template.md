<!-- prd-flow-template-version: builtin-prd-template-v2 -->

# PRD: <название>

## Контекст

<кратко опишите проблему, аудиторию и текущий способ решения>

## Цель

<какое изменение для пользователя или бизнеса должен дать PRD>

## Границы

### Входит

- <обязательное поведение>

### Не входит

- <исключённое поведение>

## Сценарии

<основной пользовательский сценарий>

<важные исключения и пограничные случаи>

## Канонические поля

- `product_area`: <подтверждённое значение>
- `primary_metric`: <подтверждённая метрика>
- `guardrail_metrics`: <метрики, которые нельзя ухудшить>
- `metric_source`: <canonical | custom | unknown>
- `metric_target_kind`: <numeric | directional | not-applicable | unknown>
- `revision_context`: <initial | user | ai-slops | devils-advocate | chief-architect> / <editorial | product>

## Критерии приёмки

- <проверяемый критерий>

## Риски и решения

<только подтверждённые риски, ограничения и решения пользователя>
