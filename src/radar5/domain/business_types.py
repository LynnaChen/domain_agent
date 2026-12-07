"""The exact report graded, committed to memory and delivered to the website."""
from typing import Literal
from pydantic import Field, model_validator
from radar5.domain.contracts import StrictModel, QUESTION_DIMENSIONS


class Answer(StrictModel):
    question: Literal["Q1", "Q2", "Q3", "Q4", "Q5"]
    status: Literal["ANSWERED", "PARTIAL", "INSUFFICIENT"]
    conclusion: str = Field(min_length=1)
    citations: list[str]
    gap: str = ""

    @model_validator(mode="after")
    def grounded(self):
        if self.status != "INSUFFICIENT" and not self.citations:
            raise ValueError("A positive finding needs a read citation")
        if self.status != "ANSWERED" and not self.gap.strip():
            raise ValueError("Name the missing evidence")
        return self


class Fact(StrictModel):
    owner: str = Field(min_length=1)
    subject: str = Field(min_length=1)
    event: str = Field(min_length=1)
    scope: str = Field(min_length=1, description="Date/batch and relevant conditions")
    statement: str = Field(min_length=1)
    citations: list[str] = Field(min_length=1)
    related_entity: str = Field(default="", description="Explicit second endpoint of a sourced relationship")


class FollowUp(StrictModel):
    owner: str = Field(min_length=1)
    subject: str = Field(min_length=1)
    event: str = Field(min_length=1)
    question: str = Field(min_length=1)
    criterion: str = Field(min_length=1)


class Resolution(StrictModel):
    question_id: str = Field(
        min_length=1,
        description="Database ID of an existing open_question retrieved from history/search_memory in this task; NEVER use Q1–Q5 dimension labels.",
    )
    fact_index: int = Field(
        ge=0,
        description="0-based index into this report's facts array providing evidence that resolves question_id.",
    )


class ReportDraft(StrictModel):
    answers: list[Answer] = Field(min_length=5, max_length=5)
    decision: Literal["TRACK", "HIGH_PRIORITY", "IGNORE", "ABSTAINED"]
    reason: str = Field(min_length=1)
    policy_clause_ids: list[str]
    facts: list[Fact]
    open_questions: list[FollowUp]
    resolutions: list[Resolution] = Field(
        description="Prior open_questions resolved by this report. Must be [] when no prior open_question was retrieved or resolved.",
    )

    def completeness_issues(self):
        issues = []
        if {a.question for a in self.answers} != set(QUESTION_DIMENSIONS):
            issues.append("Exactly one answer for each of Q1–Q5 is required")
        if self.decision != "ABSTAINED" and not self.policy_clause_ids:
            issues.append("A decision requires an authoritative policy clause")
        return issues


class Report(ReportDraft):
    @model_validator(mode="after")
    def complete(self):
        issues = self.completeness_issues()
        if issues:
            raise ValueError(", ".join(issues))
        return self
