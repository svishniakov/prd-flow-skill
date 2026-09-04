# PRD Flow v2: план исправления dynamic intake после ручного UAT

Статус: готов к реализации

Версия: 0.1

Дата: 2026-09-02

## 1. Источники и назначение

План устраняет дефекты, найденные в ручном UAT dynamic intake. Он не заменяет и не меняет утверждённые документы:

- `docs/design/prd-flow-v2-dynamic-intake.md`, SHA-256 `e6005cbd008c910ddf9259863fdd399a2e6199e1c137104ecfcbe43513a8400c`;
- `docs/design/prd-flow-v2-dynamic-intake-implementation-plan.md`, SHA-256 `302f588dc77a904ea306affe60c3cc9e0a72c36d3c1216274dec6a637c3a29cb`.

Оба хеша проверены перед созданием плана. При конфликте действует продуктовая спецификация.

Цель исправления - гарантировать запуск и сохранение intake-сессии, восстановить state-first маршрут и исключить создание PRD в обход passed dry run.

## 2. Подтверждённые решения

1. Первая техническая ошибка `session-create` не завершает PRD Flow.
2. После первой ошибки разрешены три повторные попытки. Всего допустимы одна первичная попытка и три retry.
3. Retry не повторяет заведомо неверную операцию. Перед новой попыткой runtime классифицирует причину и применяет безопасное механическое исправление, если оно доступно.
4. Если автоматическое восстановление не помогло, пользователь получает подтверждённую причину и конкретное действие: обновить Python, подготовить окружение, обновить skill или разрешить private storage. Неподтверждённые рекомендации запрещены.
5. После действия пользователя bootstrap продолжается с уже полученным первым ответом. Повторять стартовый или первый продуктовый вопрос нельзя.
6. Пока сессия не создана, продуктовый маршрут не продолжается: следующий вопрос, source sync, dry run, PRD и роли не запускаются.
7. Повторы закрытых вопросов и потеря KPI сначала считаются следствием отсутствующего state. Отдельное автоматическое семантическое сравнение в Python не добавляется.
8. После успешного старта следующий вопрос строится по сохранённому `intake-status` и active-only projection, а не по памяти чата.

## 3. Доказанные причины

### 3.1. Неполный контракт запуска

`session-create` принимает поля `session_id`, `prd_id`, `document_ref`, `initial_request`, `source_versions` и необязательный `initial_turn`. Этот контракт есть в коде и тестах, но не закреплён как точный typed payload для orchestrator.

Во время UAT orchestrator угадывал структуру JSON. Обязательные поля отсутствовали, а CLI сворачивал `KeyError`, Pydantic validation и `OSError` в строку `session-create failed`.

### 3.2. Ложный успех pre-check

Текущий `pre-check` проверяет безопасность пути и config. Он не доказывает:

- наличие поддерживаемого Python;
- доступность `uv` и подготовленного окружения;
- возможность создать каталог private storage;
- возможность атомарно записать, заменить, прочитать и удалить временный файл.

Поэтому пользователь успевает ответить на вопрос до обнаружения проблемы хранения.

### 3.3. Небезопасное чтение отсутствующего state

Общий загрузчик преобразует только ошибку версии схемы в `STATE_SCHEMA_UNSUPPORTED`. Отсутствующий или повреждённый `state.json` может выйти наружу как traceback.

### 3.4. Fail-open в orchestrator

Публичные инструкции требуют вызвать `session-create`, но не задают recovery-loop и разрешённые действия после ошибки. В UAT orchestrator продолжил интервью по истории чата, запускал диагностику вручную, синхронизировал источники и перешёл к PRD.

### 3.5. Производные ошибки интервью

Без сохранённого state модель не видела active answers и повторяла закрытые решения. В том же прогоне были потеряны зафиксированный KPI и прежние ответы. Эти симптомы нельзя считать отдельной проблемой semantic deduplication до повторного UAT на рабочей сессии.

## 4. Границы исправления

### Входит

- typed payload для `session-create`;
- полноценный `pre-check` среды и private storage;
- idempotent session creation;
- одна первичная попытка и три retry;
- безопасные структурированные ошибки без traceback;
- recovery-инструкции, зависящие от фактической причины;
- запрет продолжения продуктового маршрута до сохранённой сессии;
- state-first выбор следующего вопроса;
- повторная проверка fast-forward, corrections и scope decomposition;
- запрет прямой записи первой редакции PRD;
- unit, CLI, scenario и ручной UAT.

### Не входит

- schema v5 или миграция schema v3;
- новый сервис, БД, очередь, scheduler или внешнее хранилище;
- хранение state в репозитории или в истории чата;
- новая публичная команда;
- автоматическая semantic deduplication пользовательских фраз;
- fixed questionnaire или service profile;
- второй PRD;
- новые parent keys, lineage или граф решений;
- автоматическая установка или обновление зависимостей без согласия пользователя;
- изменение продуктовой спецификации или основного Implementation Plan.

## 5. Recovery-контракт

### 5.1. Pre-check до первого вопроса

`pre-check` должен вызвать существующую проверку runtime и выполнить одноразовый write probe в private storage. Probe создаёт временный каталог вне репозитория, атомарно записывает файл, читает его и удаляет. После успеха не остаётся пользовательских данных.

Успешный ответ содержит:

- `ready_for_intake: true`;
- версию runtime;
- версию Python;
- версию state schema;
- подтверждение готовности private storage.

Версия загруженного Python-пакета сравнивается с версией `pyproject.toml` из того же skill root. Также проверяются schema v4 и наличие утверждённых intake-команд. Только доказанное расхождение даёт `RUNTIME_VERSION_MISMATCH`.

Неуспешный ответ содержит безопасный code, признак retryable и рекомендуемое действие. Абсолютные private paths, traceback и содержимое state не возвращаются.

### 5.2. Typed session-create

В `contracts.py` добавляется неперсистентная Pydantic-модель `SessionCreatePayload`. Она описывает текущие поля без изменения `SessionState` и schema v4.

`session-create` сначала валидирует весь payload, затем создаёт state и сохраняет его одной атомарной операцией. Частичный `state.json` запрещён.

Поддерживаются два утверждённых варианта:

- пустой CREATE: ответ на стартовый вопрос становится `initial_request`; `initial_turn` отсутствует;
- CREATE с исходной постановкой: `initial_request` хранит исходный ввод, а первый продуктовый вопрос и ответ передаются через `initial_turn`.

`session_id`, `prd_id` и `document_ref` создаются один раз до первой попытки и не меняются во время recovery. `document_ref` можно сохранить до появления файла, но создавать пользовательский PRD до passed dry run нельзя.

Точный payload и один короткий пример фиксируются во внутреннем workflow для orchestrator. Пользователь этот JSON не видит.

### 5.3. Idempotency

Все retry используют одинаковые `session_id`, `prd_id`, `document_ref`, input snapshot и initial turn.

Если предыдущая попытка сохранила полностью совпадающую сессию, повтор возвращает успех и существующий state. Если identity совпадает, а содержимое отличается, runtime возвращает `SESSION_CREATE_CONFLICT` и не перезаписывает данные.

### 5.4. Retry policy

Recovery-loop:

1. Выполнить первичный `session-create`.
2. При ошибке получить структурированную причину.
3. Исправить только подтверждённую механическую причину.
4. Повторить вызов не более трёх раз с короткими паузами 100, 250 и 500 миллисекунд.
5. После каждого успешного ответа немедленно вызвать `intake-status` и проверить identity сохранённой сессии.

Ошибочный payload не отправляется повторно без изменения. Ошибка доступа не маскируется повтором. Потерянный ответ CLI восстанавливается idempotent-вызовом с тем же payload.

Retry временной файловой операции выполняет один runtime-helper внутри `session-create`. Orchestrator не добавляет второй слепой цикл поверх этих попыток. Новый bootstrap-цикл начинается только после исправления payload или подтверждённого действия пользователя.

### 5.5. Действия после исчерпания retry

PRD Flow остаётся в bootstrap recovery. Это не новый `IntakeStatus` и не новая сохранённая сущность: сессия ещё не существует.

Пользователь получает одно короткое сообщение с причиной и действием. После действия пользователя выполняются новый `pre-check` и повтор того же bootstrap. Первый ответ восстанавливается из текущего видимого диалога и сохраняется до продолжения интервью.

До успеха разрешены только `pre-check`, подготовка окружения после согласия пользователя и повторный `session-create`.

Запрещены:

- следующий продуктовый вопрос;
- `sync-canonical-sources`;
- `intake-question`, `intake-answer`, `scope-select` и `prd-dry-run`;
- создание candidate или `prd.md`;
- изменение task artifacts;
- запуск ролей и других sub-agents;
- Template Checker, review, approval и publication.

## 6. Диагностика и помощь пользователю

| Code | Что доказано | Автоматическое действие | Что видит пользователь |
|---|---|---|---|
| `SESSION_CREATE_PAYLOAD_INVALID` | Не хватает поля или поле не прошло Pydantic validation | Пересобрать payload по `SessionCreatePayload`, затем retry | Ничего, если recovery успешен |
| `SESSION_STORE_TEMPORARY_FAILURE` | Временная файловая ошибка | Повторить атомарную запись в рамках retry budget | Ничего, если recovery успешен |
| `SESSION_STORE_UNAVAILABLE` | Private storage недоступен для записи | Повторить probe; не менять storage на папку репозитория | Разрешить запись в private storage или выбрать разрешённый внешний каталог |
| `RUNTIME_UV_UNAVAILABLE` | `uv` отсутствует в PATH | Автоматического изменения нет | Установить или вернуть `uv` в PATH, затем продолжить |
| `RUNTIME_PYTHON_UNSUPPORTED` | Версия Python ниже 3.12 | Автоматического изменения нет | Выбрать Python 3.12 или новее и повторно подготовить окружение |
| `RUNTIME_ENV_UNAVAILABLE` | Подготовленный runtime не запускается | Предложить существующую setup-команду | Разрешить подготовку окружения, затем продолжить |
| `RUNTIME_VERSION_MISMATCH` | Версия runtime не соответствует текущему skill contract | Автоматического изменения нет | Обновить или переустановить skill из подтверждённого источника |
| `SESSION_STATE_MISSING` | Команда чтения вызвана без созданной сессии | Вернуться в bootstrap recovery | Скрыть внутреннюю ошибку; при необходимости показать действие из первопричины |
| `SESSION_STATE_CORRUPT` | State существует, но не проходит чтение или Pydantic validation | Не перезаписывать автоматически | Предложить начать новую сессию; повреждённый state сохранить для диагностики |
| `SESSION_CREATE_CONFLICT` | По identity найдено другое содержимое | Не перезаписывать | Предложить продолжить найденную сессию или начать новую |
| `STATE_SCHEMA_UNSUPPORTED` | Найдена schema v3 | Сохранить безопасный отказ | Начать новую schema v4 session |

Обновление Python, окружения или skill нельзя советовать наугад. Рекомендация появляется только для соответствующего code.

## 7. Этапы реализации

### Этап 1. P0 - надёжный bootstrap

Цель - session creation завершается успехом после восстанавливаемого сбоя или переводит пользователя в понятный recovery без потери первого ответа.

Файлы:

- `src/prd_flow/contracts.py`;
- `src/prd_flow/paths.py`;
- `src/prd_flow/storage.py`;
- `src/prd_flow/cli.py`;
- `tests/unit/test_stage1_cli_contracts.py`;
- `tests/unit/test_intake_plan_first_turn.py`;
- новый компактный файл `tests/unit/test_session_bootstrap_recovery.py`, если существующие тесты станут нечитаемыми.

Работы:

1. Добавить `SessionCreatePayload`.
2. Подключить полную runtime-проверку к `pre-check`.
3. Добавить безопасный write probe private storage.
4. Вернуть структурированные ошибки вместо `session-create failed` и traceback.
5. Сделать `session-create` idempotent для одинакового payload.
6. Добавить три retry для временных write failures.
7. Обработать missing/corrupted state общим безопасным путём.
8. Сохранить единый `STATE_SCHEMA_UNSUPPORTED` для schema v3.

Критерии завершения:

- сбой первых трёх записей и успех четвёртой создаёт одну корректную сессию;
- четыре последовательных сбоя не оставляют частичного state;
- повтор после потерянного CLI response возвращает существующую сессию;
- invalid payload показывает внутреннюю причину без traceback;
- недоступный private storage блокируется на `pre-check` до первого вопроса;
- schema остаётся v4, зависимости не меняются.

### Этап 2. P0 - recovery и жёсткие gates orchestrator

Цель - prompt и skill не обходят runtime после ошибки bootstrap.

Файлы:

- `SKILL.md`;
- `agents/orchestrator.md`;
- `references/workflow.md`;
- `references/quality-gates.md`;
- `tests/scenarios/test_stage4_public_skill.py`.

Работы:

1. Добавить точный внутренний session-create payload.
2. Описать recovery-loop и retry budget.
3. Зафиксировать список разрешённых действий до успешной сессии.
4. Запретить fallback на память чата как альтернативный state store.
5. Разрешить использовать текущий диалог только для повторного сохранения потерянного первого ответа.
6. Запретить прямую запись первой редакции PRD. Orchestrator создаёт только private candidate для `prd-dry-run`; пользовательский `prd.md` продвигает runtime.
7. Запретить роли, source sync и downstream-проверки до подтверждённой сессии и passed dry run.
8. Убрать служебное вступление перед первым вопросом.

Критерии завершения:

- первая recoverable ошибка скрыта от пользователя и исправляется в пределах retry budget;
- ошибка, требующая действия пользователя, выдаёт одну точную инструкцию;
- после recovery первый ответ не запрашивается повторно;
- trace с failed bootstrap не содержит product question, source sync, candidate, PRD, file edit или role launch;
- trace до passed dry run не содержит пользовательского `prd.md` или role launch.

### Этап 3. P1 - state-first интервью

Цель - проверить производные дефекты после восстановления state и исправить только подтверждённые остаточные проблемы.

Файлы меняются только при воспроизводимом дефекте на рабочей сессии:

- `src/prd_flow/state_machine.py`;
- `src/prd_flow/cli.py`;
- `agents/orchestrator.md`;
- `references/workflow.md`;
- `tests/unit/test_dynamic_intake_state.py`;
- `tests/scenarios/test_stage8_product_scenarios.py`.

Порядок:

1. После каждого успешного `session-create` и `intake-answer` читать новый `intake-status`.
2. Строить следующий вопрос только из active-only projection.
3. Повторить UAT с закрытыми решениями и KPI.
4. Если повторы исчезли, не добавлять отдельную логику.
5. Если повтор сохраняется при наличии active answer, проверить использование `decision_key` и порядок чтения state.
6. Не сравнивать пользовательские фразы семантически в Python.
7. Проверить product correction: старый ответ получает `superseded`, dry run и downstream basis инвалидируются.
8. Проверить расширение одного scope до самостоятельной области: интервью ставится на паузу и ждёт `scope-select`.
9. Убрать вопросы о способе технической реализации из PM intake. Технические ограничения фиксируются как dependency или scope boundary.

Критерии завершения:

- активный `decision_key` не спрашивается повторно;
- ранее сохранённый KPI остаётся в active-only projection;
- противоречащая правка создаёт superseded answer и требует новый dry run;
- `separate_scope` не продолжает интервью до `scope-select`;
- пять утверждённых продуктовых сценариев остаются единственной ограниченной проверкой динамической семантики.

## 8. Тесты

### Механические тесты

- точная валидация `SessionCreatePayload`;
- idempotent retry с тем же payload;
- fault injection на каждой из четырёх попыток;
- отсутствие частичного state;
- write probe для writable, unsafe и unwritable private root;
- отдельные code для Python, runtime, storage, payload, missing state и schema v3;
- redaction абсолютных private paths и отсутствие traceback;
- запрет всех session-reading команд при missing state;
- отсутствие PRD и role basis без passed dry run;
- сохранение active-only projection после retry.

### Публичные сценарии

Существующие пять сценариев не расширяются в semantic matrix:

1. dependency-only внутри одной фичи;
2. две самостоятельные фичи;
3. «я уже отвечал» при сохранённом ответе;
4. capture gap;
5. ambiguity rebase после двух неудачных уточнений.

Bootstrap retry, диагностика и hard gates проверяются механическими CLI и trace-тестами, а не новыми семантическими сценариями.

### Ручной UAT

1. Запустить чистый CREATE. Убедиться, что первый вопрос точный и без вступления.
2. Ответить на первый вопрос. Проверить, что сессия создана и `intake-status` содержит первый ответ.
3. В тестовом окружении сломать первые три записи. Четвёртая попытка должна создать одну сессию без повторного вопроса.
4. Сделать private storage недоступным. Пользователь должен получить одну точную инструкцию; PRD Flow не должен продолжить интервью.
5. Восстановить доступ и продолжить. Первый ответ должен сохраниться без повторного ввода.
6. Закрыть несколько решений, включая KPI. Следующие вопросы не должны возвращаться к ним.
7. Дать продуктовую корректировку. Старое решение должно исчезнуть из active projection, dry run должен стать неактуальным.
8. Добавить самостоятельный scope. Интервью должно остановиться на scope choice.
9. Дойти до dry run. До его успеха не должно быть пользовательского `prd.md`, task-artifact edits или ролей.
10. После passed dry run проверить один PRD только из active scope.

## 9. Связь с AC

| AC | Доказательство после исправления |
|---|---|
| `AC-INTAKE-01`, `AC-INTAKE-02` | Реальный pre-check, typed session-create, retry и сохранение первого хода |
| `AC-INTAKE-03`, `AC-INTAKE-04` | Один open question и state-first update после каждого ответа |
| `AC-INTAKE-05` | Saved-answer fast-forward после успешного bootstrap |
| `AC-INTAKE-06`, `AC-INTAKE-07` | Существующие ask-count и ambiguity-rebase тесты без semantic engine |
| `AC-INTAKE-08`, `AC-INTAKE-09`, `AC-INTAKE-10` | Повторная проверка dependency, separate scope и scope-select |
| `AC-INTAKE-11`, `AC-INTAKE-12`, `AC-INTAKE-13` | Ни candidate, ни PRD не обходят актуальный passed dry run и active-only projection |
| `AC-INTAKE-14` | Ошибки recovery не раскрывают state, Q&A, paths или служебные команды |
| `AC-INTAKE-15` | Correction supersedes старый ответ и инвалидирует basis |
| `AC-INTAKE-16` | Неустранимая внешняя причина не создаёт PRD; bootstrap recovery не подменяет продуктовый blocked |

## 10. Проверки по этапам

После этапа 1:

```bash
UV_CACHE_DIR=/tmp/prd-flow-uv-cache uv run --project . --no-sync --no-python-downloads pytest tests/unit/test_stage1_cli_contracts.py tests/unit/test_intake_plan_first_turn.py tests/unit/test_session_bootstrap_recovery.py -q
UV_CACHE_DIR=/tmp/prd-flow-uv-cache uv run --project . --no-sync --no-python-downloads ruff check src tests
```

После этапа 2:

```bash
UV_CACHE_DIR=/tmp/prd-flow-uv-cache uv run --project . --no-sync --no-python-downloads pytest tests/scenarios/test_stage4_public_skill.py -q
git diff --check
```

После этапа 3:

```bash
UV_CACHE_DIR=/tmp/prd-flow-uv-cache uv run --project . --no-sync --no-python-downloads pytest tests/unit/test_dynamic_intake_state.py tests/scenarios/test_stage8_product_scenarios.py -q
```

Финальные проверки:

```bash
UV_CACHE_DIR=/tmp/prd-flow-uv-cache uv run --project . --no-sync --no-python-downloads pytest -q
UV_CACHE_DIR=/tmp/prd-flow-uv-cache uv run --project . --no-sync --no-python-downloads ruff check .
git diff --check
```

## 11. Definition of Done

Исправление готово, когда:

- `pre-check` доказывает готовность Python, runtime и private storage;
- `session-create` использует typed payload и сохраняет первый ход атомарно;
- одна первичная попытка и три retry покрыты fault injection;
- потерянный CLI response восстанавливается idempotent-вызовом;
- после исчерпания retry пользователь получает подтверждённую причину и конкретное действие;
- после действия пользователя bootstrap продолжается без повторного первого ответа;
- missing или corrupted state не показывает traceback;
- state остаётся единственным источником следующих вопросов;
- повторы решений и потеря KPI не воспроизводятся на исправной сессии;
- semantic comparison в Python не добавлен;
- scope expansion проходит через `separate_scope` и `scope-select`;
- до актуального passed dry run нет пользовательского PRD, task-artifact edits, ролей или downstream-проверок;
- PRD строится только из active-only projection;
- все 16 AC имеют свежие доказательства;
- пять ограниченных продуктовых сценариев проходят;
- полный pytest, Ruff и `git diff --check` проходят;
- хеши спецификации и основного Implementation Plan не изменились;
- новых зависимостей, сервисов, внешних записей и commit нет.
