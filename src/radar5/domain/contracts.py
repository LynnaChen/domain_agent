"""Phase-1 contracts. Model proposals do not authorize or validate State changes."""
from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AspectSpec(StrictModel):
    question_id: str
    general_question: str = Field(min_length=1)
    required_evidence: list[str] = Field(min_length=1)
    boundary: str = Field(min_length=1)


class RadarSpec(StrictModel):
    version: str = Field(min_length=1)
    derived_from: str
    article_types: dict[str, list[str]]
    stage_examples_are_optional: Literal[True]
    dimensions: dict[str, AspectSpec]

    @model_validator(mode="after")
    def fixed_dimensions(self):
        expected = {d.value: q for q, d in QUESTION_DIMENSIONS.items()}
        if {k: v.question_id for k, v in self.dimensions.items()} != expected:
            raise ValueError("Domain must define exactly Q1-Q5 and their established dimensions")
        if set(self.article_types) != {"project", "product", "paper", "other"}:
            raise ValueError("Unknown article types")
        return self


class KnowledgeRef(StrictModel):
    record_id: str = Field(min_length=1)
    revision: int = Field(ge=1)
    content_hash: str = Field(pattern=r"^[a-f0-9]{64}$")


class Dimension(str, Enum):
    NOVELTY = "novelty"
    DYNAMICS = "dynamics"
    RARITY = "rarity"
    CONNECTIONS = "connections"
    BUSINESS = "business_relevance"


QUESTION_DIMENSIONS = {f"Q{i}": d for i, d in enumerate(Dimension, 1)}
AnswerStatus = Literal["ANSWERED", "PARTIAL", "INSUFFICIENT", "NOT_RUN", "ERROR"]
GapKind = Literal["PUBLIC_EVIDENCE", "INTERNAL_POLICY", "REFERENCE_CORPUS"]
Phase = Literal["RESEARCH", "FINALIZE", "TERMINAL"]
RunStatus = Literal["COMPLETED", "PARTIAL", "ERROR", "BLOCKED", "INTERRUPTED"]
Decision = Literal["IGNORE", "TRACK", "HIGH_PRIORITY"]


class Paragraph(StrictModel):
    paragraph_id: str = Field(min_length=1)
    text: str = Field(min_length=1)


class Article(StrictModel):
    is_excerpt: bool = False
    document_id: str
    version: str
    title: str
    url: str
    text: str = Field(min_length=1)
    published_at: AwareDatetime | None = None
    observed_at: AwareDatetime | None = None


class PolicyClause(StrictModel):
    clause_id: str
    json_pointer: str
    text: str
    kind: Literal["LABEL_DESCRIPTION", "EXPLICIT_RULE", "BUSINESS"]


class PolicySnapshot(StrictModel):
    version: str
    source: str
    content_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    content_json: str
    clauses: list[PolicyClause]


class ReferencePopulation(StrictModel):
    population_id: str
    scope: str
    coverage_statement: str
    event_ids: list[str]
    eligibility: Literal["UNVERIFIED", "ELIGIBLE", "INELIGIBLE"] = "UNVERIFIED"


class RadarInput(StrictModel):
    article: Article
    business_policy: PolicySnapshot
    decision_policy: PolicySnapshot
    as_of: AwareDatetime
    reference_population: ReferencePopulation | None = None


class ConceptGroup(StrictModel):
    concept: str = Field(min_length=1)
    synonyms: list[str] = Field(min_length=1)
    related_concepts: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def separate_related_terms(self):
        def clean(items):
            result, seen = [], set()
            for value in items:
                value = value.strip()
                if not value:
                    raise ValueError("Empty query term")
                if value.casefold() not in seen:
                    result.append(value)
                    seen.add(value.casefold())
            return result
        self.synonyms = clean(self.synonyms)
        self.related_concepts = clean(self.related_concepts)
        if {x.casefold() for x in self.synonyms} & {x.casefold() for x in self.related_concepts}:
            raise ValueError("Related concepts cannot also be synonyms")
        return self


class ResearchQuestion(StrictModel):
    question_id: str = Field(pattern=r"^Q[1-5]$")
    revision: int = Field(default=1, ge=1)
    dimension: Dimension
    question: str = Field(min_length=1)
    article_relation: str = Field(min_length=1)
    required_evidence: list[str] = Field(min_length=1)
    concept_groups: list[ConceptGroup] = Field(default_factory=list, max_length=4)
    web_query: str = ""
    external_research: bool = True
    retrieval_reason: str = Field(min_length=1)

    @model_validator(mode="after")
    def stable_dimension(self):
        if QUESTION_DIMENSIONS[self.question_id] != self.dimension:
            raise ValueError("Question ID has a fixed dimension")
        return self


class QuestionPlan(StrictModel):
    article_type: Literal["project", "product", "paper", "other"]
    questions: list[ResearchQuestion] = Field(min_length=5, max_length=5)

    @model_validator(mode="after")
    def coverage(self):
        if {q.question_id for q in self.questions} != set(QUESTION_DIMENSIONS):
            raise ValueError("Exactly one current question for each dimension is required")
        return self


class QuestionRef(StrictModel):
    question_id: str = Field(pattern=r"^Q[1-5]$")
    revision: int = Field(ge=1)


class Quote(StrictModel):
    document_id: str
    document_version: str
    paragraph_id: str
    text: str = Field(min_length=1, max_length=800)


class EvidenceProposal(StrictModel):
    proposal_id: str
    questions: list[QuestionRef] = Field(min_length=1)
    quote: Quote
    interpretation: str


class AnswerProposal(StrictModel):
    question: QuestionRef
    suggested_status: AnswerStatus
    answer: str = Field(description="Short conclusion using this question's evidence; aim for about 120 characters without dropping qualifications. Brevity is a writing target. Details belong in research_notes.")
    evidence_proposal_ids: list[str]
    gap_kinds: list[GapKind]
    missing_information: list[str]
    open_conflict_ids: list[str]


class ResearchUpdate(StrictModel):
    """Model-facing finding; provenance and revisions are resolved by the Harness."""
    question_id: str = Field(pattern=r"^Q[1-5]$")
    answer: str = Field(min_length=1, max_length=4000)
    citations: list[str] = Field(description="R- citation_ids displayed beside source text, or accepted E- IDs")
    status: Literal["ANSWERED", "PARTIAL", "INSUFFICIENT"] = "PARTIAL"
    missing_information: list[str] = Field(default_factory=list)
    gap_kinds: list[GapKind] = Field(default_factory=list)
    note: str | None = Field(default=None, max_length=8000,
        description="Optional additional interpretation; not evidence and not required")


class ResearchConflict(StrictModel):
    conflict_id: str
    action: Literal["OPEN", "RESOLVE"] = "OPEN"
    question_id: str = Field(pattern=r"^Q[1-5]$")
    citations: list[str] = Field(min_length=1)
    reason: str = Field(min_length=1)


class ConflictProposal(StrictModel):
    conflict_id: str
    action: Literal["OPEN", "RESOLVE"]
    evidence_ids: list[str] = Field(min_length=1)
    reason: str = Field(min_length=1)


class EvidenceRecord(StrictModel):
    """Harness-owned record. traceability does not establish semantic correctness."""
    evidence_id: str
    quote: Quote
    questions: list[QuestionRef]
    traceability: Literal["PASSED", "REJECTED", "REVOKED"]
    semantic_review: Literal["NOT_REVIEWED", "HUMAN_CONFIRMED", "HUMAN_REJECTED"] = "NOT_REVIEWED"
    reasons: list[str] = Field(default_factory=list)


class ReadSpan(StrictModel):
    document_id: str
    document_version: str
    paragraph_id: str
    start: int = Field(ge=0)
    end: int = Field(gt=0)

    @model_validator(mode="after")
    def nonempty_range(self):
        if self.end <= self.start:
            raise ValueError("Read range must be nonempty")
        return self


class ReadProcessingProposal(StrictModel):
    read_id: str = Field(min_length=1)
    disposition: Literal["EXTRACTED", "NOT_USED"]
    reason: str = Field(min_length=1)
    evidence_proposal_ids: list[str]


class ReadObservation(StrictModel):
    """Returned slices, not a claim that the whole document was read or understood."""
    read_id: str = Field(min_length=1)
    tool: Literal["read_document", "read_policy"]
    spans: list[ReadSpan] = Field(min_length=1)
    status: Literal["PENDING", "EXTRACTED", "NOT_USED"] = "PENDING"
    reason: str = ""
    evidence_ids: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def valid_processing_record(self):
        if self.status == "PENDING":
            if self.reason or self.evidence_ids:
                raise ValueError("Pending reads cannot contain a processing declaration")
        elif not self.reason.strip():
            raise ValueError("A processing reason is required")
        if (self.status == "EXTRACTED") != bool(self.evidence_ids):
            raise ValueError("Only extracted reads require evidence IDs")
        return self


class ResearchNote(StrictModel):
    note_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}$")
    revision: int = Field(ge=1)
    questions: list[QuestionRef] = Field(min_length=1, max_length=5)
    kind: Literal["FACT", "COMPARISON", "HYPOTHESIS"]
    content: str = Field(min_length=1, max_length=8000)
    evidence_ids: list[str] = Field(default_factory=list)
    knowledge_refs: list[KnowledgeRef] = Field(default_factory=list)
    comparison_conditions: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def supported_note(self):
        if self.kind == "FACT" and not self.evidence_ids:
            raise ValueError("Fact notes require evidence")
        if self.kind == "COMPARISON" and (not self.evidence_ids or not self.comparison_conditions):
            raise ValueError("Comparison notes require evidence and comparison conditions")
        if self.kind == "HYPOTHESIS" and not self.limitations:
            raise ValueError("Hypotheses must state limitations")
        if len({q.question_id for q in self.questions}) != len(self.questions):
            raise ValueError("Duplicate note question")
        return self


class DimensionCheck(StrictModel):
    question: QuestionRef
    status: AnswerStatus
    answer: str
    evidence_ids: list[str]
    gap_kinds: list[GapKind]
    missing_information: list[str]
    open_conflict_ids: list[str]
    traceability_checked: bool
    submission_issues: list[str] = Field(default_factory=list)


class PolicySupport(StrictModel):
    clause_id: str
    evidence_ids: list[str]
    explanation: str = Field(description="Evidence-bound short label reason: aim for 100 characters each and 200 total. Writing targets, not validity limits. No unregistered facts.")


class FinalAnswer(StrictModel):
    question: QuestionRef
    text: str = Field(description="Aim for about 120 characters; brevity is a writing target, not a validity limit. Preserve source tense, qualifications and uncertainty.")
    evidence_ids: list[str] = Field(description="Use only this question's final_answer_options.evidence_ids, whose raw quotes are in epistemic_sections.SOURCE_EVIDENCE. Eligibility is structural, not proof that a source supports the answer.")


class GapAssessment(StrictModel):
    gap_id: str
    impact: Literal["COULD_CHANGE_LABEL", "FUTURE_UPDATE", "NONCRITICAL", "UNKNOWN"] = Field(
        description="COULD_CHANGE_LABEL: missing basis or conflict prevents supporting the current label. "
        "FUTURE_UPDATE: current label is supported; later progress may warrant reassessment. "
        "NONCRITICAL: other limitation. UNKNOWN: current-label impact cannot be determined.")
    policy_clause_ids: list[str]
    reason: str
    next_action: str
    expected_information: str


class RuleAssessment(StrictModel):
    rule_id: str
    verdict: Literal['SATISFIED', 'NOT_SATISFIED', 'INSUFFICIENT', 'NOT_APPLICABLE']
    explanation: str = Field(min_length=1)
    evidence_ids: list[str] = Field(default_factory=list)
    conditions: list[str] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)
    conflicts: list[str] = Field(default_factory=list)


class FollowupQuestion(StrictModel):
    question: str = Field(min_length=1, max_length=300)
    criterion: str = Field(min_length=1, max_length=100)
    required_conditions: list[str] = Field(default_factory=list)


class TrackingProposal(StrictModel):
    topic: str = Field(min_length=1, max_length=120)
    company: str = Field(min_length=1, max_length=120)
    product: str = Field(min_length=1, max_length=120)
    event: str = Field(min_length=1, max_length=100)
    statement: str = Field(min_length=1, max_length=500)
    evidence_ids: list[str] = Field(min_length=1, max_length=4)
    conditions: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    questions: list[FollowupQuestion] = Field(default_factory=list, max_length=3)
    resolves_question_id: str | None = None
    resolves_question_text: str | None = None


class FinalSubmission(StrictModel):
    """Internal result record; structural validity does not prove source support."""
    outcome: Literal["DECIDED", "ABSTAINED"] = Field(description=
        "DECIDED needs a label with cited supports. ABSTAINED explains why no label is given. "
        "Disclosed policy questions are evaluated semantically, not by whether their list is empty.")
    decision: Decision | None = Field(description=
        "DECIDED: IGNORE, TRACK or HIGH_PRIORITY. ABSTAINED: JSON null, not the string \"null\".")
    basis_revision: int = Field(ge=0, description="Use the current research_revision; never invent a version.")
    summary: str = Field(description="Use empty string. Accepted summary derives from supports.explanation or abstention_reason; independent text is audit-only.")
    supports: list[PolicySupport] = Field(description=
        "DECIDED requires existing policy clause IDs and evidence IDs with an explanation. Do not fabricate support.")
    evidence_ids: list[str]
    important_gaps: list[str]
    policy_ambiguities: list[str] = Field(description=
        "List unresolved policy questions for disclosure. A nonempty list can accompany a label. "
        "Only questions that prevent supporting the current label require semantic abstention.")
    abstention_reason: str | None = Field(description=
        "DECIDED: JSON null without quotes. ABSTAINED: a nonempty explanation of why no valid label can be given.")
    requires_human_review: bool
    tracking: TrackingProposal | None = None
    rule_assessments: list[RuleAssessment] = Field(default_factory=list)
    final_answers: list[FinalAnswer] = Field(default_factory=list, description="Final short answers; optional corrections to current drafts, using current question versions and registered evidence. Do not change source facts. Omitted questions never inherit an unverified draft.")
    gap_assessments: list[GapAssessment] = Field(default_factory=list, description="Assess stable gap IDs provided in context; never delete unresolved gaps to obtain a label.")

    @staticmethod
    def outcome_errors(values: dict) -> list[dict[str, str]]:
        """The same cross-field rules serve validation and actionable feedback."""
        errors = []

        def add(field, code, message):
            errors.append({"field": field, "code": code, "message": message})

        if values.get("outcome") == "DECIDED":
            if "decision" in values and values["decision"] is None:
                add("decision", "DECIDED_REQUIRES_LABEL",
                    "DECIDED 必须提供有依据的 IGNORE、TRACK 或 HIGH_PRIORITY；不能判断时应选择 ABSTAINED。")
            if "supports" in values and not values["supports"]:
                add("supports", "DECIDED_REQUIRES_SUPPORTS",
                    "DECIDED 必须引用已有政策条款和证据并解释支持关系；不要补造依据，无法支持标签时选择 ABSTAINED。")
            if "abstention_reason" in values and values["abstention_reason"] is not None:
                add("abstention_reason", "DECIDED_REQUIRES_NULL_REASON",
                    'DECIDED 时本字段必须为 JSON null，不是字符串 "null"；若改为 ABSTAINED，则填写真实的暂不判断原因。')
        elif values.get("outcome") == "ABSTAINED":
            if "decision" in values and values["decision"] is not None:
                add("decision", "ABSTAINED_REQUIRES_NULL_LABEL",
                    'ABSTAINED 时 decision 必须是 JSON null，不得保留标签或填写字符串 "null"。')
            if "abstention_reason" in values and (not isinstance(values["abstention_reason"], str)
                    or not values["abstention_reason"].strip()):
                add("abstention_reason", "ABSTAINED_REQUIRES_REASON",
                    "ABSTAINED 必须提供非空的暂不判断原因，说明缺少什么或有哪些政策歧义。")
        return errors

    @model_validator(mode="after")
    def consistent_outcome(self):
        errors = self.outcome_errors(self.model_dump())
        if errors:
            raise ValueError("; ".join(f"{e['field']}: {e['message']}" for e in errors))
        return self


class ExecutionEvent(StrictModel):
    event_id: str
    attempt_id: str | None
    kind: Literal["MODEL", "HISTORY", "SEARCH", "READ", "STATE", "CONTEXT", "ERROR"]
    status: str
    occurred_at: AwareDatetime
    detail_json: str


class ContextManifest(StrictModel):
    call_id: str
    phase: Phase
    research_revision: int
    clause_ids: list[str]
    evidence_ids: list[str]
    paragraph_refs: list[Quote]
    estimated_input_tokens: int
    transformations: list[str]
    memory_refs: list[dict] = Field(default_factory=list)
    note_refs: list[dict] = Field(default_factory=list)
    resource_refs: dict = Field(default_factory=dict)
    selection: dict = Field(default_factory=dict)


class AcceptanceFinding(StrictModel):
    check: str
    status: Literal["PASSED", "FAILED", "NOT_RUN", "PENDING_BUSINESS_CONFIRMATION"]
    reason: str


class RunResult(StrictModel):
    version: Literal["radar-demo-2-v1"] = "radar-demo-2-v1"
    run_id: str
    run_status: RunStatus
    outcome: Literal["DECIDED", "ABSTAINED"]
    decision: Decision | None
    stop_reason: str
    assessment: FinalSubmission | None
    findings: list[AcceptanceFinding]
    accuracy_eligible: bool = False

    @model_validator(mode="after")
    def accepted_result_consistency(self):
        if self.outcome == "DECIDED":
            if (self.decision is None or self.assessment is None
                    or self.assessment.outcome != "DECIDED"
                    or self.assessment.decision != self.decision):
                raise ValueError("An accepted label needs a matching final assessment")
        elif self.decision is not None:
            raise ValueError("Abstention cannot carry an accepted label")
        if self.assessment is not None and self.assessment.outcome != self.outcome:
            raise ValueError("Rejected candidates belong in the audit trail, not assessment")
        if self.accuracy_eligible and (self.outcome != "DECIDED" or self.run_status != "COMPLETED"):
            raise ValueError("Incomplete or abstained results are not label-accuracy cases")
        return self
