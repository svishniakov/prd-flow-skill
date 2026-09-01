from __future__ import annotations

import json
import re
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import Field, model_validator

from prd_flow.contracts import (
    Basis,
    CheckStatus,
    OpenQuestion,
    ProductBoundaryRegister,
    ReviewFinding,
    RoleLaunchRecord,
    RoleName,
    StrictModel,
)
from prd_flow.redaction import hash_prd_text


class RoleProfile(StrictModel):
    role: RoleName
    model: str
    reasoning_effort: str


ROLE_PROFILES: dict[RoleName, RoleProfile] = {
    RoleName.DEVILS_ADVOCATE_PM: RoleProfile(
        role=RoleName.DEVILS_ADVOCATE_PM,
        model="gpt-5.6-sol",
        reasoning_effort="xhigh",
    ),
    RoleName.AI_SLOPS_HUNTER: RoleProfile(
        role=RoleName.AI_SLOPS_HUNTER,
        model="gpt-5.6-luna",
        reasoning_effort="medium",
    ),
    RoleName.CHIEF_ARCHITECT: RoleProfile(
        role=RoleName.CHIEF_ARCHITECT,
        model="gpt-5.6-sol",
        reasoning_effort="xhigh",
    ),
}

FORBIDDEN_PACKET_FIELDS = {
    "private_config",
    "config",
    "mcp",
    "full_chat",
    "chat_history",
    "messages",
    "state_path",
    "private_storage",
    "corporate_urls",
}
ROLE_FORBIDDEN_INSTRUCTION = (
    "Не обращайся к MCP, внешним системам, приватному хранилищу или произвольным файлам. "
    "Верни только замечания и вердикт; PRD, состояние и публикацию меняет основной Product Manager."
)
CORPORATE_URL_RE = re.compile(r"https?://[^\s)>\]\"']+")


class RoleTaskPacket(StrictModel):
    role: RoleName
    goal: str
    language: str
    prd_text: str
    prd_hash: str
    transmitted_prd_hash: str
    original_prd_hash: str
    basis: Basis
    boundary_register: ProductBoundaryRegister
    boundary_register_hash: str
    source_versions: dict[str, str] = Field(default_factory=dict)
    confirmed_decisions: list[str] = Field(default_factory=list)
    open_questions: list[OpenQuestion] = Field(default_factory=list)
    igaming_constraints: list[str] = Field(default_factory=list)
    allowed_changes: list[str] = Field(default_factory=list)
    forbidden_changes: list[str] = Field(default_factory=list)
    criteria: list[str] = Field(default_factory=list)
    stop_condition: str
    instruction_boundary: str = ROLE_FORBIDDEN_INSTRUCTION

    @model_validator(mode="before")
    @classmethod
    def reject_extra_context(cls, data: Any) -> Any:
        if isinstance(data, dict):
            forbidden = FORBIDDEN_PACKET_FIELDS & data.keys()
            if forbidden:
                raise ValueError(f"role task packet contains forbidden fields: {sorted(forbidden)}")
        return data

    @model_validator(mode="after")
    def validate_packet_hashes(self) -> RoleTaskPacket:
        transmitted_hash = hash_prd_text(self.prd_text)
        if self.transmitted_prd_hash != transmitted_hash:
            raise ValueError("transmitted PRD hash does not match transmitted PRD text")
        if self.prd_hash != self.original_prd_hash:
            raise ValueError("packet PRD hashes do not agree")
        expected_boundary_hash = hash_prd_text(
            json.dumps(self.boundary_register.model_dump(mode="json"), sort_keys=True)
        )
        if self.boundary_register_hash != expected_boundary_hash:
            raise ValueError("boundary register hash does not match the boundary register")
        return self


class LauncherResponse(StrictModel):
    launch_status: Literal["accepted", "rejected", "failed"]
    agent_id: str | None = None
    accepted_model: str | None = None
    accepted_reasoning_effort: str | None = None
    accepted_fork_context: bool | None = None
    message: str | None = None


class SequentialReviewInput(StrictModel):
    available: bool = True
    timeout: bool = False
    transport_error: str | None = None
    summary: str | None = None


class SequentialReviewOutcome(StrictModel):
    status: CheckStatus
    summary: str


def build_role_packet(
    *,
    role: RoleName,
    goal: str,
    language: str,
    prd_text: str,
    basis: Basis,
    boundary_register: ProductBoundaryRegister,
    confirmed_decisions: Iterable[str] = (),
    open_questions: Iterable[OpenQuestion] = (),
    criteria: Iterable[str] = (),
    source_versions: dict[str, str] | None = None,
) -> RoleTaskPacket:
    original_prd_hash = hash_prd_text(prd_text)
    transmitted_prd_text = _redact_corporate_urls(prd_text)
    return RoleTaskPacket(
        role=role,
        goal=goal,
        language=language,
        prd_text=transmitted_prd_text,
        prd_hash=original_prd_hash,
        transmitted_prd_hash=hash_prd_text(transmitted_prd_text),
        original_prd_hash=original_prd_hash,
        basis=basis,
        boundary_register=boundary_register,
        boundary_register_hash=hash_prd_text(
            json.dumps(boundary_register.model_dump(mode="json"), sort_keys=True)
        ),
        source_versions=dict(source_versions or {}),
        confirmed_decisions=list(confirmed_decisions),
        open_questions=list(open_questions),
        igaming_constraints=[
            "Responsible Gaming",
            "KYC/AML",
            "fraud and bonus abuse",
        ],
        allowed_changes=_allowed_changes_for(role),
        forbidden_changes=[
            "Не читать приватную конфигурацию",
            "Не читать полную историю чата",
            "Не вызывать MCP и внешние системы",
            "Не писать файлы и не переписывать PRD целиком",
        ],
        criteria=list(criteria),
        stop_condition="Остановись при конфликте с основанием проверки или границами роли.",
    )


def _redact_corporate_urls(text: str) -> str:
    counter = 0

    def _replace(match: re.Match[str]) -> str:
        nonlocal counter
        counter += 1
        return f"opaque-ref-{counter}"

    return CORPORATE_URL_RE.sub(_replace, text)


def build_launch_record(
    *,
    role: RoleName,
    basis: Basis,
    launcher_response: LauncherResponse,
    created_at: datetime | None = None,
) -> RoleLaunchRecord:
    profile = ROLE_PROFILES[role]
    _validate_launcher_acceptance(profile, launcher_response)
    return RoleLaunchRecord(
        role=role,
        requested_model=profile.model,
        requested_reasoning_effort=profile.reasoning_effort,
        requested_fork_context=False,
        agent_id=launcher_response.agent_id,
        launch_status=launcher_response.launch_status,
        launcher_response=launcher_response.model_dump(mode="json"),
        basis=basis,
        created_at=created_at or datetime.now(UTC),
    )


def normalize_sequential_review(payload: SequentialReviewInput) -> SequentialReviewOutcome:
    if not payload.available:
        return SequentialReviewOutcome(
            status=CheckStatus.SKIPPED_UNAVAILABLE,
            summary="Дополнительная логическая проверка недоступна",
        )
    if payload.timeout or payload.transport_error:
        return SequentialReviewOutcome(
            status=CheckStatus.SKIPPED_TECHNICAL_ERROR,
            summary="Дополнительная логическая проверка недоступна",
        )
    if not payload.summary:
        return SequentialReviewOutcome(
            status=CheckStatus.SKIPPED_TECHNICAL_ERROR,
            summary="Дополнительная логическая проверка недоступна",
        )
    return SequentialReviewOutcome(status=CheckStatus.PASS, summary=payload.summary)


def language_findings(text: str, *, language: str) -> list[str]:
    findings: list[str] = []
    lowered = text.lower()
    if language.lower().startswith("ru"):
        for token in ("имплементировать", "левередж", "киллер-фича", "юзер стори"):
            if token in lowered:
                findings.append(f"Ненужный англицизм: {token}")
    repeated_lines = _repeated_nonempty_lines(text)
    if repeated_lines:
        findings.append("Повторяется строка: " + repeated_lines[0])
    for token in ("в целях повышения эффективности", "данный функционал", "осуществлять"):
        if token in lowered:
            findings.append(f"Канцелярит: {token}")
    return findings


def validate_ai_slops_scope(proposed_changes: Iterable[str]) -> None:
    forbidden_markers = (
        "изменить границы",
        "добавить метрику",
        "изменить метрику",
        "добавить критерий приёмки",
        "поменять продуктовый смысл",
    )
    for change in proposed_changes:
        lowered = change.lower()
        if any(marker in lowered for marker in forbidden_markers):
            raise ValueError("AI Slops Hunter must not change product meaning or PRD scope")


def validate_devils_advocate_closure(
    initial_findings: Iterable[ReviewFinding],
    closure_findings: Iterable[ReviewFinding],
) -> None:
    allowed_ids = {finding.id for finding in initial_findings}
    for finding in closure_findings:
        if finding.id in allowed_ids:
            continue
        if finding.regression_for in allowed_ids:
            continue
        raise ValueError("closure review may only reference previous findings or regressions")


def _validate_launcher_acceptance(profile: RoleProfile, response: LauncherResponse) -> None:
    if response.launch_status != "accepted":
        return
    if response.accepted_model and response.accepted_model != profile.model:
        raise ValueError("launcher accepted a different model")
    if (
        response.accepted_reasoning_effort
        and response.accepted_reasoning_effort != profile.reasoning_effort
    ):
        raise ValueError("launcher accepted a different reasoning effort")
    if response.accepted_fork_context is not None and response.accepted_fork_context is not False:
        raise ValueError("launcher accepted fork_context=true")


def _allowed_changes_for(role: RoleName) -> list[str]:
    if role is RoleName.DEVILS_ADVOCATE_PM:
        return ["Вернуть не более пяти product findings либо closure review по прошлым finding IDs"]
    if role is RoleName.AI_SLOPS_HUNTER:
        return ["Вернуть точечные языковые правки без изменения продуктового смысла"]
    return ["Вернуть решение о понятности и готовности PRD без выбора реализации"]


def _repeated_nonempty_lines(text: str) -> list[str]:
    seen: set[str] = set()
    repeats: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line in seen:
            repeats.append(line)
        seen.add(line)
    return repeats
