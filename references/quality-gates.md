# Quality gates

## Canonical Sources

Для `approved` нужны действующие источники: PRD Template, Product Areas и Metric Tree. Встроенный PRD Template допустим, если внешний шаблон не настроен. Product Areas и Metric Tree должны иметь подтверждённый снимок.

## Template Checker

Детерминированно проверяет текущий `prd.md` по активному снимку PRD Template. Контракт строится из текущего шаблона, а не из жёстко заданного списка заголовков. Результат связывается с `prd_revision`, `prd_hash`, `template_snapshot_id`, `template_hash` и `contract_hash`.

`record-check` не принимает вердикт Template Checker. Для него есть отдельная команда `check-template`.

## Active PRD gate

Все downstream-проверки используют один gate. Он пропускает только schema v4 state с завершённым intake, актуальным passed `prd-dry-run`, active-only projection, совпадающим PRD hash и действующим active basis. Если state отсутствует, повреждён, имеет schema v3 или dry-run basis устарел после продуктовой правки, проверка останавливается безопасной ошибкой.

Первая редакция `prd.md` не пишется напрямую. Runtime продвигает private candidate только после passed `prd-dry-run`; роли, Template Checker, review, approval и publication не получают basis раньше этого момента.

Для correction/backtrack safe error тоже обязателен. Если `intake-answer` не может корректно supersede active answer, CLI отдаёт structured JSON без traceback и private paths и не подменяет это свободным текстом.

## AI Slops Hunter

Проверяет язык, повторы, канцелярит, кальки и машинно звучащие формулировки. Он не меняет PRD напрямую и не предлагает менять продуктовый смысл, границы, метрики или критерии приёмки.

## Devil's Advocate PM

Проверяет продуктовую логику, полноту, скрытые предположения и раздувание границ. Он смотрит только на PRD и не превращается в отдельный обзор входных ответов, потому что пользователь не видит служебные журналы, скрытые списки scope или внутренний опросник.

## Sequential Thinking

Рекомендуемая проверка. Результат сохраняется, а недоступность, тайм-аут, ошибка транспорта или некорректный ответ фиксируются как допустимый пропуск. Chief Architect после этого не блокируется.

## User Full Read

Пользователь явно подтверждает полное чтение текущего PRD перед approval. Это подтверждение не заменяет разрешение публикации и относится только к той редакции, которая идёт на approve.

## Chief Architect

Финальная проверка понятности PRD для разработки. `approve` даёт `approved` только при действующих предварительных проверках, отсутствии открытых вопросов и подтверждённом чтении. `approve-with-risks` оставляет PRD в `review`.
