from __future__ import annotations

import json
import re
from pathlib import Path

from prd_flow.contracts import MetricDefinition, MetricState, ReviewFinding
from prd_flow.redaction import hash_prd_text

HEADING_RE = re.compile(r"^(#{1,6})\s+(?P<title>.+?)\s*$")
OPTIONAL_SECTION_RE = re.compile(r"^<!--\s*optional-section:\s*(?P<title>.+?)\s*-->$")
PLACEHOLDER_RE = re.compile(r"<[^>]+>")
PRODUCT_AREA_RE = re.compile(r"(?im)^-\s*`?product_area`?:\s*(?P<value>.+?)\s*$")
STATUS_RE = re.compile(r"(?im)^-\s*`?status`?:\s*(?P<value>.+?)\s*$")
METRIC_RE = re.compile(r"(?im)^-\s*`?primary_metric`?:\s*(?P<value>.+?)\s*$")
TABLE_ROW_RE = re.compile(r"^\|.*\|\s*$")
SECTION_VALUE_RE = re.compile(r"^-\s*`?(?P<key>[^`:]+?)`?:\s*(?P<value>.+?)\s*$")

BUILTIN_TEMPLATE_PATH = Path(__file__).resolve().parents[2] / "assets" / "prd-template.md"


def load_builtin_template() -> str:
    return BUILTIN_TEMPLATE_PATH.read_text(encoding="utf-8")


def template_contract_hash(template_text: str) -> str:
    contract = derive_template_contract(template_text)
    return hash_prd_text(json.dumps(contract, ensure_ascii=False, sort_keys=True))


def derive_template_contract(template_text: str) -> dict:
    headings: list[dict[str, object]] = []
    tables: list[dict[str, object]] = []
    canonical_fields: list[str] = []
    subsection_map: dict[str, list[str]] = {}
    optional_sections: list[str] = []
    current_level2: str | None = None
    current_table: list[str] = []
    for raw_line in template_text.replace("\r\n", "\n").replace("\r", "\n").splitlines():
        line = raw_line.rstrip()
        optional_match = OPTIONAL_SECTION_RE.match(line.strip())
        if optional_match:
            optional_sections.append(optional_match.group("title").strip())
            continue
        match = HEADING_RE.match(line.strip())
        if match:
            headings.append(
                {
                    "level": len(match.group(1)),
                    "title": match.group("title").strip(),
                }
            )
            heading_level = len(match.group(1))
            heading_title = match.group("title").strip()
            if current_table:
                tables.append(
                    {
                        "rows": current_table,
                        "columns": [
                            cell.strip() for cell in current_table[0].strip("|").split("|")
                        ],
                    }
                )
                current_table = []
            if heading_level == 2:
                current_level2 = heading_title
                subsection_map.setdefault(heading_title, [])
            elif heading_level == 3 and current_level2 is not None:
                subsection_map.setdefault(current_level2, []).append(heading_title)
            continue
        table_match = TABLE_ROW_RE.match(line.strip())
        if table_match:
            current_table.append(line.strip())
            continue
        if current_table:
            tables.append(
                {
                    "rows": current_table,
                    "columns": [cell.strip() for cell in current_table[0].strip("|").split("|")],
                }
            )
            current_table = []
        section_match = SECTION_VALUE_RE.match(line.strip())
        if section_match:
            canonical_fields.append(section_match.group("key").strip())
    if current_table:
        tables.append(
            {
                "rows": current_table,
                "columns": [cell.strip() for cell in current_table[0].strip("|").split("|")],
            }
        )
    return {
        "headings": headings,
        "top_level_headings": [
            item["title"]
            for item in headings
            if isinstance(item, dict) and int(item.get("level", 0)) == 2
        ],
        "optional_sections": optional_sections,
        "subheadings": subsection_map,
        "tables": tables,
        "canonical_fields": canonical_fields,
    }


def run_template_check(
    prd_text: str,
    *,
    metric: MetricDefinition | None,
    product_area_confirmed: bool,
    template_text: str | None = None,
    required_headings: tuple[str, ...] | None = None,
) -> tuple[bool, list[ReviewFinding]]:
    template_text = template_text or load_builtin_template()
    contract = derive_template_contract(template_text)
    findings: list[ReviewFinding] = []

    prd_lines = _normalized_lines(prd_text)
    template_headings = [*contract["top_level_headings"]]
    optional_headings = set(contract["optional_sections"])
    if required_headings is not None:
        template_headings = list(required_headings)
    _validate_heading_order(prd_lines, template_headings, optional_headings, findings)
    _validate_subheading_order(prd_lines, contract["subheadings"], findings)
    _validate_unknown_top_level_sections(prd_lines, template_headings, optional_headings, findings)
    _validate_placeholders(prd_lines, findings)
    _validate_metadata(
        prd_text,
        metric,
        product_area_confirmed,
        contract["canonical_fields"],
        findings,
    )
    _validate_tables(prd_lines, contract["tables"], findings)

    return (not findings), findings


def _normalized_lines(text: str) -> list[str]:
    return text.replace("\r\n", "\n").replace("\r", "\n").splitlines()


def _validate_heading_order(
    prd_lines: list[str],
    template_headings: list[str],
    optional_headings: set[str],
    findings: list[ReviewFinding],
) -> None:
    prd_headings = [
        match.group("title").strip()
        for line in prd_lines
        if (match := HEADING_RE.match(line.strip())) and len(match.group(1)) == 2
    ]
    expected = list(template_headings)
    for heading in expected:
        if heading in optional_headings:
            continue
        if heading not in prd_headings:
            findings.append(
                ReviewFinding(
                    id=f"missing-{heading.lower().replace(' ', '-')}",
                    location="document",
                    practical_risk=f"Missing required section {heading}",
                )
            )
    expected_index = {heading: index for index, heading in enumerate(expected)}
    last_index = -1
    for heading in prd_headings:
        if heading not in expected_index:
            continue
        current_index = expected_index[heading]
        if current_index < last_index:
            findings.append(
                ReviewFinding(
                    id=f"wrong-order-{heading.lower().replace(' ', '-')}",
                    location="document",
                    practical_risk=f"Section {heading} appears out of order",
                )
            )
            break
        last_index = current_index


def _validate_unknown_top_level_sections(
    prd_lines: list[str],
    template_headings: list[str],
    optional_headings: set[str],
    findings: list[ReviewFinding],
) -> None:
    allowed = set(template_headings) | optional_headings
    for line in prd_lines:
        match = HEADING_RE.match(line.strip())
        if not match or len(match.group(1)) != 2:
            continue
        title = match.group("title").strip()
        if title not in allowed:
            findings.append(
                ReviewFinding(
                    id=f"unknown-section-{title.lower().replace(' ', '-')}",
                    location="document",
                    practical_risk=f"Unknown top-level section {title}",
                )
            )


def _validate_placeholders(prd_lines: list[str], findings: list[ReviewFinding]) -> None:
    for line in prd_lines:
        if (
            PLACEHOLDER_RE.search(line)
            or "TODO" in line
            or "Сформулируйте" in line
            or "Опишите" in line
        ):
            findings.append(
                ReviewFinding(
                    id="placeholder-present",
                    location="document",
                    practical_risk="Template instructions or placeholders remain in the PRD",
                )
            )
            return


def _validate_metadata(
    prd_text: str,
    metric: MetricDefinition | None,
    product_area_confirmed: bool,
    canonical_fields: list[str],
    findings: list[ReviewFinding],
) -> None:
    fields = _metadata_fields(prd_text)
    for field in canonical_fields:
        value = fields.get(field)
        if value is None:
            findings.append(
                ReviewFinding(
                    id=f"missing-{field}",
                    location="document",
                    practical_risk=f"Missing {field} field",
                )
            )
            continue
        if not value.strip() or value.strip().startswith("<"):
            findings.append(
                ReviewFinding(
                    id=f"placeholder-{field}",
                    location="document",
                    practical_risk=f"{field} is still a placeholder",
                )
            )
    product_area_value = fields.get("product_area")
    if product_area_value is None:
        findings.append(
            ReviewFinding(
                id="missing-product-area",
                location="document",
                practical_risk="Missing product_area field",
            )
        )
    elif not product_area_value.strip() or product_area_value.strip().startswith("<"):
        findings.append(
            ReviewFinding(
                id="placeholder-product-area",
                location="document",
                practical_risk="product_area is still a placeholder",
            )
        )

    metric_match = METRIC_RE.search(prd_text)
    if metric is None:
        findings.append(
            ReviewFinding(
                id="missing-metric",
                location="metrics",
                practical_risk="Missing primary metric definition",
            )
        )
    elif metric.state is not MetricState.PROPOSED and metric.state is not MetricState.CONFIRMED:
        findings.append(
            ReviewFinding(
                id="invalid-metric-state",
                location="metrics",
                practical_risk="Metric state is invalid",
            )
        )
    elif metric.state is MetricState.PROPOSED and metric_match is None:
        findings.append(
            ReviewFinding(
                id="metric-not-declared",
                location="metrics",
                practical_risk="Primary metric is not declared in the PRD body",
            )
        )

    status_match = STATUS_RE.search(prd_text)
    if status_match is not None:
        value = status_match.group("value").strip()
        if not value or value.startswith("<"):
            findings.append(
                ReviewFinding(
                    id="placeholder-status",
                    location="document",
                    practical_risk="status is still a placeholder",
                )
            )
        elif value not in {"review", "approved"}:
            findings.append(
                ReviewFinding(
                    id="invalid-status",
                    location="document",
                    practical_risk="status is not a valid PRD state",
                )
            )


def _metadata_fields(prd_text: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    for line in _normalized_lines(prd_text):
        match = SECTION_VALUE_RE.match(line.strip())
        if match:
            fields[match.group("key").strip()] = match.group("value").strip()
    return fields


def _validate_tables(
    prd_lines: list[str],
    template_tables: list[dict[str, object]],
    findings: list[ReviewFinding],
) -> None:
    if not template_tables:
        return
    prd_tables: list[list[list[str]]] = []
    current: list[list[str]] = []
    for line in prd_lines:
        if TABLE_ROW_RE.match(line.strip()):
            current.append([cell.strip() for cell in line.strip().strip("|").split("|")])
            continue
        if current:
            prd_tables.append(current)
            current = []
    if current:
        prd_tables.append(current)
    if len(prd_tables) < len(template_tables):
        findings.append(
            ReviewFinding(
                id="missing-table",
                location="document",
                practical_risk="Template table structure is missing from the PRD",
            )
        )
        return
    for template_table, prd_table in zip(template_tables, prd_tables, strict=False):
        expected_columns = template_table["columns"]
        if not isinstance(expected_columns, list):
            continue
        if prd_table and prd_table[0] != expected_columns:
            findings.append(
                ReviewFinding(
                    id="table-columns-mismatch",
                    location="document",
                    practical_risk="Template table columns do not match the active template",
                )
            )
            break


def _validate_subheading_order(
    prd_lines: list[str],
    template_subheadings: dict[str, list[str]],
    findings: list[ReviewFinding],
) -> None:
    current_top: str | None = None
    seen: dict[str, list[str]] = {}
    for line in prd_lines:
        match = HEADING_RE.match(line.strip())
        if not match:
            continue
        level = len(match.group(1))
        title = match.group("title").strip()
        if level == 2:
            current_top = title
            seen.setdefault(title, [])
            continue
        if level != 3 or current_top is None:
            continue
        seen.setdefault(current_top, []).append(title)
    for parent, expected_children in template_subheadings.items():
        actual = seen.get(parent, [])
        for child in expected_children:
            if child not in actual:
                findings.append(
                    ReviewFinding(
                        id=(
                            f"missing-subsection-{parent.lower().replace(' ', '-')}-"
                            f"{child.lower().replace(' ', '-')}"
                        ),
                        location="document",
                        practical_risk=f"Missing subsection {child} under {parent}",
                    )
                )
                continue
        expected_index = {child: index for index, child in enumerate(expected_children)}
        last_index = -1
        for child in actual:
            if child not in expected_index:
                continue
            current_index = expected_index[child]
            if current_index < last_index:
                findings.append(
                    ReviewFinding(
                        id=f"wrong-order-subsection-{parent.lower().replace(' ', '-')}",
                        location="document",
                        practical_risk=f"Subsections under {parent} appear out of order",
                    )
                )
                break
            last_index = current_index
