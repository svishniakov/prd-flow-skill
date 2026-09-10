# PRD Flow v2 workflow

Перед первой командой обязателен [runtime-contract.md](runtime-contract.md): исполняемый файл, параметры и форматы всех входных данных. Во время продуктового сеанса используется установленный Python скилла; настройка окружения, установка и синхронизация зависимостей запрещены. Код проекта пользователя разрешено читать для понимания существующего продукта.

PRD Flow работает с одним пользователем, одним PRD и одним активным основным чатом. Главный чат - Senior iGaming Product Manager.

## Входы

- `CREATE` - `$prd-flow <идея>` или `$prd-flow https://<site>.atlassian.net/browse/<KEY>`.
- `$prd-flow <ссылка или путь>` - проверить существующий PRD.
- `$prd-flow Продолжи работу над <prd-id>` - восстановить незавершённую работу.
- `$prd-flow sync canonical sources` - обновить канонические источники без проверки PRD.

Новых публичных режимов нет.

## Основной путь

1. Senior iGaming Product Manager классифицирует вход.
2. Для пустого CREATE задаётся ровно один вопрос: «С какой продуктовой задачей работаем?»
3. Если пользователь уже дал постановку или ссылку, открыватель не задаётся. Первый видимый вопрос берётся из текущего контекста и должен быть первым нерешённым продуктовым вопросом.
4. До первого CREATE-вопроса из команд runtime выполняется только `pre-check`. Он должен подтвердить runtime, schema v4, командный контракт и запись в private storage. При наличии постановки можно читать связанный код проекта для продуктового контекста.
5. Эти задержанные шаги применяются только к CREATE. REVIEW_EXISTING, RESUME и `sync canonical sources` сохраняют свой порядок работы с источниками.
6. После каждого ответа Senior iGaming Product Manager задаёт один вопрос или одно предупреждение о границе scope. Фиксированного плана вопросов, сервисной привязки и служебного журнала для пользователя нет.
7. Если `pre-check` вернул ошибку, первый вопрос не задаётся. Пользователь получает доказанную причину и действие из `runtime-contract.md`; установка или настройка окружения в продуктовом сеансе запрещены.
8. `session-create` сохраняет снимок входа, active scope и первый видимый продуктовый ход, если он уже есть. Для пустого CREATE первый ответ становится `initial_request`, а `initial_turn` не передаётся. Для CREATE с постановкой `initial_request` хранит исходный ввод, а `initial_turn` хранит первый продуктовый вопрос и ответ.
9. После успешного `session-create` вызывается `intake-status`. Следующий вопрос строится только из сохранённого state и active-only projection.
10. Потом Session Store продолжает или восстанавливает состояние, а Canonical Source Manager синхронизирует канонические источники.
11. Senior iGaming Product Manager ведёт продуктовые границы и готовит private PRD candidate для `prd-dry-run`; пользовательский `prd.md` продвигает только runtime после актуального passed dry run. Последующие допустимые editorial revisions идут через `save-prd`.
12. `check-template` читает текущий `prd.md`, активный снимок PRD Template и текущие метрики, а результат пишет в `state.json`.
13. `intake-status` возвращает control state и active-only projection. В нём нет полного опросника, служебного журнала или скрытых списков scope.
14. `prd-dry-run` создаёт первую редакцию PRD только после passed dry run и только из active-only projection.
15. AI Slops Hunter проверяет язык и не меняет продуктовый смысл.
16. Devil's Advocate PM ищет продуктовые риски и раздувание границ.
17. Sequential Thinking запускается один раз для основания проверки. Техническая недоступность не блокирует следующий этап.
18. Пользователь подтверждает полное чтение точной редакции.
19. Chief Architect возвращает `approve`, `approve-with-risks`, `reject` или `blocked`.

## Первый ход

Вопрос-открыватель задаётся только при пустом вызове, слово в слово: «С какой продуктовой задачей работаем?» Если пользователь передал описание задачи или ссылку на неё, открыватель не задаётся, а первый видимый вопрос берётся из текущего контекста. Переспрашивать то, что пользователь написал сам или что прочитано из задачи, нельзя.

Первичный маршрут строится по ходу диалога. Никакого фиксированного плана вопросов нет. `session-create` сохраняет `InputContextSnapshot`, active scope, первый видимый продуктовый вопрос и первый ответ, если он уже существует. `intake-question` и `intake-answer` работают с одним актуальным вопросом за раз. `scope-select` принимает `continue_current`, `switch` или `discard`. `prd-dry-run` либо закрывает gaps, либо продвигает кандидат в `prd.md` со статусом `review`.

Точный internal payload для `session-create`:

```json
{
  "session_id": "<stable-session-id>",
  "prd_id": "<stable-prd-id>",
  "document_ref": "<future-prd-ref>",
  "initial_request": "<original-user-request-or-empty-create-answer>",
  "source_versions": {},
  "language": "ru",
  "initial_turn": {
    "question": {
      "question_id": "q-1",
      "topic": "audience_problem_outcome",
      "decision_key": "audience-problem-outcome",
      "context": "Need audience, problem and expected outcome before PRD.",
      "decision": "Capture the first product boundary.",
      "reason": "The PRD cannot be written without this product decision.",
      "question_text": "<first-visible-product-question>",
      "changed_boundary_fields": ["audience", "problem", "expected_outcome"]
    },
    "answer": {
      "answer_id": "a-1",
      "question_id": "q-1",
      "topic": "audience_problem_outcome",
      "decision_key": "audience-problem-outcome",
      "answer_text": "<user-answer>",
      "normalized_answer": "<normalized-user-answer>",
      "changed_boundary_fields": ["audience", "problem", "expected_outcome"],
      "boundary_updates": {
        "audience": "<audience>",
        "problem": "<problem>",
        "expected_outcome": "<expected-outcome>"
      }
    },
    "boundary_updates": {
      "audience": "<audience>",
      "problem": "<problem>",
      "expected_outcome": "<expected-outcome>"
    }
  }
}
```

`session_id`, `prd_id` и `document_ref` создаются один раз до первой попытки и сохраняются на весь recovery. Потерянный ответ CLI восстанавливается повторным вызовом с тем же payload. Если runtime нашёл уже сохранённую совпадающую сессию, это успешный idempotent replay. Если identity совпадает, а содержимое другое, `SESSION_CREATE_CONFLICT` не перезаписывает state.

`changed_boundary_fields` и ключи `boundary_updates` должны быть полями `ProductBoundaryRegister`: `audience`, `problem`, `expected_outcome`, `included_scope`, `excluded_scope`, `primary_scenario`, `rules_and_branches`, `exceptions`, `scenarios`, `confirmed_decisions`, `constraints`, `forbidden_assumptions`. Для продуктового решения, у которого нет отдельного поля в регистре, используй `confirmed_decisions` или `rules_and_branches`. Не создавай новые поля под конкретный канал, сервис или фичу, например `conversation_ownership`.

Типы `boundary_updates` фиксированы. `audience`, `problem`, `expected_outcome` и `primary_scenario` принимают строку или `null`. `included_scope`, `excluded_scope`, `rules_and_branches`, `exceptions`, `scenarios`, `confirmed_decisions`, `constraints` и `forbidden_assumptions` принимают массив строк. Даже одно значение передаётся массивом.

Bootstrap recovery начинается с первичного `session-create`. При `SESSION_CREATE_PAYLOAD_INVALID` пересобери payload по контракту. При временной файловой ошибке runtime уже делает одну начальную запись и до трёх retry; поверх этого не нужен второй слепой цикл. При ошибке, требующей действия, оставайся в recovery и покажи одно действие по code. До успешной schema v4 session разрешены `pre-check`, получение разрешения на необходимый доступ и повторный `session-create`. Установка и настройка окружения не входят в восстановление. Следующий вопрос, source sync, `intake-question`, `intake-answer`, `scope-select`, `prd-dry-run`, PRD candidate, `prd.md`, task artifacts, роли и downstream-команды запрещены.

Fast-forward работает как одна явная семантическая подсказка пользователя: если он говорит, что вопрос уже закрыт или ответ уже дан, не повторяй формулировку и переходи к следующему нерешённому продукту. Если основной вопрос и одно уточнение не дают ясности, считай это ambiguity rebase, пометь широкий пункт как `replaced` и перестрой оставшиеся вопросы в более точные без parent/lineage связи.

Scope ownership check использует только три исхода: `owned_behavior`, `dependency_only`, `separate_scope`. `dependency_only` оставляет активный scope на месте; `separate_scope` останавливает интервью до `scope-select`, а `scope-select` поддерживает `continue_current`, `switch` и `discard`. После `switch` прежний scope становится `deferred`, новый опросник перестраивается, а отложенный scope не показывается пользователю.

Рантайм проверяет только ссылочную целостность и полноту записи. Одновременно открытым остаётся один вопрос. Повторный вопрос разрешён только как одно уточнение. Третий вариант того же решения отклоняется. При `separate_scope` интервью останавливается до `scope-select`.

`intake-status` возвращает control state и active-only projection. Перед следующим вопросом сверяй решение с `active_projection.input_context_snapshot.original_request`: явно заданное решение не спрашивай повторно, даже если `answer_records` пуст. Пустой `active_projection.questionnaire_items` показывает, что в проекции пока нет отвеченных пунктов, а не потерю открытого вопроса; текущий вопрос определяют `control_state.current_question_id` и `control_state.current_decision_key`. Пользователь видит только очередной продуктовый вопрос, короткое предупреждение о границе или ссылку на `prd.md`; служебные статусы, скрытые списки и ключи состояния наружу не выводятся. Состояние интервью читай оттуда, а не из памяти чата. Чат разрешён только чтобы восстановить первый ответ после bootstrap-сбоя; перед продолжением этот ответ сохраняется в state.

Перед следующим вопросом и подготовкой PRD читай `intake-status.active_projection.decisions`: актуальные значения выбранной области и источники каждого поля. Они имеют приоритет над прежними формулировками запроса и вопросов. Частичная коррекция сохраняет остальные поля; `null` и `[]` означают явную очистку. Источник значения `source_answer_id` может быть историческим: для новой коррекции используй активный `answer_id` нужного `decision_key` из `answer_records`. Полный контракт и пример: [runtime-contract.md](runtime-contract.md#актуальные-решения-в-intake-status).

## Аннулирование

Любая правка PRD меняет редакцию и хеш. После этого устаревают зависящие от правки проверки, подтверждение полного чтения, решение Chief Architect и разрешение публикации.

Изменение канонического снимка снимает `approved`, возвращает PRD в `review`, аннулирует проверки и разрешение публикации. Проверки не запускаются автоматически.

Решение по продуктовой правке идёт через `intake-answer`: старый `AnswerRecord` получает `superseded`, новый становится `active`, dry-run basis и downstream gates аннулируются, а старый PRD больше не показывается как active. Новая продуктовая редакция появляется только после свежего passed `prd-dry-run`. Редакционная правка остаётся на `save-prd`.

Correction и backtrack используют тот же маршрут. Перед `intake-answer` Product Manager читает `intake-status` и берёт старый `answer_id` из active-only projection текущего scope. Исправить можно любой ранее активный ответ в этом scope, а не только последний по времени.

Если по тому же `decision_key` уже открыт вопрос на исправление, recovery идёт через обычный supersede текущего active answer. Если новый ответ ломает более позднее решение, Product Manager создаёт отдельный вопрос для разрешения конфликта через текущий route. Уже отвеченный пункт не возвращается в `open`.

Для пользователя маршрут остаётся коротким: один вопрос или одно действие за ход. Внутренний опросник, superseded answers, отложенные scope и служебный журнал наружу не показываются. Если correction/backtrack не проходит, CLI возвращает safe structured JSON без traceback и private paths.

Downstream-команды проходят через единый active PRD gate: state должен быть schema v4, intake - завершён, dry run - passed и актуален для active scope, active answers, boundary version и PRD hash. Schema v3, отсутствующий state, повреждённый state и stale dry-run basis безопасно отклоняются.

## Публикация

Публикация разрешена только для действующего `approved` и отдельного подтверждения пользователя. Подтверждение связано с основанием проверки, хешем локального PRD, операцией и целью.

`create` передаёт пространство, необязательного родителя и заголовок. `update` полностью заменяет страницу текущим Markdown из `prd.md`. Удалённая версия не сравнивается, слияния нет, скрытого повтора нет. Пользователю показывается ссылка на `prd.md`, а не полный текст в чате.

## Ограничения сеанса

- Не подбирать команды через исходники или каталоги PRD Flow, `--help` или произвольный Python. Код проекта пользователя разрешено читать для понимания продукта.
- Не показывать пользователю внутренние команды, модели, MCP или служебные стадии.
- Не позволять sub-agent принимать продуктовые решения, писать PRD или менять состояние.
- Не продолжать интервью, PRD creation, проверки или публикацию без сохранённой schema v4 session и актуального passed dry run.
