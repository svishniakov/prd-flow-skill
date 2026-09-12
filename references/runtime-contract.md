# Контракт команд PRD Flow

Этот файл обязателен перед первой командой PRD Flow. Он описывает установленный runtime версии `0.2.0`, schema v4. Команды, параметры и формы JSON бери отсюда. Примеры показывают структуру; продуктовые ответы, идентификаторы и пути подставляются из текущего сеанса.

## Запуск установленного скилла

`<skill-root>` означает абсолютную папку, содержащую загруженный `SKILL.md`. Используй этот путь и при запуске из другого проекта, и при установке через символическую ссылку. Не ищи Python в проекте пользователя и не подменяй его системным Python.

Единый префикс каждой команды:

```bash
"<skill-root>/.venv/bin/python" -I -B -m prd_flow
```

`-I` изолирует импорты от рабочей папки и переменных окружения Python; `-B` запрещает создание байткода. Текущую папку менять не требуется. Путь к самому Python не разрешай через `realpath`: он должен запускаться через `.venv/bin/python`, чтобы сохранить связь с установленными зависимостями.

Во время PRD-сеанса запрещены `uv`, `pip`, установка пакетов, `sync`, создание виртуального окружения и обновление скилла. `pre-check` проверяет уже работающий установленный runtime, версию, команды и возможность записи состояния. Он не запускает менеджер пакетов. Отсутствие установленного Python или его зависимостей означает дефект установки; сообщи точную ошибку и остановись, не пытайся настраивать среду в продуктовом диалоге.

Отказ песочницы в запуске или записи не доказывает дефект установки. Запроси разрешение штатным инструментом на ту же конкретную операцию и повтори её после получения доступа. Не меняй зависимости или хранилище ради обхода ограничений.

## Общие правила входа

- В таблице ниже показана часть команды после единого префикса. `<prd-id>` всегда совпадает с `prd_id` созданной сессии; это не `session_id`.
- Каждая команда, кроме `route-entry`, дополнительно принимает необязательный `--private-root <absolute-directory>`. В обычном сеансе параметр опускается: runtime использует системное хранилище `prd-flow` вне Git. Один сеанс всегда использует одно хранилище.
- Все пути абсолютные. `<file>` и другие параметры в угловых скобках заменяются значениями, а не передаются буквально. Пути и строковые аргументы заключаются в кавычки.
- `stdin` означает стандартный ввод процесса. JSON передаётся перенаправлением из UTF-8 файла: `< "/absolute/payload.json"`. JSON никогда не передаётся позиционным аргументом командной строки.
- `--file` не заменяет stdin. Тип файла определяется строкой таблицы: JSON и Markdown нельзя менять местами. Пустой stdin для команды без JSON закрывай через `< /dev/null`, если инструмент оставляет его открытым.
- Временные файлы создавай инструментом редактирования в отдельной временной папке текущего сеанса вне Git; не используй общие имена файлов между сеансами. Состояние и готовый PRD записывает runtime. Не редактируй `state.json` вручную.
- Вложенные модели используют только перечисленные поля. Не добавляй ключи по аналогии и не заменяй массив строк одной строкой. Необязательное поле лучше опустить, чем передать `null`, если `null` для него не разрешён.

## Все команды

| Команда и обязательные параметры | stdin | Содержимое `--file` | Результат при успехе |
| --- | --- | --- | --- |
| `pre-check` | Нет | Нет | `status`, `ready_for_intake`, `blocking_errors`; при готовности также версия runtime, Python, schema и готовность записи |
| `configure` | Объект конфигурации источников | Нет | `status: configured` или `skipped` |
| `sync-canonical-sources` | Объект `versions` и `pages` | Нет | `status: ok`, `summary`; необязательные `--force` и `--prd-id <prd-id>`; с `--prd-id` также `prd_id`, `session_bound`, `sources_processed` |
| `route-entry` | `{"request": "<полное сообщение>"}` | Нет | `status: ok`, `scenario` |
| `session-create` | Объект сессии | Нет | `status: ok`, `state_saved: true`, `schema_version: 4`, `idempotent_replay`, `write_attempts`, `max_retries`, `stage`, `next_action` |
| `session-status --prd-id <prd-id>` | Нет | Нет | `status: ok`, `state` с версией документа и состоянием процесса |
| `intake-status --prd-id <prd-id>` | Нет | Нет | `status: ok`, `language`, `control_state`, `active_projection`, `canonical_sources` |
| `intake-question --prd-id <prd-id> --file <question.json>` | Нет | Плоский объект вопроса, без внешнего `question` | `status: ok`, `question_id`, `decision_key`, `topic` |
| `intake-answer --prd-id <prd-id> --file <answer.json>` | Нет | Объект с обязательным `answer` | `status: ok`, `boundary_version`, `topic` |
| `scope-select --prd-id <prd-id> --file <scope.json>` | Нет | Объект выбора scope | `status: ok`, `active_scope_id`, `intake_status` |
| `prd-dry-run --prd-id <prd-id> --file <candidate.md>` | Объект с `pm_result` | Markdown кандидата PRD | `status: ok`, `dry_run_status`, `intake_status`, `next_action`; при продвижении также версия и статус PRD |
| `check-template --prd-id <prd-id>` | Нет | Нет | `status: ok`, `passed`, `findings`, ссылки на снимок и хеши шаблона |
| `save-prd --prd-id <prd-id> --file <revision.md>` | Объект редакции | Markdown редакции | `status: ok`, `document_revision`, `document_hash`, `prd_status`, `next_action` |
| `record-check --prd-id <prd-id> --file <check.json>` | `{"kind": "role"}` или `{"kind": "sequential-thinking"}` | Объект результата выбранной проверки | `status: ok`, `stage`, `next_action` |
| `next-action --prd-id <prd-id>` | Нет | Нет | `status: ok`, `next_action` |
| `prepare-publication --prd-id <prd-id> --file <prd.md>` | Объект подтверждения публикации | Актуальный Markdown PRD | `status: ok`, `operation`, `target_ref`, `local_prd_hash` |
| `record-publication --prd-id <prd-id> --file <response.json>` | Объект выполненной публикации | Ответ публикации: строки `url`, `version` | `status: ok`, `result` |

`route-entry.scenario` принимает `create`, `review-existing`, `resume`, `sync-canonical-sources`. Ссылка выбора скилла `[$prd-flow](.../SKILL.md)` в начале сообщения обозначает тот же вызов, что `$prd-flow`.

## Рабочая последовательность начала сеанса

После чтения этого контракта выполни:

```bash
"<skill-root>/.venv/bin/python" -I -B -m prd_flow pre-check
```

При `ready_for_intake: true` задай первый вопрос по `SKILL.md`. Только после ответа пользователя создай файлы запроса текущего сеанса и выполняй следующую последовательность по мере получения ответов. Это примеры команд, а не разрешение выполнять всё интервью без пользователя.

```bash
"<skill-root>/.venv/bin/python" -I -B -m prd_flow session-create < "<scratch>/session.json"
"<skill-root>/.venv/bin/python" -I -B -m prd_flow intake-status --prd-id "<prd-id>"
```

Из `canonical_sources` получи настроенные URL всех трёх источников. Если конфигурации нет, нужна штатная настройка с пользователем; автоматический `configure {}` запрещён. Через разрешённый Atlassian-инструмент прочитай версии и нужные страницы по правилам normal/force ниже. Сохрани фактические ответы в `<scratch>/sources.json`, затем выполни:

```bash
"<skill-root>/.venv/bin/python" -I -B -m prd_flow sync-canonical-sources --prd-id "<prd-id>" < "<scratch>/sources.json"
"<skill-root>/.venv/bin/python" -I -B -m prd_flow intake-status --prd-id "<prd-id>"
```

При `session_bound: true` и `sources_processed: true` прочитай Markdown всех доступных источников из повторного `intake-status`, включая неизменённый кэш и встроенный шаблон. Сверь правила с исходным запросом и `active_projection.decisions`; конфликт уточни следующим вопросом. Только затем продолжай интервью по одному ходу:

```bash
"<skill-root>/.venv/bin/python" -I -B -m prd_flow intake-question --prd-id "<prd-id>" --file "<scratch>/question.json"
"<skill-root>/.venv/bin/python" -I -B -m prd_flow intake-answer --prd-id "<prd-id>" --file "<scratch>/answer.json"
"<skill-root>/.venv/bin/python" -I -B -m prd_flow intake-status --prd-id "<prd-id>"
"<skill-root>/.venv/bin/python" -I -B -m prd_flow prd-dry-run --prd-id "<prd-id>" --file "<scratch>/candidate.md" < "<scratch>/dry-run.json"
```

После каждого изменяющего вызова дождись его результата. При ошибке не переходи к следующему шагу. `intake-status` читает сессию по переданному `--prd-id`; JSON с `session_id` ему не нужен. Ответ команды не содержит `session_id`: не пытайся проверять отсутствующее поле. Подтверждение создания берётся из `session-create.state_saved`, состояние читается по тому же `prd_id` и в том же хранилище.

### Язык сессии

`session-create` принимает существующее необязательное поле `language`: язык нового PRD, например `ru`, `en` или `ar`; default остаётся `ru`. PM передаёт явное пожелание пользователя, иначе язык начала общения. Язык источников не подменяет этот выбор.

Успешный `intake-status` возвращает верхнеуровневый `language` прямо из сохранённого состояния, без нормализации и перезаписи. При RESUME PM читает его по `--prd-id` и передаёт тот же язык в `RoleTaskPacket.language`. Пользователь не выбирает язык повторно. Ошибки загрузки остаются ошибками без этого поля; `session-status` не меняется.

### Источники в intake-status

`canonical_sources` содержит:

- `configuration_status`: `configured` или `missing`. При `missing` следующий шаг `configure`; исходный запрос остаётся сохранённым. Повреждённая конфигурация даёт ошибку, а не добровольный пропуск источников.
- `sources_processed`: все три источника обработаны для выбранной сессии, настройки и снимки совпадают, обещанное содержание читается.
- `next_action`: `configure`, `sync-canonical-sources` или текущее действие интервью.
- `sources`: объект с ключами `prd_template`, `product_areas`, `metric_tree`.

Каждый элемент `sources` содержит `configured_url` (строка или `null`), `skipped` (boolean, при отсутствии конфигурации `null`), `current_identity` (текущее состояние общего источника или `null`), `session_binding` (привязка выбранной сессии или `null`), `markdown` (текст или `null`), `reason` (объяснение или `null`) и `stale` (boolean).

У `current_identity` и `session_binding` одна форма: `configured_url`, `outcome`, `snapshot_id`, `remote_version`, `reason`. `outcome` принимает `snapshot`, `built-in`, `unavailable`, `skipped`. Снимок и его настоящая версия появляются парой; при отсутствии снимка оба поля `null`. `unavailable` всегда содержит причину и может иметь читаемый кэш. `built-in` допустим только для PRD Template. Эти объекты создаёт runtime; передавать готовую привязку в payload нельзя.

До привязки может быть выдан общий кэш с `session_binding: null`; это ещё не разрешает новый вопрос. После привязки `markdown` всегда относится к `session_binding.snapshot_id`. Если общий снимок или URL изменился, `current_identity` и `session_binding` расходятся, `stale: true`, `sources_processed: false`. Старый текст служит устаревшим контекстом до повторной адресной синхронизации. Он не подменяется новым молча. Кэш адреса A не заменяет недоступный адрес B.

После sync снова читай `intake-status`. Пути и версии не заменяют Markdown, а `sources_processed` не доказывает осмысленное чтение моделью. Полученный текст нужно прочитать и сверить с сохранёнными решениями. Доступность Product Areas и Metric Tree не меняет подтверждение области или метрики пользователем.

### Актуальные решения в intake-status

Перед следующим вопросом и подготовкой PRD читай `active_projection.decisions`. Это согласованные значения выбранной области, вычисленные из сохранённых ответов:

```json
{
  "active_projection": {
    "decisions": {
      "audience": {
        "value": "Игрок и оператор поддержки",
        "source_answer_id": "a-3",
        "decision_key": "audience"
      },
      "problem": {
        "value": "Игроку неясен статус обращения",
        "source_answer_id": "a-1",
        "decision_key": "audience"
      }
    }
  }
}
```

Фрагмент показывает только новое поле; остальные поля ответа сохраняются. В примере `a-1` задал аудиторию и проблему, а `a-3` исправил только аудиторию. Проблема и её источник сохранились. Значения берутся из `boundary_updates`, а не из короткого «Да». При противоречии с исходным запросом или прежним вопросом используй актуальное структурированное решение.

Ключи ограничены перечисленными ниже полями `boundary_updates`, типы значений сохраняются. Отсутствующий ключ означает, что значение неизвестно; `value: null` явно очищает строку, `value: []` очищает список. Очистка не восстанавливает прежнее значение и сама по себе не подтверждает готовность PRD. Последнее сохранённое изменение поля заменяет его целиком, в том числе весь список. Неизменённые поля сохраняются. В новой области без принятых ответов `decisions` пуст; значения других областей в него не попадают.

`source_answer_id` указывает источник конкретного значения и может принадлежать уже заменённому ответу. Для коррекции бери действующий `answer_id` нужного `decision_key` из `active_projection.answer_records`; исторический источник поля нельзя автоматически передавать как `supersedes_answer_id`.

Чтение не изменяет состояние. `decisions` участвует в хешах контекста dry-run: прежнее основание может устареть даже без нового ответа после обновления runtime. Подготовь свежий пакет штатным способом; не переписывай сохранённые хеши. При повреждённой связи ответов обе команды, `intake-status` и `prd-dry-run`, возвращают JSON `SESSION_STATE_CORRUPT` с ненулевым кодом завершения, без частичного контекста, записи dry-run или документа. Продолжение по памяти чата запрещено.

### session.json

```json
{
  "session_id": "<session-id>",
  "prd_id": "<prd-id>",
  "document_ref": "<private-prd-path>",
  "initial_request": "Нужно сократить время обработки входящих обращений.",
  "source_versions": {},
  "language": "ru"
}
```

Обязательны непустые строки `session_id`, `prd_id`, `document_ref`, `initial_request`. `source_versions` необязателен, по умолчанию `{}`; его ключи только `prd_template`, `product_areas`, `metric_tree`, значения строки. `language` необязателен, по умолчанию `ru`.

`source_versions` не создаёт привязку и не заменяет обработку источников. Старые сессии schema v4 без привязок читаются штатно и требуют синхронизации перед новым вопросом.

Идентификаторы создай один раз для нового сеанса; используй уникальный суффикс, чтобы новая проверка той же идеи не попала в прежнюю сессию. При повторе сохранения идентификаторы и исходный JSON не меняются. Для пустого запуска первый ответ на открыватель становится `initial_request`, `initial_turn` отсутствует. Для запуска с постановкой добавь `initial_turn` из уже заданного первого продуктового вопроса и ответа:

```json
{
  "question": {
    "question_id": "q-1",
    "topic": "primary_scenario",
    "decision_key": "request-handling",
    "context": "Нужно уточнить порядок обработки входящего обращения.",
    "decision": "Определить первый шаг обработки обращения.",
    "reason": "Этот шаг задаёт основной сценарий PRD.",
    "question_text": "Как должен обрабатываться новый запрос?",
    "changed_boundary_fields": ["primary_scenario"]
  },
  "answer": {
    "answer_id": "a-1",
    "question_id": "q-1",
    "topic": "primary_scenario",
    "decision_key": "request-handling",
    "answer_text": "Сначала сотрудник разбирает запрос вручную.",
    "changed_boundary_fields": ["primary_scenario"]
  },
  "boundary_updates": {
    "primary_scenario": "Сотрудник вручную разбирает новый запрос."
  }
}
```

Этот объект помещается в `session.json.initial_turn`, а не отправляется как отдельная сессия. `question_id` и `decision_key` в вопросе и ответе должны совпадать. Изменения границ передаются в `initial_turn.boundary_updates`. Полная форма сессии с первым ходом также приведена в [workflow.md](workflow.md).

### question.json

```json
{
  "question_id": "q-1",
  "topic": "primary_scenario",
  "decision_key": "request-handling",
  "context": "Нужно уточнить порядок обработки входящего обращения.",
  "decision": "Определить первый шаг обработки обращения.",
  "reason": "Этот шаг задаёт основной сценарий PRD.",
  "question_text": "Как должен обрабатываться новый запрос?",
  "changed_boundary_fields": ["primary_scenario"]
}
```

Обязательны семь строк: `question_id`, `topic`, `decision_key`, `context`, `decision`, `reason`, `question_text`. Внешнего ключа `question` здесь нет. Необязательны `options` и `changed_boundary_fields`, оба массивы строк, по умолчанию `[]`.

Модель также содержит служебные поля: `answer_text`, `normalized_answer`, `answer_id`, `superseded_by` (строка или `null`), `asked_at`, `answered_at` (дата ISO 8601 или `null`), `status` (`pending`, `answered`, `superseded`, по умолчанию `pending`). При создании нового вопроса эти поля опускай: ими управляет runtime.

### answer.json

```json
{
  "answer": {
    "answer_id": "a-1",
    "question_id": "q-1",
    "topic": "primary_scenario",
    "decision_key": "request-handling",
    "answer_text": "Сначала сотрудник разбирает запрос вручную.",
    "normalized_answer": "Сотрудник вручную разбирает новый запрос.",
    "changed_boundary_fields": ["primary_scenario", "rules_and_branches"],
    "boundary_updates": {
      "primary_scenario": "Сотрудник вручную разбирает новый запрос.",
      "rules_and_branches": ["Первичная обработка запроса выполняется вручную."]
    }
  }
}
```

Для вызовов агента используй эту форму с `answer`. Runtime также принимает плоскую запись ответа, но она не используется в последовательности выше. Обязательные строки внутри `answer`: `answer_id`, `question_id`, `topic`, `decision_key`, `answer_text`. Непустые `decision_key` и `answer_text` обязательны; ссылки на вопрос берутся из текущего состояния, не создаются заново.

Необязательные поля `answer`: `normalized_answer` (строка или `null`), `changed_boundary_fields` (массив строк, `[]`), `boundary_updates` (объект, `{}`), `supersedes_answer_id` (строка или `null`), `scope_boundary_decision` (объект ниже или `null`). Служебные `status` (`pending`, `answered`, `superseded`, по умолчанию `answered`) и `answered_at` (ISO 8601 или `null`) опускай.

Внешние необязательные поля рядом с `answer`:

- `question`: плоская запись вопроса описанной выше формы, когда вопрос и ответ сохраняются одним вызовом. `question_id`, `topic`, `decision_key` совпадают с ответом. Для ответа на уже ожидающий вопрос поле опускается.
- `boundary_updates`: объект изменений, заменяющий `answer.boundary_updates` для этого вызова. В обычном ответе храни изменения только внутри `answer`, чтобы не дублировать их.
- `questionnaire_items`: массив записей опросника, когда модель явно перестраивает его. Отсутствие поля сохраняет текущий опросник; не передавай пустой массив по умолчанию.

При исправлении ответа сначала прочитай `intake-status`, возьми активный `answer_id` нужного решения и передай его как `answer.supersedes_answer_id`. Новый `answer_id` уникален. `decision_key` остаётся тем же. Если исправляющий вопрос уже открыт, используй его `question_id`. Правила разрешения противоречий описаны в [workflow.md](workflow.md).

Ответ на зарегистрированный вопрос старой сессии, допустимая коррекция и идемпотентный повтор сохраняются даже до обработки источников. После записи выполни требуемую синхронизацию до нового вопроса. Новая inline-пара с `question` проходит ту же проверку источников, что `intake-question`.

### Поля boundary_updates

| Тип | Разрешённые поля |
| --- | --- |
| Строка или `null` | `audience`, `problem`, `expected_outcome`, `primary_scenario` |
| Массив строк, включая `[]` | `included_scope`, `excluded_scope`, `rules_and_branches`, `exceptions`, `scenarios`, `confirmed_decisions`, `constraints`, `forbidden_assumptions` |

`changed_boundary_fields` содержит имена изменяемых полей из этой таблицы. Передавай актуальное полное значение каждого изменяемого поля: массив заменяет прежний массив, а не дописывается к нему. `version`, `answer_links`, `answered_question_ids` и новые продуктовые ключи передавать нельзя.

### Scope и опросник

`answer.scope_boundary_decision` содержит обязательные `scope_id` (строка) и `decision` (`owned_behavior`, `dependency_only`, `separate_scope`). Необязательные `action` (`continue_current`, `switch`, `discard` или `null`), `source_answer_id` и `details` (строка или `null`). `separate_scope` останавливает интервью до выбора пользователя.

`scope-select` принимает в файле объект с обязательным `action`: `continue_current`, `switch` или `discard`. Необязательный `scope_id` указывает выбранный scope; для `switch` он обязателен вместе с `questionnaire_items`, массивом заново собранного опросника. Пример продолжения:

```json
{"action": "continue_current"}
```

Каждая запись `questionnaire_items` содержит обязательные строки `question_id`, `decision_key`, `scope_id`, `intent`. Необязательны `status` (`open`, `answered`, `not_applicable`, `replaced`, по умолчанию `open`), `ask_count` (целое от 0 до 2, по умолчанию 0), `question_text`, `answer_id` (строка или `null`). Для отвеченного пункта сохраняй ссылку на активный ответ. `scope_id` должен соответствовать выбранному scope.

### dry-run.json

```json
{"pm_result": {"status": "passed", "gaps": []}}
```

`--file` у `prd-dry-run` содержит Markdown, этот JSON передаётся отдельно через stdin. Обязательный `pm_result.status` принимает `passed` или `failed`; `gaps` содержит массив строк. При `passed` массив пуст; при `failed` он непустой и точно соответствует открытым пунктам текущего опросника в их порядке (`question_text`, а при его отсутствии `decision_key`). Не добавляй выдуманные gaps. Недостающие решения сначала оформи вопросами. Необязательный внешний `questionnaire_items` передаётся только при явной перестройке опросника.

Хеши, активные ответы, версию границ и пакет проверки runtime рассчитывает сам. Не передавай `DryRunGenerationPacket` вместо `pm_result`. `next_action: run-prd-dry-run` означает отсутствие ожидающего ответа, но не доказывает продуктовую полноту: при недостающем решении можно зарегистрировать следующий вопрос. Первый PRD записывается только после `dry_run_status: passed`; `save-prd` не используется для первой редакции.

## Остальные JSON-контракты

### configure и sync-canonical-sources

`configure` настраивает ссылки на продуктовые источники, а не Python. Вызывается только при настройке этих источников пользователем, не при каждой сессии. Поля необязательны: `source_urls` (объект с ключами `prd_template`, `product_areas`, `metric_tree`, значения строка или `null`), `skipped_sources` (массив этих же имён), `atlassian_skipped`, `sequential_thinking_skipped` (boolean, по умолчанию `false`). Не сбрасывай существующий конфиг через `{}` без решения пользователя.

`sync-canonical-sources` принимает `versions` и `pages`, объекты с теми же именами источников. Данные предварительно читаются через разрешённый Atlassian-инструмент; Python не вызывает MCP. Каждая запись `versions`: `available` (boolean, по умолчанию `true`), `version` (строка или `null`), `error` (строка или `null`). При `available: true` версия обязательна. Каждая запись `pages` содержит те же поля и `markdown` (строка или `null`); для доступной страницы обязательны версия и Markdown. Недоступность передавай как `{"available": false, "error": "<безопасная причина>"}`. Не передавай credentials или сырые исключения в `error`.

С `--prd-id` команда обновляет общий кэш и связывает полный результат с явно выбранной сессией. Цель и полнота payload проверяются до записи. Без `--prd-id` команда обновляет только общий кэш, не связывает и не меняет сессии. Не выбирай последнюю сессию автоматически.

В обычном режиме каждый настроенный источник при доступном подключении требует явного результата версии или страницы. Если переданы оба доступных результата, их версии должны совпадать; противоречие возвращает `CANONICAL_SYNC_PAYLOAD_INVALID` до записи. Если версия совпадает с читаемым кэшем того же URL, страницу повторно загружать не нужно. При новой версии, отсутствующем или повреждённом снимке нужна страница либо явная недоступность. `--force` требует страницу каждого настроенного источника или явную недоступность, без сравнения версий. Пропущенный элемент payload не означает недоступность; `{}` не связывает настроенные источники при доступном подключении.

Пример первой синхронизации трёх настроенных синтетических страниц:

```json
{
  "pages": {
    "prd_template": {"version": "1", "markdown": "# PRD Template\n## Задача\n## Сценарии\n"},
    "product_areas": {"version": "2", "markdown": "# Product Areas\nSUPPORT: обращения пользователей.\n"},
    "metric_tree": {"version": "3", "markdown": "# Metric Tree\nResolution Rate: доля решённых обращений.\n"}
  }
}
```

При сохранённом пропуске подключения (`atlassian_skipped: true`) или его недоступности `versions`/`pages` не требуются даже с настроенными URL. Явно пропущенные источники также обрабатываются без сетевых ответов. Для этих случаев допустим `{}` при уже существующей конфигурации. Встроенный PRD Template используется при пропуске шаблона, а также при недоступном внешнем шаблоне без читаемого кэша; внешний URL сохраняется. Недоступные справочники дают `unavailable`, при явном пропуске `skipped`. Читаемый кэш используется только для того же URL с предупреждением. Отсутствующие сведения остаются неизвестными.

В `summary.readiness` поля `prd_template_available`, `product_areas_available`, `metric_tree_available` описывают доступность, а `all_sources_available` означает наличие всех источников. Они не подтверждают продуктовые решения. Повтор `unchanged` тоже связывает пустую сессию. Успех привязки проверяй по `session_bound: true`, затем читай содержание через `intake-status`.

Неверная цель или неполный вход не меняют кэш. При ошибке сохранения сессии после общей синхронизации `CANONICAL_BINDING_STORAGE_FAILED` сообщает `details.cache_updated: true`, `details.session_bound: false`. После устранения причины повтори синхронизацию с тем же `--prd-id`: даже неизменённый кэш завершает привязку. Не повторяй интервью.

### save-prd

stdin содержит необязательные `revision_context`, `change`, `metric`, `product_area` (строка), `product_area_confirmed` (boolean), `open_questions` (массив). Поля опускаются, когда не меняются. Для новой редакции передавай `revision_context` явно. `--file` содержит Markdown; команда фиксирует редакцию и её проверки в состоянии, поэтому текст должен соответствовать сохраняемой редакции документа.

`revision_context`: обязательный `origin` (`initial`, `user`, `ai-slops`, `devils-advocate`, `chief-architect`); `kind` (`editorial`, `product` или `null`); необязательные `question_id`, `decision_key`, `input_hash`, `output_hash` (строка или `null`), `answer_ids`, `applied_changes` (массивы строк, по умолчанию `[]`). `initial` используется runtime для первой редакции и не содержит остальных значений. После первой редакции `kind` обязателен. `product` требует `origin: user` и актуального решения из intake. Продуктовые правки возвращаются в intake и проходят новый dry run. Для `origin: ai-slops`, `kind: editorial` обязательны оба хеша и непустой `applied_changes`.

`change`: обязательные `kind` (`editorial`, `product`) и `reason` (строка). Один элемент `open_questions`: обязательные строки `id`, `question`, `impact`.

`metric`: обязательные `formulation`, `measurement_method` (строки), `source` (`canonical`, `custom`), `state` (`proposed`, `confirmed`). Необязательные строки или `null`: `name`, `code`, `product_area`, `period`, `baseline_value`, `target_value`. `direction`: `up`, `down`, `flat`, `unknown` (по умолчанию `unknown`). `target_kind`: `numeric`, `directional`, `not-applicable`, `unknown` (по умолчанию `unknown`). `target_source`: `canonical`, `user`, `unknown` (по умолчанию `unknown`). При `numeric` обязателен `target_value`. Числовые цели и подтверждение не придумываются за пользователя.

### record-check

При stdin `{"kind": "sequential-thinking"}` файл содержит обязательные строки `status` и `summary`. `status`: `pass`, `pass-with-residual-risks`, `fail`, `skipped-unavailable` или `skipped-technical-error`; служебные состояния модели `pending`, `running`, `stale` не используются как итог проверки.

При stdin `{"kind": "role"}` файл содержит результат роли. Обязательны `role` (`devils-advocate-pm`, `ai-slops-hunter`, `chief-architect`), `basis` (объект ниже), `launch_id` (строка), `verdict` (`pass`, `pass-with-residual-risks`, `fail`, `blocked`, `approve`, `approve-with-risks`, `reject`). Необязательные `findings` (массив замечаний), `proposed_changes`, `strengths_to_preserve`, `residual_risks` (массивы строк), все по умолчанию `[]`. `review_kind` обязателен только для Devil's Advocate (`full`, `closure`, `extra`); у остальных отсутствует или `null`. При `full` и `extra` максимум пять замечаний.

Замечание: обязательные строки `id`, `location`, `practical_risk`; необязательные `proposed_change`, `regression_for` (строка или `null`).

Формы `basis`:

- AI Slops Hunter: `document_revision` (целое не меньше 1), `document_hash` (строка `sha256:` и 64 шестнадцатеричных символа), `source_versions` (объект имён источников и версий).
- Devil's Advocate: `document` (предыдущая форма), `boundary_version` (целое не меньше 1).
- Chief Architect: `product_review` (предыдущая форма), необязательные `risk_decision_version` (целое не меньше 1 или `null`) и `risk_decision_hash` (SHA-256 или `null`). Версия и хеш решения по рискам задаются вместе.

Основание проверки берётся из текущей сессии и пакета роли; его нельзя придумывать или брать от прежней редакции. Порядок проверок и допустимые вердикты ролей определены в [role-packets.md](role-packets.md) и [quality-gates.md](quality-gates.md). `kind: template-checker` запрещён: для шаблона есть `check-template`.

### Публикация

`prepare-publication`: stdin содержит обязательные `operation` (`create`, `update`) и `target_ref` (строка). Необязательный `confirmed_at` (ISO 8601); без него используется текущее UTC-время. `--file` указывает актуальный PRD. Вызов разрешён после текущего `approved` и отдельного подтверждения пользователя для этой редакции и цели. Команда сохраняет разрешение, но не пишет страницу в Confluence.

`record-publication`: stdin содержит обязательные `operation` (`create`, `update`), `local_prd_file` (абсолютный путь к опубликованному Markdown), `target` (объект). В `target` обязательны `opaque_ref` (строка), `operation`; для `create` также `space`, `title`, для `update` также `page`. Необязательные `space`, `parent`, `title`, `page` принимают строку или `null`. `operation` и `opaque_ref` должны совпадать с подтверждённой операцией и целью. Файл `--file` содержит фактический ответ внешнего инструмента, преобразованный в `{"url": "<actual-url>", "version": "<actual-version>"}`. Обе строки обязательны. Успех не имитируется; после записи разрешение считается использованным.

## Результаты и ошибки

Код завершения процесса и JSON проверяются вместе. `pre-check` может завершиться с кодом 0 и вернуть `status: blocked`; продолжать можно только при `ready_for_intake: true`. `configure` имеет собственные успешные статусы из таблицы. У остальных команд ожидается `status: ok`, но проверка может при этом вернуть `passed: false` или `dry_run_status: failed`.

Ошибки создания сессии и intake возвращают `status: error`, `code`, `message`, `action`, `retryable`; возможны `details`, `attempts`, `max_retries`. Ошибка вопроса `INTAKE_QUESTION_PAYLOAD_INVALID` означает неверную форму JSON-файла, `INTAKE_QUESTION_CONFLICT` означает несовместимость с текущим вопросом. У остальных команд возможны ненулевой код завершения и текст в stderr: это ошибка, даже если JSON отсутствует. Не трактуй отсутствие структурированного ответа как успех.

`CANONICAL_SOURCES_REQUIRED` закрывает новый вопрос и dry-run без изменения ответов или кандидата. Следующее действие `sync-canonical-sources`; при отсутствующей конфигурации сначала нужна `configure`. `CANONICAL_CONFIG_REQUIRED` означает отсутствие конфигурации при sync, `CANONICAL_CONFIG_CORRUPT` её повреждение. `CANONICAL_SYNC_PAYLOAD_INVALID` означает неверный или неполный ответ источников, `CANONICAL_SYNC_STORAGE_FAILED` ошибку общего кэша, `CANONICAL_BINDING_STORAGE_FAILED` ошибку сохранения привязки. Во всех случаях проверь JSON и ненулевой код завершения; отсутствие traceback не означает успех.

Повреждённую конфигурацию восстанови через `configure` с корректными настройками пользователя, затем повтори синхронизацию выбранной сессии. Сохранённые ответы остаются на месте. Данные повреждённого конфига не переносятся; при исправном конфиге неизменённые источники сохраняют кэш.

При неверных данных сверяй конкретный вызов с этим файлом. Не подбирай синтаксис пробными командами и не показывай пользователю служебный журнал. При нарушении доступа используй штатное разрешение на доступ. При дефекте установки остановись с точной причиной. Для `SESSION_STORE_TEMPORARY_FAILURE` runtime уже выполнил одну начальную запись и до трёх повторов; не добавляй ещё один цикл. Существующее состояние не переписывай вручную и не перезапускай интервью автоматически.

Код проекта пользователя можно читать для понимания текущего поведения. Исходники и каталоги самого PRD Flow не используются как справочник команд во время продуктового сеанса. Все такие команды перечислены здесь; при расхождении с установленной реализацией это дефект контракта, который нужно сообщить, а не обходить.
