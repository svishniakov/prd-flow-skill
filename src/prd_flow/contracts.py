from __future__ import annotations

import re
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SCHEMA_VERSION = 4


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SourceName(StrEnum):
    PRD_TEMPLATE = "prd_template"
    PRODUCT_AREAS = "product_areas"
    METRIC_TREE = "metric_tree"


class SourceAvailability(StrEnum):
    CONFIGURED = "configured"
    SKIPPED = "skipped"
    UNAVAILABLE = "unavailable"
    AVAILABLE = "available"


class PrdStatus(StrEnum):
    REVIEW = "review"
    APPROVED = "approved"


class ProcessStage(StrEnum):
    SETUP = "setup"
    PRE_CHECK = "pre-check"
    INTAKE = "intake"
    WRITING = "writing"
    TEMPLATE_CHECK = "template-check"
    LANGUAGE_REVIEW = "language-review"
    PRODUCT_REVIEW = "product-review"
    SEQUENTIAL_REVIEW = "sequential-review"
    USER_REVIEW = "user-review"
    ARCHITECTURE_REVIEW = "architecture-review"
    AWAITING_USER = "awaiting-user"
    BLOCKED = "blocked"


class IntakeStatus(StrEnum):
    IN_PROGRESS = "in_progress"
    AWAITING_SCOPE_CHOICE = "awaiting_scope_choice"
    DRY_RUN = "dry_run"
    COMPLETE = "complete"
    BLOCKED = "blocked"


class CheckStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    PASS = "pass"
    PASS_WITH_RESIDUAL_RISKS = "pass-with-residual-risks"
    FAIL = "fail"
    STALE = "stale"
    SKIPPED_UNAVAILABLE = "skipped-unavailable"
    SKIPPED_TECHNICAL_ERROR = "skipped-technical-error"


class RoleName(StrEnum):
    DEVILS_ADVOCATE_PM = "devils-advocate-pm"
    AI_SLOPS_HUNTER = "ai-slops-hunter"
    CHIEF_ARCHITECT = "chief-architect"


class NextAction(StrEnum):
    ASK_USER = "ask-user"
    SYNC_CANONICAL_SOURCES = "sync-canonical-sources"
    RUN_PRD_DRY_RUN = "run-prd-dry-run"
    SAVE_REVISION = "save-revision"
    RUN_TEMPLATE_CHECK = "run-template-check"
    RUN_LANGUAGE_REVIEW = "run-language-review"
    RUN_PRODUCT_REVIEW = "run-product-review"
    RUN_SEQUENTIAL_REVIEW = "run-sequential-review"
    SHOW_DOCUMENT = "show-document"
    RUN_ARCHITECTURE_REVIEW = "run-architecture-review"
    WAIT_USER = "wait-user"
    COMPLETE = "complete"


class ReviewKind(StrEnum):
    FULL = "full"
    CLOSURE = "closure"
    EXTRA = "extra"


class ChangeKind(StrEnum):
    EDITORIAL = "editorial"
    PRODUCT = "product"


class MetricSource(StrEnum):
    CANONICAL = "canonical"
    CUSTOM = "custom"


class MetricState(StrEnum):
    PROPOSED = "proposed"
    CONFIRMED = "confirmed"


class MetricTargetKind(StrEnum):
    NUMERIC = "numeric"
    DIRECTIONAL = "directional"
    NOT_APPLICABLE = "not-applicable"
    UNKNOWN = "unknown"


class RoleVerdict(StrEnum):
    PASS = "pass"
    PASS_WITH_RESIDUAL_RISKS = "pass-with-residual-risks"
    FAIL = "fail"
    BLOCKED = "blocked"
    APPROVE = "approve"
    APPROVE_WITH_RISKS = "approve-with-risks"
    REJECT = "reject"


class PublicationOperation(StrEnum):
    CREATE = "create"
    UPDATE = "update"


def _validate_sha256(value: str) -> str:
    if not value.startswith("sha256:") or len(value.removeprefix("sha256:")) != 64:
        raise ValueError("hash must use sha256:<64 hex chars>")
    int(value.removeprefix("sha256:"), 16)
    return value


class DocumentBasis(StrictModel):
    document_revision: int = Field(ge=1)
    document_hash: str
    source_versions: dict[SourceName, str]

    @field_validator("document_hash")
    @classmethod
    def hash_must_be_sha256(cls, value: str) -> str:
        return _validate_sha256(value)


class ProductReviewBasis(StrictModel):
    document: DocumentBasis
    boundary_version: int = Field(ge=1)


class ChiefArchitectBasis(StrictModel):
    product_review: ProductReviewBasis
    risk_decision_version: int | None = Field(default=None, ge=1)
    risk_decision_hash: str | None = None

    @field_validator("risk_decision_hash")
    @classmethod
    def validate_optional_hash(cls, value: str | None) -> str | None:
        if value is None:
            return value
        return _validate_sha256(value)

    @model_validator(mode="after")
    def require_version_and_hash_together(self) -> ChiefArchitectBasis:
        if (self.risk_decision_version is None) != (self.risk_decision_hash is None):
            raise ValueError("risk decision version and hash must be set together")
        return self


Basis = DocumentBasis | ProductReviewBasis | ChiefArchitectBasis


class CanonicalSourceConfig(StrictModel):
    name: SourceName
    url: str | None = None
    remote_version: str | None = None
    snapshot_id: str | None = None
    last_successful_sync: datetime | None = None
    availability: SourceAvailability = SourceAvailability.SKIPPED
    skipped: bool = False

    @model_validator(mode="after")
    def skipped_source_has_no_url(self) -> CanonicalSourceConfig:
        if self.skipped and self.url:
            raise ValueError("skipped canonical source must not keep a url")
        if (
            self.skipped
            and self.name is not SourceName.PRD_TEMPLATE
            and self.snapshot_id is not None
        ):
            raise ValueError("skipped catalog must not keep a snapshot")
        if (self.snapshot_id is None) != (self.remote_version is None):
            raise ValueError("snapshot and version must be set together")
        if self.snapshot_id is not None and (
            not re.fullmatch(r"[a-z0-9_-]+", self.snapshot_id)
            or not (self.remote_version or "").strip()
        ):
            raise ValueError("invalid snapshot identity")
        return self


class CanonicalSourceBinding(StrictModel):
    configured_url: str | None = None
    outcome: Literal["snapshot", "built-in", "unavailable", "skipped"]
    snapshot_id: str | None = None
    remote_version: str | None = None
    reason: str | None = None

    @model_validator(mode="after")
    def validate_binding(self) -> CanonicalSourceBinding:
        if (self.snapshot_id is None) != (self.remote_version is None):
            raise ValueError("snapshot and version must be set together")
        if self.outcome in {"snapshot", "built-in"} and not self.snapshot_id:
            raise ValueError("snapshot outcome requires a snapshot")
        if self.outcome == "skipped" and (self.snapshot_id or self.configured_url):
            raise ValueError("skipped outcome cannot have a snapshot or URL")
        if self.outcome == "unavailable" and not (self.reason or "").strip():
            raise ValueError("unavailable outcome requires a reason")
        if self.snapshot_id is not None and (
            not re.fullmatch(r"[a-z0-9_-]+", self.snapshot_id)
            or not (self.remote_version or "").strip()
        ):
            raise ValueError("invalid snapshot identity")
        return self


class McpConnectionConfig(StrictModel):
    name: Literal["atlassian", "sequential_thinking"]
    skipped: bool = False
    available: bool = False


class AppConfig(StrictModel):
    sources: dict[SourceName, CanonicalSourceConfig]
    mcp_connections: dict[Literal["atlassian", "sequential_thinking"], McpConnectionConfig]
    publication_targets: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def complete_sources(self) -> AppConfig:
        if set(self.sources) != set(SourceName):
            raise ValueError("configuration requires all canonical sources")
        if "atlassian" not in self.mcp_connections:
            raise ValueError("configuration requires the Atlassian connection")
        if any(name != source.name for name, source in self.sources.items()):
            raise ValueError("source name mismatch")
        return self


class MetricDefinition(StrictModel):
    name: str | None = None
    code: str | None = None
    product_area: str | None = None
    formulation: str
    measurement_method: str
    source: MetricSource
    period: str | None = None
    direction: Literal["up", "down", "flat", "unknown"] = "unknown"
    baseline_value: str | None = None
    target_kind: MetricTargetKind = MetricTargetKind.UNKNOWN
    target_value: str | None = None
    target_source: Literal["canonical", "user", "unknown"] = "unknown"
    state: MetricState

    @model_validator(mode="after")
    def validate_metric_targets(self) -> MetricDefinition:
        if self.target_kind is MetricTargetKind.NUMERIC and self.target_value is None:
            raise ValueError("numeric metric targets require target_value")
        return self


class ChangeClassification(StrictModel):
    kind: ChangeKind
    reason: str


class ProductBoundaryRegister(StrictModel):
    version: int = Field(default=1, ge=1)
    original_request: str
    audience: str | None = None
    problem: str | None = None
    expected_outcome: str | None = None
    included_scope: list[str] = Field(default_factory=list)
    excluded_scope: list[str] = Field(default_factory=list)
    primary_scenario: str | None = None
    rules_and_branches: list[str] = Field(default_factory=list)
    exceptions: list[str] = Field(default_factory=list)
    scenarios: list[str] = Field(default_factory=list)
    confirmed_decisions: list[str] = Field(default_factory=list)
    constraints: list[str] = Field(default_factory=list)
    forbidden_assumptions: list[str] = Field(default_factory=list)
    answer_links: dict[str, list[str]] = Field(default_factory=dict)
    answered_question_ids: list[str] = Field(default_factory=list)


class InputContextSnapshot(StrictModel):
    original_request: str
    source_ref: str | None = None
    source_kind: Literal["user", "jira"] = "user"

    @model_validator(mode="after")
    def validate_original_request(self) -> InputContextSnapshot:
        if not self.original_request.strip():
            raise ValueError("input context snapshot requires original_request")
        return self


class ProductScope(StrictModel):
    scope_id: str
    boundary_summary: str
    status: Literal["active", "deferred", "discarded"] = "active"

    @model_validator(mode="after")
    def validate_scope(self) -> ProductScope:
        if not self.scope_id.strip():
            raise ValueError("scope id is required")
        if not self.boundary_summary.strip():
            raise ValueError("scope boundary summary is required")
        return self


class QuestionnaireItem(StrictModel):
    question_id: str
    decision_key: str
    scope_id: str
    intent: str
    status: Literal["open", "answered", "not_applicable", "replaced"] = "open"
    ask_count: int = 0
    question_text: str | None = None
    answer_id: str | None = None

    @model_validator(mode="after")
    def validate_questionnaire_item(self) -> QuestionnaireItem:
        if not self.question_id.strip():
            raise ValueError("question id is required")
        if not self.decision_key.strip():
            raise ValueError("decision key is required")
        if not self.scope_id.strip():
            raise ValueError("scope id is required")
        if not self.intent.strip():
            raise ValueError("intent is required")
        if self.ask_count < 0 or self.ask_count > 2:
            raise ValueError("ask_count must be between 0 and 2")
        if self.question_text is not None and not self.question_text.strip():
            raise ValueError("question text cannot be blank")
        if self.answer_id is not None and not self.answer_id.strip():
            raise ValueError("answer id cannot be blank")
        return self


class AnswerRecord(StrictModel):
    answer_id: str
    decision_key: str
    scope_id: str
    answer_text: str
    status: Literal["active", "superseded"] = "active"
    source_turn_id: str | None = None
    question_id: str | None = None

    @model_validator(mode="after")
    def validate_answer_record(self) -> AnswerRecord:
        if not self.answer_id.strip():
            raise ValueError("answer id is required")
        if not self.decision_key.strip():
            raise ValueError("decision key is required")
        if not self.scope_id.strip():
            raise ValueError("scope id is required")
        if not self.answer_text.strip():
            raise ValueError("answer text is required")
        if self.source_turn_id is not None and not self.source_turn_id.strip():
            raise ValueError("source turn id cannot be blank")
        if self.question_id is not None and not self.question_id.strip():
            raise ValueError("question id cannot be blank")
        return self


class ScopeBoundaryDecision(StrictModel):
    scope_id: str
    decision: Literal["owned_behavior", "dependency_only", "separate_scope"]
    action: Literal["continue_current", "switch", "discard"] | None = None
    source_answer_id: str | None = None
    details: str | None = None

    @model_validator(mode="after")
    def validate_scope_boundary_decision(self) -> ScopeBoundaryDecision:
        if not self.scope_id.strip():
            raise ValueError("scope id is required")
        if self.source_answer_id is not None and not self.source_answer_id.strip():
            raise ValueError("source answer id cannot be blank")
        if self.details is not None and not self.details.strip():
            raise ValueError("decision details cannot be blank")
        return self


class DryRunResult(StrictModel):
    scope_id: str
    boundary_version: int = Field(ge=1)
    active_answer_ids: list[str] = Field(default_factory=list)
    context_hash: str
    projection_hash: str
    candidate_hash: str
    status: Literal["passed", "failed"] = "failed"
    gaps: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_dry_run_result(self) -> DryRunResult:
        if not self.scope_id.strip():
            raise ValueError("scope id is required")
        if not self.context_hash.strip():
            raise ValueError("context hash is required")
        if not self.projection_hash.strip():
            raise ValueError("projection hash is required")
        if not self.candidate_hash.strip():
            raise ValueError("candidate hash is required")
        if self.status == "failed" and not self.gaps:
            raise ValueError("failed dry run requires gaps")
        return self


class DryRunGenerationPacket(StrictModel):
    scope_id: str
    boundary_version: int = Field(ge=1)
    context_hash: str
    projection_hash: str
    candidate_hash: str
    active_answer_ids: list[str] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_dry_run_generation_packet(self) -> DryRunGenerationPacket:
        if not self.scope_id.strip():
            raise ValueError("scope id is required")
        if self.boundary_version < 1:
            raise ValueError("boundary version is required")
        if not self.context_hash.strip():
            raise ValueError("context hash is required")
        if not self.projection_hash.strip():
            raise ValueError("projection hash is required")
        if not self.candidate_hash.strip():
            raise ValueError("candidate hash is required")
        return self


class IntakeQuestionRecord(StrictModel):
    question_id: str
    topic: str
    decision_key: str
    context: str
    decision: str
    reason: str
    question_text: str
    options: list[str] = Field(default_factory=list)
    answer_text: str | None = None
    normalized_answer: str | None = None
    changed_boundary_fields: list[str] = Field(default_factory=list)
    status: Literal["pending", "answered", "superseded"] = "pending"
    asked_at: datetime | None = None
    answered_at: datetime | None = None
    answer_id: str | None = None
    superseded_by: str | None = None

    @model_validator(mode="after")
    def validate_required_text(self) -> IntakeQuestionRecord:
        if not self.context.strip():
            raise ValueError("question context is required")
        if not self.decision.strip():
            raise ValueError("question decision is required")
        if not self.reason.strip():
            raise ValueError("question reason is required")
        if not self.question_text.strip():
            raise ValueError("question text is required")
        if not self.decision_key.strip():
            raise ValueError("decision key is required")
        return self


class IntakeAnswerRecord(StrictModel):
    answer_id: str
    question_id: str
    topic: str
    decision_key: str
    answer_text: str
    normalized_answer: str | None = None
    changed_boundary_fields: list[str] = Field(default_factory=list)
    boundary_updates: dict[str, Any] = Field(default_factory=dict)
    scope_boundary_decision: ScopeBoundaryDecision | None = None
    status: Literal["pending", "answered", "superseded"] = "answered"
    answered_at: datetime | None = None
    supersedes_answer_id: str | None = None

    @model_validator(mode="after")
    def validate_answer_text(self) -> IntakeAnswerRecord:
        if not self.answer_text.strip():
            raise ValueError("answer text is required")
        if not self.decision_key.strip():
            raise ValueError("decision key is required")
        return self


class IntakeAnswerPayload(StrictModel):
    question: IntakeQuestionRecord | None = None
    answer: IntakeAnswerRecord
    boundary_updates: dict[str, Any] | None = None
    questionnaire_items: list[QuestionnaireItem] | None = None

    @model_validator(mode="before")
    @classmethod
    def support_raw_answer_payload(cls, data: Any) -> Any:
        if isinstance(data, dict) and "answer" not in data:
            return {
                "answer": data,
                "boundary_updates": data.get("boundary_updates"),
            }
        return data

    @model_validator(mode="after")
    def validate_payload_links(self) -> IntakeAnswerPayload:
        if self.question is None:
            return self
        if self.question.question_id != self.answer.question_id:
            raise ValueError("payload question and answer must share question_id")
        if self.question.topic != self.answer.topic:
            raise ValueError("payload question and answer must share topic")
        if self.question.decision_key != self.answer.decision_key:
            raise ValueError("payload question and answer must share decision_key")
        return self


class InitialTurn(StrictModel):
    question: IntakeQuestionRecord
    answer: IntakeAnswerRecord
    boundary_updates: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_turn(self) -> InitialTurn:
        if self.question.question_id != self.answer.question_id:
            raise ValueError("initial turn question and answer must share question_id")
        if self.question.decision_key != self.answer.decision_key:
            raise ValueError("initial turn question and answer must share decision_key")
        return self


class SessionCreatePayload(StrictModel):
    session_id: str
    prd_id: str
    document_ref: str
    initial_request: str
    source_versions: dict[SourceName, str] = Field(default_factory=dict)
    language: str = "ru"
    initial_turn: InitialTurn | None = None

    @field_validator("session_id", "prd_id", "document_ref", "initial_request", "language")
    @classmethod
    def required_text_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("value cannot be blank")
        return value


class RevisionContext(StrictModel):
    origin: Literal["initial", "user", "ai-slops", "devils-advocate", "chief-architect"]
    kind: Literal["editorial", "product"] | None = None
    question_id: str | None = None
    decision_key: str | None = None
    answer_ids: list[str] = Field(default_factory=list)
    input_hash: str | None = None
    output_hash: str | None = None
    applied_changes: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_revision_context(self) -> RevisionContext:
        if self.origin == "initial":
            if self.kind is not None:
                raise ValueError("initial revision must not declare a revision kind")
            if any((self.question_id, self.decision_key, self.input_hash, self.output_hash)):
                raise ValueError("initial revision must not carry user or agent edit provenance")
            if self.answer_ids or self.applied_changes:
                raise ValueError("initial revision must not carry user or agent edit provenance")
            return self
        if self.kind is None:
            raise ValueError("revision kind is required after the first revision")
        if self.kind == "product" and self.origin != "user":
            raise ValueError("product revisions require a user-origin answer")
        if (
            self.kind == "editorial"
            and self.origin == "ai-slops"
            and (not self.input_hash or not self.output_hash or not self.applied_changes)
        ):
            raise ValueError(
                "AI slops editorial revisions require input/output hashes and changes"
            )
        return self


class ReviewFinding(StrictModel):
    id: str
    location: str
    practical_risk: str
    proposed_change: str | None = None
    regression_for: str | None = None


class RoleLaunchRecord(StrictModel):
    role: RoleName
    requested_model: str
    requested_reasoning_effort: str
    requested_fork_context: Literal[False]
    agent_id: str | None = None
    launch_status: Literal["accepted", "rejected", "failed"]
    launcher_response: dict[str, Any]
    basis: Basis
    created_at: datetime
    note: str = (
        "Audit record for requested launch settings and launcher response only; "
        "not proof of actual model, reasoning effort, context isolation, or tool isolation."
    )


class RoleResult(StrictModel):
    role: RoleName
    basis: Basis
    launch_id: str
    verdict: RoleVerdict
    review_kind: ReviewKind | None = None
    findings: list[ReviewFinding] = Field(default_factory=list)
    proposed_changes: list[str] = Field(default_factory=list)
    strengths_to_preserve: list[str] = Field(default_factory=list)
    residual_risks: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_role_result_shape(self) -> RoleResult:
        if self.role is RoleName.DEVILS_ADVOCATE_PM:
            if not isinstance(self.basis, ProductReviewBasis):
                raise ValueError("Devil's Advocate requires ProductReviewBasis")
            if self.review_kind is None:
                raise ValueError("Devil's Advocate result requires review_kind")
            if self.review_kind in {ReviewKind.FULL, ReviewKind.EXTRA} and len(self.findings) > 5:
                raise ValueError("full Devil's Advocate review may return at most five findings")
        elif self.review_kind is not None:
            raise ValueError("only Devil's Advocate uses review_kind")
        if self.role is RoleName.AI_SLOPS_HUNTER and not isinstance(self.basis, DocumentBasis):
            raise ValueError("AI Slops Hunter requires DocumentBasis")
        if self.role is RoleName.CHIEF_ARCHITECT and not isinstance(
            self.basis, ChiefArchitectBasis
        ):
            raise ValueError("Chief Architect requires ChiefArchitectBasis")
        return self


class CheckRecord(StrictModel):
    status: CheckStatus = CheckStatus.PENDING
    basis: Basis | None = None
    launch_id: str | None = None
    updated_at: datetime | None = None
    prd_revision: int | None = None
    prd_hash: str | None = None
    template_snapshot_id: str | None = None
    template_hash: str | None = None
    contract_hash: str | None = None
    findings: list[ReviewFinding] = Field(default_factory=list)


class DevilsAdvocateCycle(StrictModel):
    boundary_version: int | None = Field(default=None, ge=1)
    full_review_status: CheckStatus = CheckStatus.PENDING
    full_review_basis: ProductReviewBasis | None = None
    closure_status: CheckStatus = CheckStatus.PENDING
    closure_basis: ProductReviewBasis | None = None
    extra_review_status: CheckStatus = CheckStatus.PENDING
    extra_review_basis: ProductReviewBasis | None = None
    findings: list[ReviewFinding] = Field(default_factory=list)
    residual_risks: list[str] = Field(default_factory=list)
    extra_review_used: bool = False


class UserFullReadConfirmation(StrictModel):
    basis: ProductReviewBasis
    confirmed_at: datetime


class RiskDecisionRecord(StrictModel):
    version: int = Field(ge=1)
    decision_hash: str
    decided_at: datetime

    @field_validator("decision_hash")
    @classmethod
    def risk_hash_must_be_sha256(cls, value: str) -> str:
        return _validate_sha256(value)


class PublicationTarget(StrictModel):
    opaque_ref: str
    operation: PublicationOperation
    space: str | None = None
    parent: str | None = None
    title: str | None = None
    page: str | None = None

    @model_validator(mode="after")
    def validate_operation_fields(self) -> PublicationTarget:
        if self.operation is PublicationOperation.CREATE and not (self.space and self.title):
            raise ValueError("create publication target requires space and title")
        if self.operation is PublicationOperation.UPDATE and not self.page:
            raise ValueError("update publication target requires page")
        return self


class PublicationApproval(StrictModel):
    basis: ChiefArchitectBasis
    local_prd_hash: str
    operation: PublicationOperation
    target_ref: str
    confirmed_at: datetime
    consumed: bool = False

    @field_validator("local_prd_hash")
    @classmethod
    def local_hash_must_be_sha256(cls, value: str) -> str:
        return _validate_sha256(value)


class OpenQuestion(StrictModel):
    id: str
    question: str
    impact: str


class SessionState(StrictModel):
    schema_version: Literal[SCHEMA_VERSION] = SCHEMA_VERSION
    session_id: str
    prd_id: str
    document_ref: str
    language: str = "ru"
    input_context_snapshot: InputContextSnapshot
    active_scope_id: str
    product_scopes: list[ProductScope] = Field(default_factory=list)
    questionnaire_items: list[QuestionnaireItem] = Field(default_factory=list)
    answer_records: list[AnswerRecord] = Field(default_factory=list)
    scope_boundary_decisions: list[ScopeBoundaryDecision] = Field(default_factory=list)
    dry_run_result: DryRunResult | None = None
    prd_status: PrdStatus | None = None
    stage: ProcessStage = ProcessStage.SETUP
    next_action: NextAction = NextAction.ASK_USER
    document_revision: int = 0
    document_hash: str | None = None
    prd_revision: int = 0
    prd_hash: str | None = None
    template_snapshot_id: str | None = None
    template_hash: str | None = None
    contract_hash: str | None = None
    source_versions: dict[SourceName, str] = Field(default_factory=dict)
    canonical_source_bindings: dict[SourceName, CanonicalSourceBinding] = Field(
        default_factory=dict
    )
    intake_topic: str | None = None
    intake_status: IntakeStatus = IntakeStatus.IN_PROGRESS
    current_question_id: str | None = None
    current_decision_key: str | None = None
    intake_questions: list[IntakeQuestionRecord] = Field(default_factory=list)
    intake_answers: list[IntakeAnswerRecord] = Field(default_factory=list)
    consumed_product_answer_ids: list[str] = Field(default_factory=list)
    boundary_register: ProductBoundaryRegister
    metric: MetricDefinition | None = None
    product_area: str | None = None
    product_area_confirmed: bool = False
    last_change: ChangeClassification | None = None
    revision_context: RevisionContext | None = None
    checks: dict[str, CheckRecord] = Field(default_factory=dict)
    current_role_results: dict[str, RoleResult] = Field(default_factory=dict)
    role_launch_records: dict[str, RoleLaunchRecord] = Field(default_factory=dict)
    devils_advocate_cycle: DevilsAdvocateCycle = Field(default_factory=DevilsAdvocateCycle)
    open_questions: list[OpenQuestion] = Field(default_factory=list)
    user_full_read: UserFullReadConfirmation | None = None
    risk_decision: RiskDecisionRecord | None = None
    publication_approval: PublicationApproval | None = None
    blocked_reason: str | None = None
    resume_stage: ProcessStage | None = None
    updated_at: datetime

    @field_validator("document_hash")
    @classmethod
    def validate_optional_document_hash(cls, value: str | None) -> str | None:
        if value is None:
            return value
        return _validate_sha256(value)

    @model_validator(mode="after")
    def validate_document_state(self) -> SessionState:
        if self.prd_revision == 0 and self.document_revision:
            self.prd_revision = self.document_revision
        if self.document_revision == 0 and self.prd_revision:
            self.document_revision = self.prd_revision
        if self.prd_hash is None and self.document_hash is not None:
            self.prd_hash = self.document_hash
        if self.document_hash is None and self.prd_hash is not None:
            self.document_hash = self.prd_hash
        if self.prd_revision != self.document_revision:
            raise ValueError("prd_revision and document_revision must match")
        if self.prd_hash != self.document_hash:
            raise ValueError("prd_hash and document_hash must match")
        if self.document_revision == 0 and self.document_hash is not None:
            raise ValueError("document_hash must be empty before the first saved revision")
        if self.document_revision > 0 and self.document_hash is None:
            raise ValueError("document_hash is required after the first saved revision")
        if self.document_revision == 0 and self.prd_status is not None:
            raise ValueError("prd_status must be empty before the first saved revision")
        active_scopes = [scope for scope in self.product_scopes if scope.status == "active"]
        if len(active_scopes) != 1:
            raise ValueError("exactly one active scope is required")
        if self.active_scope_id != active_scopes[0].scope_id:
            raise ValueError("active_scope_id must match the active scope")
        scope_ids = [scope.scope_id for scope in self.product_scopes]
        if len(set(scope_ids)) != len(scope_ids):
            raise ValueError("scope ids must be unique")
        questionnaire_keys = [item.decision_key for item in self.questionnaire_items]
        if len(set(questionnaire_keys)) != len(questionnaire_keys):
            raise ValueError("questionnaire decision keys must be unique")
        if any(item.scope_id not in scope_ids for item in self.questionnaire_items):
            raise ValueError("questionnaire items must belong to a known scope")
        if any(item.ask_count > 2 for item in self.questionnaire_items):
            raise ValueError("questionnaire ask_count must not exceed two")
        if any(item.ask_count < 0 for item in self.questionnaire_items):
            raise ValueError("questionnaire ask_count cannot be negative")
        if any(record.scope_id not in scope_ids for record in self.answer_records):
            raise ValueError("answer records must belong to a known scope")
        active_answers = [record for record in self.answer_records if record.status == "active"]
        if len({record.decision_key for record in active_answers}) != len(active_answers):
            raise ValueError("only one active answer is allowed per decision key")
        if any(
            decision.scope_id not in scope_ids for decision in self.scope_boundary_decisions
        ):
            raise ValueError("scope boundary decisions must belong to a known scope")
        if self.dry_run_result is not None and self.dry_run_result.scope_id not in scope_ids:
            raise ValueError("dry run scope must be known")
        return self


class TimelineEvent(StrictModel):
    timestamp: datetime
    stage: ProcessStage
    actor: str
    agent_id: str | None = None
    verdict: str | None = None
    prd_status: PrdStatus | None = None
    document_revision: int
    document_hash: str | None = None
    source_versions: dict[SourceName, str] = Field(default_factory=dict)
    boundary_version: int | None = None
    review_kind: ReviewKind | None = None
    next_stage: ProcessStage | None = None
    summary: str | None = None

    @model_validator(mode="before")
    @classmethod
    def reject_reasoning_and_chat(cls, data: Any) -> Any:
        if isinstance(data, dict):
            forbidden = {"chain_of_thought", "reasoning", "full_chat", "chat_history", "messages"}
            present = forbidden & data.keys()
            if present:
                raise ValueError(f"timeline event contains forbidden fields: {sorted(present)}")
        return data
