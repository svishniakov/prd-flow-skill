from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from prd_flow.contracts import (
    DocumentBasis,
    OpenQuestion,
    ProductBoundaryRegister,
    ProductReviewBasis,
    ReviewFinding,
    ReviewKind,
    RoleName,
    RoleResult,
    RoleVerdict,
    SourceName,
)
from prd_flow.redaction import hash_prd_text
from prd_flow.role_runtime import (
    ROLE_PROFILES,
    LauncherResponse,
    RoleTaskPacket,
    SequentialReviewInput,
    build_launch_record,
    build_role_packet,
    language_findings,
    normalize_sequential_review,
    validate_ai_slops_scope,
    validate_devils_advocate_closure,
)


def _document_basis() -> DocumentBasis:
    return DocumentBasis(
        document_revision=1,
        document_hash="sha256:" + "a" * 64,
        source_versions={
            SourceName.PRD_TEMPLATE: "template-1",
            SourceName.PRODUCT_AREAS: "areas-1",
            SourceName.METRIC_TREE: "metrics-1",
        },
    )


def _product_basis() -> ProductReviewBasis:
    return ProductReviewBasis(document=_document_basis(), boundary_version=1)


@pytest.mark.ac("AC-AGENT-01")
@pytest.mark.ac("AC-AGENT-02")
@pytest.mark.parametrize("role", list(ROLE_PROFILES))
def test_launch_record_uses_role_profile_and_fork_context_false(role) -> None:
    response = LauncherResponse(
        launch_status="accepted",
        agent_id="agent-1",
        accepted_model=ROLE_PROFILES[role].model,
        accepted_reasoning_effort=ROLE_PROFILES[role].reasoning_effort,
        accepted_fork_context=False,
    )

    record = build_launch_record(
        role=role,
        basis=_document_basis(),
        launcher_response=response,
    )

    assert record.requested_fork_context is False
    assert record.requested_model == "gpt-6-astra"
    assert record.requested_reasoning_effort == ROLE_PROFILES[role].reasoning_effort
    assert "not proof of actual model" in record.note


@pytest.mark.ac("AC-AGENT-02")
@pytest.mark.parametrize("role", list(ROLE_PROFILES))
@pytest.mark.parametrize(
    "mismatch",
    [
        {"accepted_model": "gpt-5.6-sol"},
        {"accepted_reasoning_effort": "low"},
        {"accepted_fork_context": True},
    ],
)
def test_launcher_mismatch_blocks_instead_of_silent_replacement(role, mismatch) -> None:
    with pytest.raises(ValueError):
        build_launch_record(
            role=role,
            basis=_product_basis(),
            launcher_response=LauncherResponse(
                launch_status="accepted",
                agent_id="agent-1",
                **mismatch,
            ),
        )


@pytest.mark.ac("AC-AGENT-02")
@pytest.mark.ac("AC-AGENT-01")
def test_unknown_launcher_fields_and_status_are_rejected() -> None:
    with pytest.raises(ValidationError):
        LauncherResponse.model_validate({"launch_status": "accepted", "agent_id": "a", "tools": []})
    with pytest.raises(ValidationError):
        LauncherResponse.model_validate({"launch_status": "unknown", "agent_id": "a"})


@pytest.mark.ac("AC-AGENT-03")
@pytest.mark.ac("AC-AGENT-06")
def test_role_packet_rejects_private_config_and_full_chat() -> None:
    with pytest.raises(ValidationError):
        RoleTaskPacket.model_validate(
            {
                "role": RoleName.AI_SLOPS_HUNTER,
                "goal": "check",
                "language": "ru",
                "prd_text": "# PRD",
                "prd_hash": "sha256:" + "a" * 64,
                "transmitted_prd_hash": "sha256:" + "a" * 64,
                "original_prd_hash": "sha256:" + "a" * 64,
                "basis": _document_basis().model_dump(mode="json"),
                "boundary_register": {"original_request": "Need PRD"},
                "boundary_register_hash": "sha256:" + "b" * 64,
                "stop_condition": "stop",
                "full_chat": "private",
            }
        )


@pytest.mark.ac("AC-AGENT-03")
@pytest.mark.ac("AC-AGENT-06")
@pytest.mark.parametrize("language", ["ru", "en", "ar"])
def test_role_packet_contains_minimal_context_and_no_mcp_access(language) -> None:
    packet = build_role_packet(
        role=RoleName.DEVILS_ADVOCATE_PM,
        goal="review",
        language=language,
        prd_text="# PRD",
        basis=_product_basis(),
        boundary_register=ProductBoundaryRegister(original_request="Need PRD"),
        confirmed_decisions=["single PRD"],
    )

    dumped = packet.model_dump()
    assert "private_config" not in dumped
    assert "full_chat" not in dumped
    assert "MCP" in packet.instruction_boundary
    assert packet.basis == _product_basis()
    assert packet.language == language


@pytest.mark.parametrize(
    "role,effort",
    [
        (RoleName.DEVILS_ADVOCATE_PM, "xhigh"),
        (RoleName.AI_SLOPS_HUNTER, "medium"),
        (RoleName.CHIEF_ARCHITECT, "xhigh"),
    ],
)
def test_astra_profiles_match_role_files_and_specification(role, effort):
    profile = ROLE_PROFILES[role]
    assert (profile.model, profile.reasoning_effort) == ("gpt-6-astra", effort)
    text = Path(f"agents/{role.value}.md").read_text(encoding="utf-8")
    metadata = yaml.safe_load(text.split("---", 2)[1])
    _assert_profile_copy(profile, metadata)
    specification = Path("docs/design/prd-flow-v2.md").read_text(encoding="utf-8")
    title = text.split("\n# ", 1)[1].splitlines()[0]
    assert f"| {title} | `gpt-6-astra` | `{effort}` |" in specification


def _assert_profile_copy(profile, metadata):
    assert metadata["name"] == profile.role.value
    assert metadata["model"] == profile.model
    assert metadata["reasoning_effort"] == profile.reasoning_effort


@pytest.mark.parametrize(
    "field,value",
    [
        ("model", "gpt-5.6-sol"),
        ("reasoning_effort", "low"),
    ],
)
@pytest.mark.parametrize("role", list(ROLE_PROFILES))
def test_profile_coherence_detects_a_divergent_copy(role, field, value):
    profile = ROLE_PROFILES[role]
    metadata = {
        "name": role.value,
        "model": profile.model,
        "reasoning_effort": profile.reasoning_effort,
        field: value,
    }
    with pytest.raises(AssertionError):
        _assert_profile_copy(profile, metadata)


def test_role_packet_redacts_corporate_urls_and_tracks_hashes() -> None:
    original = "# PRD\nSee https://corp.example/internal and keep the product text.\n"
    packet = build_role_packet(
        role=RoleName.AI_SLOPS_HUNTER,
        goal="review",
        language="ru",
        prd_text=original,
        basis=_document_basis(),
        boundary_register=ProductBoundaryRegister(original_request="Need PRD"),
        open_questions=[OpenQuestion(id="q1", question="What is the target?", impact="scope")],
    )

    assert "https://corp.example" not in packet.prd_text
    assert "opaque-ref-1" in packet.prd_text
    assert packet.prd_hash == hash_prd_text(original)
    assert packet.original_prd_hash == hash_prd_text(original)
    assert packet.transmitted_prd_hash == hash_prd_text(packet.prd_text)
    assert packet.open_questions[0].id == "q1"


def test_role_packet_rejects_tampered_hashes() -> None:
    packet = build_role_packet(
        role=RoleName.AI_SLOPS_HUNTER,
        goal="review",
        language="ru",
        prd_text="# PRD\nText.\n",
        basis=_document_basis(),
        boundary_register=ProductBoundaryRegister(original_request="Need PRD"),
    )

    with pytest.raises(ValidationError):
        RoleTaskPacket.model_validate(
            {
                **packet.model_dump(mode="json"),
                "prd_hash": "sha256:" + "0" * 64,
            }
        )


@pytest.mark.ac("AC-FLOW-01")
def test_full_devils_advocate_review_is_limited_to_five_findings() -> None:
    findings = [
        ReviewFinding(id=f"F{i}", location="scope", practical_risk="risk")
        for i in range(6)
    ]
    with pytest.raises(ValidationError):
        RoleResult(
            role=RoleName.DEVILS_ADVOCATE_PM,
            basis=_product_basis(),
            launch_id="da-1",
            verdict=RoleVerdict.FAIL,
            review_kind=ReviewKind.FULL,
            findings=findings,
        )


@pytest.mark.ac("AC-FLOW-01")
def test_closure_review_rejects_unrelated_new_findings() -> None:
    initial = [ReviewFinding(id="F1", location="scope", practical_risk="risk")]

    with pytest.raises(ValueError):
        validate_devils_advocate_closure(
            initial,
            [ReviewFinding(id="F2", location="scope", practical_risk="risk")],
        )


@pytest.mark.ac("AC-FLOW-03")
def test_sequential_review_normalizes_result_and_technical_skips() -> None:
    assert normalize_sequential_review(SequentialReviewInput(summary="ok")).status.value == "pass"
    unavailable = normalize_sequential_review(SequentialReviewInput(available=False))
    assert unavailable.status.value == "skipped-unavailable"
    assert unavailable.summary == "Дополнительная логическая проверка недоступна"
    assert normalize_sequential_review(SequentialReviewInput(timeout=True)).status.value == (
        "skipped-technical-error"
    )
    assert normalize_sequential_review(SequentialReviewInput()).status.value == (
        "skipped-technical-error"
    )


@pytest.mark.ac("AC-LANG-01")
@pytest.mark.ac("AC-LANG-02")
@pytest.mark.ac("AC-LANG-03")
def test_language_findings_keep_identifiers_and_skip_anglicism_rule_for_english() -> None:
    russian = "Нужно имплементировать новый флоу.\n`product_area`: cashier\n"
    english = "Implement checkout flow.\n`product_area`: cashier\n"

    assert language_findings(russian, language="ru")
    assert language_findings(english, language="en") == []


@pytest.mark.ac("AC-LANG-04")
def test_ai_slops_hunter_cannot_propose_product_scope_changes() -> None:
    with pytest.raises(ValueError):
        validate_ai_slops_scope(["Добавить метрику конверсии и изменить границы"])


@pytest.mark.ac("AC-AGENT-05")
def test_role_output_cannot_carry_full_prd_replacement_fields() -> None:
    with pytest.raises(ValidationError):
        RoleResult.model_validate(
            {
                "role": "ai-slops-hunter",
                "basis": _document_basis().model_dump(mode="json"),
                "launch_id": "lang-1",
                "verdict": "pass",
                "prd_markdown": "# PRD",
            }
        )


@pytest.mark.ac("AC-AGENT-02")
def test_runtime_profiles_keep_only_three_checking_roles() -> None:
    assert set(ROLE_PROFILES) == {
        RoleName.DEVILS_ADVOCATE_PM,
        RoleName.AI_SLOPS_HUNTER,
        RoleName.CHIEF_ARCHITECT,
    }
