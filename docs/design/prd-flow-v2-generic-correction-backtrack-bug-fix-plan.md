# PRD Flow v2: план исправления generic correction и backtrack

Статус: готов к реализации

Версия: 0.1

Дата: 2026-09-04

## 1. Источники и назначение

План закрывает дефект, найденный в ручном тесте PRD Flow после исправления bootstrap. Сессия успешно сохранилась, но продуктовая корректировка более раннего решения не записалась в state.

Этот документ не меняет утверждённые источники:

- `docs/design/prd-flow-v2-dynamic-intake.md`, SHA-256 `e6005cbd008c910ddf9259863fdd399a2e6199e1c137104ecfcbe43513a8400c`;
- `docs/design/prd-flow-v2-dynamic-intake-implementation-plan.md`, SHA-256 `302f588dc77a904ea306affe60c3cc9e0a72c36d3c1216274dec6a637c3a29cb`;
- `docs/design/prd-flow-v2-dynamic-intake-bug-fix-plan.md`, SHA-256 `0925def6e895c8cd5c20eb2d4301c970210755109f6463b31d0d876aaeaa74b9`.

Хеши проверены перед созданием плана. При конфликте действует продуктовая спецификация.

Цель исправления - сделать backtrack и correction универсальной частью dynamic intake. Пользователь может увидеть, что вопросы ведут не туда, и вернуться к любому уже сохранённому решению в активном scope. Исправление не должно зависеть от продукта, канала, сервиса, Jira-задачи или конкретного `decision_key`.

## 2. Что обнаружил ручной тест

После нескольких успешно сохранённых ответов пользователь изменил ранее принятое решение. Orchestrator попытался сохранить новый ответ через `intake-answer`, но не указал `supersedes_answer_id` старого active-ответа.

Runtime отклонил состояние, потому что по одному `decision_key` нельзя иметь два active-ответа. CLI скрыл причину и вернул только `intake-answer failed`. После этого orchestrator создал новый pending-вопрос для того же решения, но повторил ту же ошибку: новый ответ снова пришёл без `supersedes_answer_id`.

Текущее живое состояние recoverable:

- session сохранена как schema v4;
- старый ответ остаётся `active`;
- pending-вопрос открыт для того же `decision_key`;
- ответ с правильным `supersedes_answer_id` может закрыть correction и продолжить intake.

## 3. Продуктовое правило

Если пользователь исправляет существующее решение, Product Manager определяет старый active-ответ и заменяет его новым. Старый ответ становится `superseded`, новый становится единственным `active`.

Если пользователь добавляет новое решение, runtime создаёт новый пункт опросника или закрывает его сразу, когда данных достаточно.

Если пользователь говорит, что агент ведёт не туда, Product Manager не продолжает текущую ветку по инерции. Он сначала классифицирует сообщение:

- исправление уже сохранённого решения;
- новое решение внутри текущего scope;
- отдельный scope, который требует `scope-select`;
- недостаток данных, который требует одного нового вопроса.

Пользователь видит один вопрос за ход. Служебный опросник, история ответов, superseded-ответы и deferred scopes не показываются.

## 4. Root cause

### 4.1. Runtime contract gap

`intake-answer` принимает сырой JSON и валидирует `IntakeAnswerRecord`, но не имеет отдельного typed payload-контракта для product correction. При изменении уже активного `decision_key` runtime не выдаёт раннюю понятную ошибку вроде `INTAKE_ANSWER_SUPERSEDES_REQUIRED`.

Фактическая причина проявляется поздно, при валидации `SessionState`: `only one active answer is allowed per decision key`.

### 4.2. CLI diagnostics gap

`_handle_intake_answer` сворачивает `StateTransitionError`, `ValidationError`, `ValueError` и `OSError` в одну строку `intake-answer failed`. Orchestrator не получает доказанную причину и начинает угадывать следующий шаг.

### 4.3. Public orchestrator gap

Публичный контракт говорит, что продуктовая правка идёт обратно через intake, но не описывает точную механику correction:

- как найти старый active `answer_id`;
- когда обязательно передавать `supersedes_answer_id`;
- что делать с pending correction question;
- как не создавать второй active-ответ;
- как продолжить после recoverable ошибки без повторного вопроса пользователю.

### 4.4. Test gap

Есть тесты на успешный supersede, но нет generic regression-сценария, где пользователь возвращается к ранее закрытому решению после нескольких следующих ответов. Нет negative test, который доказывает полезную диагностику при пропущенном `supersedes_answer_id`.

## 5. Границы исправления

### Входит

- typed payload для `intake-answer`;
- структурированные safe errors для correction path;
- обязательный `supersedes_answer_id`, когда новый ответ заменяет существующий active-ответ того же `decision_key`;
- поддержка correction любого прежнего active-ответа в активном scope, включая не последний вопрос;
- recovery для состояния, где pending correction question уже открыт, а старый answer ещё active;
- сохранение не затронутых ответов и решений;
- invalidation текущего dry run, PRD basis и downstream gates после product correction;
- обновление только нужных публичных инструкций;
- generic unit, CLI и scenario tests без привязки к продуктовой области.

### Не входит

- schema v5;
- миграция schema v3;
- fixed questionnaire;
- service profile;
- `parent_decision_key`;
- `lineage_id`;
- граф решений;
- отдельное intake review;
- показ истории ответов или deferred scopes пользователю;
- `unknown` как итог intake;
- автоматический второй PRD;
- автоматический перенос всех ответов между scopes;
- автоматическая семантическая дедупликация;
- новый публичный CLI command;
- новый сервис, база данных, очередь, scheduler или внешнее хранилище;
- новые зависимости;
- автоматическая установка или обновление Python, skill либо окружения;
- Jira, Confluence и любые внешние записи;
- продуктовые regression fixtures, привязанные к конкретному каналу или сервису.

## 6. Архитектурный контракт для реализации

Локальная архитектура сохраняется: Python, Pydantic, JSON, JSONL и существующий CLI `python -m prd_flow`.

### Ownership

Python Worker:

- `src/prd_flow/contracts.py`;
- `src/prd_flow/state_machine.py`;
- `src/prd_flow/cli.py`;
- `tests/unit/**`;
- `tests/scenarios/**`, только для runtime-backed scenarios.

Documenter:

- `SKILL.md`;
- `agents/orchestrator.md`;
- `references/workflow.md`;
- `references/quality-gates.md`, только если там есть correction gates.

Все изменения тестов остаются у Python Worker. Documenter не меняет runtime и тестовый код.

QA Verifier:

- запускает проверки и generic scenarios;
- не меняет runtime, продуктовую модель или публичные инструкции.

Reviewer:

- проверяет scope, stage boundaries, forbidden changes и соответствие утверждённой спецификации;
- не принимает product-specific сценарии как обязательную регрессию.

### Forbidden changes

Реализация не должна менять три источника истины из раздела 1. Если требуется изменить продуктовую спецификацию, run останавливается как blocked и запрашивает уточнение.

Нельзя ослаблять инвариант «один active-ответ на `decision_key`». Исправление должно сделать нарушение невозможным раньше и понятнее, а не скрыть его.

## 7. Этапы реализации

### Этап 1. P0 - runtime correction contract

Цель - `intake-answer` принимает backtrack любого прежнего решения в активном scope и либо атомарно сохраняет correction, либо возвращает точную safe error без изменения state.

Работы:

1. Добавить неперсистентную Pydantic-модель `IntakeAnswerPayload` для текущего CLI payload:
   - `answer`;
   - optional `question`;
   - optional `boundary_updates`;
   - optional `questionnaire_items`.
2. До применения ответа определить активный `AnswerRecord` с тем же `decision_key` в активном scope.
3. Если такой active-ответ есть и incoming answer не указывает `supersedes_answer_id`, вернуть `INTAKE_ANSWER_SUPERSEDES_REQUIRED`.
4. Если `supersedes_answer_id` указан, проверить:
   - answer существует;
   - answer active;
   - answer принадлежит тому же active scope;
   - answer имеет тот же `decision_key`;
   - incoming `answer_id` ещё не использован.
5. Поддержать pending correction question для того же `decision_key`: ответ с корректным `supersedes_answer_id` закрывает этот pending-вопрос и заменяет старый active-ответ.
6. Сохранить atomic behavior: при любой ошибке `state.json` не меняется.
7. Вернуть структурированные ошибки без traceback и private paths:
   - `INTAKE_ANSWER_PAYLOAD_INVALID`;
   - `INTAKE_ANSWER_SUPERSEDES_REQUIRED`;
   - `INTAKE_ANSWER_SUPERSEDES_INVALID`;
   - `INTAKE_ANSWER_STALE_QUESTION`;
   - `INTAKE_ANSWER_CONFLICT`;
   - `INTAKE_ANSWER_STORAGE_FAILED`.
8. Не добавлять новый retry loop. Для `intake-answer` retry не нужен, пока план не докажет временную storage-причину.

Критерии завершения:

- correction ранее закрытого решения проходит с `supersedes_answer_id`;
- correction без `supersedes_answer_id` отклоняется понятной ошибкой;
- старый answer становится `superseded`;
- новый answer становится единственным `active`;
- не затронутые answers остаются active;
- dry run и downstream basis очищаются после correction;
- state не меняется после negative cases.

Проверки этапа:

```bash
UV_CACHE_DIR=/tmp/prd-flow-uv-cache uv run --project . --no-sync --no-python-downloads pytest -q tests/unit/test_stage2_intake_answer_cli.py tests/unit/test_dynamic_intake_state.py
UV_CACHE_DIR=/tmp/prd-flow-uv-cache uv run --project . --no-sync --no-python-downloads ruff check src tests
```

### Этап 2. P0 - generic orchestrator backtrack route

Цель - публичный PRD Flow корректно обрабатывает пользовательский backtrack без product-specific правил и без догадок после CLI ошибки.

Работы:

1. Обновить `agents/orchestrator.md`: при явной или смысловой correction сначала вызвать `intake-status`, найти active answer по `decision_key` и передать его `answer_id` как `supersedes_answer_id`.
2. Обновить `SKILL.md` и `references/workflow.md`: описать generic backtrack rule без примеров, завязанных на продуктовую область.
3. Запретить создание нового question как замену supersede-механизму, если пользователь меняет уже существующее решение.
4. Разрешить answer текущего pending correction question, если runtime уже находится в таком состоянии, но только с `supersedes_answer_id`.
5. Если пользователь возвращается к решению, закрытому несколько ходов назад, сохранить correction и перестроить оставшиеся вопросы из state.
6. Если correction делает более поздний active answer противоречивым, Product Manager не переводит answered item обратно в `open` и не переносит ответ автоматически. Он создаёт отдельный open conflict-resolution questionnaire item в текущем scope или задаёт один новый видимый вопрос. Прежний later answer остаётся active до ответа на conflict-resolution question, а затем заменяется через обычный supersede.
7. Если пользователь добавляет новое решение, не supersede старые answers. Создать новый пункт опросника или закрыть его сразу, когда данных достаточно.
8. Если CLI вернул structured error, не угадывать обходной путь. Показать пользователю одну полезную причину только тогда, когда требуется его действие.

Критерии завершения:

- публичные инструкции говорят о correction любого прежнего решения, а не о конкретном продукте;
- старый active answer находится из `intake-status`, а не из памяти чата;
- следующий вопрос строится из state после successful correction;
- пользователь не видит service profile, internal questionnaire, history, deferred scopes или superseded answers;
- `prd-dry-run` и downstream commands остаются заблокированы без актуального passed dry run.

Проверки этапа:

```bash
UV_CACHE_DIR=/tmp/prd-flow-uv-cache uv run --project . --no-sync --no-python-downloads pytest -q tests/scenarios/test_stage4_public_skill.py tests/scenarios/test_stage8_product_scenarios.py
UV_CACHE_DIR=/tmp/prd-flow-uv-cache uv run --project . --no-sync --no-python-downloads ruff check .
```

## 8. Generic regression scenarios

Сценарии должны использовать нейтральные `decision_key`, `scope_id`, `question_id` и synthetic product text. Нельзя использовать конкретный канал, сервис, бренд или доменную сущность из ручного теста как нормативный fixture.

1. Correction последнего решения. Пользователь меняет только что закрытый answer; старый answer становится `superseded`, новый становится единственным `active`.
2. Backtrack более раннего решения. После трёх сохранённых ответов пользователь меняет первый answer; второй и третий answers сохраняются, если они не противоречат correction.
3. Wrong-direction correction. Пользователь отвечает на текущий вопрос фразой со смыслом «мы идём не туда, вернёмся к прошлому решению». Orchestrator не сохраняет ответ на текущий вопрос как новое решение, а делает correction старого active answer.
4. Additive decision. Пользователь добавляет новое решение, которое не заменяет старое. Runtime создаёт новый questionnaire item или сразу закрывает его, старые answers остаются active.
5. Pending correction recovery. State уже содержит pending question для того же `decision_key`, а старый answer ещё active. Ответ с `supersedes_answer_id` закрывает pending question и восстанавливает нормальный route.
6. Contradictory later answer. Correction раннего решения делает более поздний answer сомнительным. Старый answered questionnaire item не возвращается в `open`; runtime создаёт отдельный conflict-resolution item, а replacement более позднего answer проходит через обычный supersede.

## 9. Acceptance criteria

| ID | Критерий |
|---|---|
| `AC-CORRECTION-01` | Backtrack работает для любого active answer в текущем scope, независимо от того, сколько вопросов прошло после него. |
| `AC-CORRECTION-02` | Existing-decision correction требует `supersedes_answer_id`; без него state не меняется. |
| `AC-CORRECTION-03` | После correction по `decision_key` остаётся ровно один active answer. |
| `AC-CORRECTION-04` | Pending correction question можно завершить корректным supersede без ручной правки state. |
| `AC-CORRECTION-05` | Не затронутые answers, scope decisions и answered questionnaire items сохраняются; конфликт не открывает answered item повторно. |
| `AC-CORRECTION-06` | Product correction инвалидирует dry run, PRD basis и downstream gates. |
| `AC-CORRECTION-07` | CLI возвращает structured safe error с причиной и действием, без traceback и private paths. |
| `AC-CORRECTION-08` | Orchestrator берёт старый `answer_id` из `intake-status`, а не из памяти чата. |
| `AC-CORRECTION-09` | Публичный контракт не содержит product-specific сценарии, service profile или fixed questionnaire. |
| `AC-CORRECTION-10` | Пользователь видит один вопрос или одно действие, но не internal questionnaire, историю ответов, deferred scopes или superseded answers. |
| `AC-CORRECTION-11` | Исправление не добавляет semantic dedupe, parent keys, lineage, graph или новый public CLI command. |
| `AC-CORRECTION-12` | Полный suite, Ruff, `git diff --check` и Agent Flow validation проходят на одной итоговой ревизии. |

## 10. Финальные проверки для реализации

После последнего изменения выполнить:

```bash
UV_CACHE_DIR=/tmp/prd-flow-uv-cache uv run --project . --no-sync --no-python-downloads pytest -q
UV_CACHE_DIR=/tmp/prd-flow-uv-cache uv run --project . --no-sync --no-python-downloads ruff check .
git diff --check
python3 /Users/ucnlejumper/.codex/skills/agent-flow/scripts/validate-run.py --run-dir <run-dir>
```

Дополнительно доказать:

- все `AC-CORRECTION-01` ... `AC-CORRECTION-12`;
- все шесть generic regression scenarios;
- no product-specific fixture в обязательных сценариях;
- `intake-answer` действительно сохраняет supersede state;
- missing `supersedes_answer_id` даёт точную диагностику и не меняет state;
- pending correction recovery проходит без ручной правки state;
- PRD нельзя создать или использовать без актуального passed dry run после correction;
- schema остаётся v4;
- новых зависимостей и внешних записей нет.

## 11. Definition of Done

Реализацию можно закрыть как `ship`, только если:

- этапы выполнены по порядку;
- проверены хеши трёх источников из раздела 1;
- исходный dirty worktree зафиксирован и сохранён;
- все targeted tests зелёные после своих этапов;
- полный pytest зелёный;
- Ruff зелёный;
- `git diff --check` зелёный;
- 12 acceptance criteria доказаны;
- шесть generic scenarios проходят;
- публичные инструкции не привязаны к продуктовой области;
- независимые QA Verifier и Reviewer проверили одну итоговую ревизию;
- Agent Flow trace проходит validation;
- project memory обновлена;
- нет scope violations и блокеров;
- commit создаётся только по отдельному запросу пользователя.

## 12. Риски

1. Orchestrator всё ещё сам сопоставляет пользовательскую фразу с `decision_key`. Runtime не должен решать это семантически, иначе появится запрещённая semantic dedupe.
2. Если один пользовательский ответ меняет несколько старых решений, реализация должна сохранить одно видимое сообщение и несколько внутренних изменений только в рамках существующего атомарного turn contract. Если это потребует нового публичного command или schema v5, run надо остановить как scope violation.
3. Live session из ручного теста нельзя править вручную как часть реализации. Она должна стать recoverable через обычный `intake-answer` после фикса.
