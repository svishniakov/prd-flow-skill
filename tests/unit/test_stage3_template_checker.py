from __future__ import annotations

from prd_flow.contracts import MetricDefinition, MetricSource, MetricState
from prd_flow.template_checker import run_template_check


def _metric() -> MetricDefinition:
    return MetricDefinition(
        name="Deposit conversion",
        code="deposit-conversion",
        product_area="cashier",
        formulation="Conversion",
        measurement_method="ratio",
        source=MetricSource.CUSTOM,
        period="weekly",
        direction="up",
        baseline_value="0.20",
        target_kind="numeric",
        target_value="0.25",
        target_source="user",
        state=MetricState.CONFIRMED,
    )


def test_custom_template_contract_accepts_reduced_structure() -> None:
    template = (
        "# PRD: <название>\n\n"
        "## Ввод\n<описание>\n\n"
        "## Действия\n<описание>\n\n"
        "## Канонические поля\n"
        "- `product_area`: <значение>\n"
        "- `primary_metric`: <метрика>\n"
        "- `guardrail_metrics`: <метрики>\n"
        "- `metric_source`: <source>\n"
        "- `metric_target_kind`: <kind>\n"
        "- `revision_context`: <context>\n"
    )
    prd = (
        "# PRD: Deposit Safety\n\n"
        "## Ввод\nПроблема и аудитория согласованы.\n\n"
        "## Действия\nОсновной сценарий описан.\n\n"
        "## Канонические поля\n"
        "- `product_area`: cashier\n"
        "- `primary_metric`: deposit conversion\n"
        "- `guardrail_metrics`: fraud rate\n"
        "- `metric_source`: custom\n"
        "- `metric_target_kind`: numeric\n"
        "- `revision_context`: user / product\n"
    )

    passed, findings = run_template_check(
        prd,
        metric=_metric(),
        product_area_confirmed=True,
        template_text=template,
    )

    assert passed is True
    assert findings == []


def test_custom_template_detects_reordered_sections_and_table_columns() -> None:
    template = (
        "# PRD: <название>\n\n"
        "## Первый\n"
        "### Подраздел\n"
        "| Колонка A | Колонка B |\n"
        "| --- | --- |\n\n"
        "## Второй\n"
    )
    prd = (
        "# PRD: Deposit Safety\n\n"
        "## Второй\nТекст.\n\n"
        "## Первый\n"
        "### Подраздел\n"
        "| Колонка B | Колонка A |\n"
        "| --- | --- |\n"
    )

    passed, findings = run_template_check(
        prd,
        metric=_metric(),
        product_area_confirmed=True,
        template_text=template,
    )

    assert passed is False
    assert any(item.id.startswith("wrong-order-") for item in findings)
    assert any(item.id == "table-columns-mismatch" for item in findings)


def test_custom_template_rejects_placeholders() -> None:
    template = (
        "# PRD: <название>\n\n"
        "## Ввод\n<описание>\n\n"
        "## Канонические поля\n"
        "- `product_area`: <значение>\n"
        "- `primary_metric`: <метрика>\n"
        "- `guardrail_metrics`: <метрики>\n"
        "- `metric_source`: <source>\n"
        "- `metric_target_kind`: <kind>\n"
        "- `revision_context`: <context>\n"
    )
    prd = (
        "# PRD: Deposit Safety\n\n"
        "## Ввод\nTODO\n\n"
        "## Канонические поля\n"
        "- `product_area`: cashier\n"
        "- `primary_metric`: deposit conversion\n"
        "- `guardrail_metrics`: fraud rate\n"
        "- `metric_source`: custom\n"
        "- `metric_target_kind`: numeric\n"
        "- `revision_context`: user / product\n"
    )

    passed, findings = run_template_check(
        prd,
        metric=_metric(),
        product_area_confirmed=True,
        template_text=template,
    )

    assert passed is False
    assert any(item.id == "placeholder-present" for item in findings)


def test_optional_section_can_be_removed_only_by_template_rule() -> None:
    template_with_optional = (
        "# PRD: <название>\n\n"
        "<!-- optional-section: Опциональный блок -->\n"
        "## Ввод\n<описание>\n\n"
        "## Опциональный блок\n<описание>\n\n"
        "## Канонические поля\n"
        "- `product_area`: <значение>\n"
        "- `primary_metric`: <метрика>\n"
        "- `guardrail_metrics`: <метрики>\n"
        "- `metric_source`: <source>\n"
        "- `metric_target_kind`: <kind>\n"
        "- `revision_context`: <context>\n"
    )
    prd_without_optional = (
        "# PRD: Deposit Safety\n\n"
        "## Ввод\nПроблема и аудитория согласованы.\n\n"
        "## Канонические поля\n"
        "- `product_area`: cashier\n"
        "- `primary_metric`: deposit conversion\n"
        "- `guardrail_metrics`: fraud rate\n"
        "- `metric_source`: custom\n"
        "- `metric_target_kind`: numeric\n"
        "- `revision_context`: user / product\n"
    )

    passed, findings = run_template_check(
        prd_without_optional,
        metric=_metric(),
        product_area_confirmed=True,
        template_text=template_with_optional,
    )

    assert passed is True
    assert findings == []


def test_optional_section_without_template_marker_is_rejected() -> None:
    template_without_optional = (
        "# PRD: <название>\n\n"
        "## Ввод\n<описание>\n\n"
        "## Опциональный блок\n<описание>\n\n"
        "## Канонические поля\n"
        "- `product_area`: <значение>\n"
        "- `primary_metric`: <метрика>\n"
        "- `guardrail_metrics`: <метрики>\n"
        "- `metric_source`: <source>\n"
        "- `metric_target_kind`: <kind>\n"
        "- `revision_context`: <context>\n"
    )
    prd_without_optional = (
        "# PRD: Deposit Safety\n\n"
        "## Ввод\nПроблема и аудитория согласованы.\n\n"
        "## Канонические поля\n"
        "- `product_area`: cashier\n"
        "- `primary_metric`: deposit conversion\n"
        "- `guardrail_metrics`: fraud rate\n"
        "- `metric_source`: custom\n"
        "- `metric_target_kind`: numeric\n"
        "- `revision_context`: user / product\n"
    )

    passed, findings = run_template_check(
        prd_without_optional,
        metric=_metric(),
        product_area_confirmed=True,
        template_text=template_without_optional,
    )

    assert passed is False
    assert any(item.id == "missing-опциональный-блок" for item in findings)
