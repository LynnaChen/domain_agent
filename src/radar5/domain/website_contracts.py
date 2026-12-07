from datetime import datetime
from typing import Literal
import hashlib
import json
from pydantic import BaseModel, ConfigDict, Field, AwareDatetime, model_validator


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":")).encode()).hexdigest()


class ArticleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content_id: int = Field(gt=0)
    title: str = Field(min_length=1, max_length=2000)
    url: str = Field(min_length=1, max_length=4000)
    text: str = Field(min_length=1, max_length=150000)
    version: str = Field(pattern=r"^[a-f0-9]{64}$")
    published_at: AwareDatetime | None = None
    observed_at: AwareDatetime | None = None
    body_kind: Literal["stored_text_unverified", "full_text", "excerpt"] = "stored_text_unverified"
    date_provenance: dict = Field(default_factory=dict)

    @model_validator(mode="after")
    def body_is_bound(self):
        expected = digest({"title": self.title, "url": self.url, "text": self.text})
        if self.version != expected:
            raise ValueError("Article snapshot hash mismatch")
        if not self.text.strip():
            raise ValueError("Article body is empty")
        return self


class JobInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(min_length=8, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    article: ArticleInput
    policy_bundle_id: str = "radar-policy-20261030-v1"
    # Stored separately; feedback is not silently promoted into governing policy.
    feedback: list[dict] = Field(default_factory=list, max_length=100)
    feedback_revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    feedback_rules_snapshot: dict = Field(default_factory=dict)


class SubmitInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(min_length=8, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    content_id: int = Field(gt=0)
    policy_bundle_id: str = "radar-policy-20261030-v1"


def public_result(result):
    """Presentation mapping does not fabricate confidence or matching rule IDs."""
    status = result.get("run_status")
    outcome = result.get("outcome")
    decision = result.get("decision")
    completed = status == "COMPLETED"
    if not completed:
        display = None
    elif outcome == "ABSTAINED":
        display = "unsure"
    elif outcome == "DECIDED" and decision in {"TRACK", "HIGH_PRIORITY", "IGNORE"}:
        display = {"TRACK": "keep", "HIGH_PRIORITY": "keep", "IGNORE": "discard"}[decision]
    else:
        raise ValueError("Invalid terminal result")
    assessment = result.get("assessment") or {}
    supports = assessment.get("supports") or []
    return {"run_status": status, "outcome": outcome, "decision": decision,
            "display_decision": display, "priority": "high" if decision == "HIGH_PRIORITY" else "normal",
            "reason": "；".join(s["explanation"] for s in supports) or assessment.get("abstention_reason") or result.get("stop_reason"),
            "confidence": None, "matched_rule_ids": [],
            "policy_clause_ids": list(dict.fromkeys(s["clause_id"] for s in supports)),
            "requires_human_review": assessment.get("requires_human_review", True),
            "policy_ambiguities": assessment.get("policy_ambiguities", []),
            "final_answers": assessment.get("final_answers", []), "supports": supports,
            "stop_reason": result.get("stop_reason")}
