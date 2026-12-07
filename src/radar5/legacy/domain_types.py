"""Versioned domain contracts; no model messages or SDK state."""
from typing import Literal
from pydantic import Field
from radar5.domain.contracts import DimensionCheck, QuestionRef, ReferencePopulation, StrictModel


class ResearchMove(StrictModel):
    question: QuestionRef
    action: Literal["search", "read", "submit", "defer", "revise", "stop"]
    gap: str = Field(min_length=1)
    hypothesis: str = ""
    target: str = ""             # query, document ID, or revised question
    subject: str = ""
    predicate: str = ""          # grounded fact type, never a publishable free-text answer
    owner: str = ""
    event_scope: str = ""
    citations: list[str] = Field(default_factory=list)


class TurnDirective(StrictModel):
    phase: Literal["CONTINUE", "READY", "FINALIZE", "PARTIAL_STOP"]
    reasons: list[str]
    questions: dict[str, str]
    suggestions: list[str]
    remaining_research_calls: int
    remaining_searches: int
    remaining_documents: int
    remaining_read_characters: int
    repairs: dict[str, str] = Field(default_factory=dict)
    gaps: dict[str, list[str]] = Field(default_factory=dict)


class DecisionEvent(StrictModel):
    move: ResearchMove
    allowed: bool
    reason: str
    receipt: dict
    before: TurnDirective
    after: TurnDirective


class Passage(StrictModel):
    """Synthetic, trusted single-span observation supplied by the source fixture."""
    document_id: str
    version: str = "v1"
    text: str = Field(min_length=1, max_length=800)
    origin: Literal["DATABASE", "CURRENT", "WEB", "BUSINESS_POLICY"]
    subject: str
    predicate: str
    comparison_key: str = ""    # normalized metric/units/conditions/stage or comparison population
    counterpart: str = ""       # second endpoint of an explicitly stated relationship
    population: ReferencePopulation | None = None
    clause_id: str = ""
    owner: str = ""
    event_scope: str = ""
    excluded_subjects: list[str] = Field(default_factory=list)
    allowed: bool = True
    published_at: str = "2026-07-01T00:00:00+00:00"


class Budget(StrictModel):
    max_model_calls: int = Field(default=20, ge=3, le=20)
    max_history_searches: int = Field(default=5, ge=0, le=5)
    max_documents: int = Field(default=20, ge=1, le=20)
    max_research_characters: int = Field(default=150000, ge=1, le=150000)


class DimensionResult(StrictModel):
    owner: str = ""
    event_scope: str = ""
    scoped_exclusions: dict[str, list[str]] = Field(default_factory=dict)
    check: DimensionCheck
    subject: str = ""
    predicate: str = ""

class EventTarget(StrictModel):
    subject: str
    predicate: str
    owner: str
    event_scope: str
