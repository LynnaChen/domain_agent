"""Run-local research state, two interchangeable policies and deterministic receipts."""
from dataclasses import dataclass
from datetime import datetime
from radar5.legacy.baseline import final_reservation, verify_quote
from radar5.domain.contracts import DimensionCheck, QuestionPlan, Quote, QUESTION_DIMENSIONS
from radar5.legacy.domain_baseline import bind_citations, expose, finalization_readiness, submission_receipt
from radar5.legacy.domain_types import Budget, DecisionEvent, DimensionResult, EventTarget, Passage, ResearchMove, TurnDirective


# P1's structured-evidence vocabulary. Each role refers to the versioned read
# span; the model cannot attach a subject or predicate to someone else's text.
ROLES = {
    "Q1": ("disclosure", "precedent"),
    "Q2": ("delivery",),
    "Q3": ("peer", "population"),
    "Q4": ("adoption",),
    "Q5": ("deployment", "clause"),
}
PRIMARY = {"Q1": {"disclosure"}, "Q2": {"delivery", "sampling", "event"},
           "Q3": {"peer"}, "Q4": {"adoption"}, "Q5": {"deployment"}}


class Session:
    def __init__(self, plan: QuestionPlan, passages: list[Passage], budget: Budget,
                 critical_documents=(), target_event: EventTarget | None = None, as_of="2026-08-01T00:00:00+00:00", *, focal_subject=None):
        self.sources = {p.document_id: p for p in passages}
        if len(self.sources) != len(passages):
            raise ValueError("Duplicate document ID")
        self.budget, self.calls = budget, 0
        self.critical = set(critical_documents)
        if self.critical - self.sources.keys():
            raise ValueError("Unknown critical document")
        self.target_event = target_event
        self.focal_subject = focal_subject
        self.last_search = None
        self.searches = 0
        self.read_characters = 0
        self.facts = {}
        self.receipts = {}
        self.pending_turn = None
        self.end_reason = None
        self.read_ids = set()
        self.results: dict[str, DimensionResult] = {}
        self.events: list[DecisionEvent] = []
        self.closed = None
        self.state = {"questions": {q.question_id:q.model_dump(mode="json") for q in plan.questions},
                      "documents": {}, "evidence": {}, "as_of": as_of}
        for p in passages:
            self.state["documents"][p.document_id] = dict(
                version=p.version, origin=p.origin, admitted=p.allowed, published_at=p.published_at,
                provided_in_input=False, read_ranges=[], document_id=p.document_id)

    @property
    def failures(self):
        repair = self.state.get("research_submission_repair") or {}
        return {item["question_id"]: item["reason"] for item in repair.get("pending_items", {}).values()}

    def load(self, meta):
        p = self.sources[meta["document_id"]]
        return {"paragraphs": [{"paragraph_id": "P001", "text": p.text}]}

    def current_finding(self, result):
        ref = result.check.question
        if self.state["questions"][ref.question_id]["revision"] != ref.revision:
            return False
        for eid in result.check.evidence_ids:
            item = self.state["evidence"].get(eid)
            if not item or item["traceability"] != "PASSED" or item["semantic_review"] == "HUMAN_REJECTED":
                return False
            try:
                verify_quote(self.state, Quote.model_validate(item["quote"]), self)
            except ValueError:
                return False
        return True

    def visible(self, p):
        published = datetime.fromisoformat(p.published_at)
        cutoff = datetime.fromisoformat(self.state["as_of"])
        return p.allowed and (published < cutoff if p.origin in {"DATABASE", "WEB"} else published <= cutoff)

    def read(self, doc):
        meta = self.state["documents"][doc]
        pieces = self.load(meta)["paragraphs"]
        parts = expose(self.state, doc, pieces)
        meta["read_ranges"] = parts
        self.read_ids.add(doc)
        self.read_characters += sum(len(part["text"]) for part in parts)
        return {"document": doc, "spans": parts}

    def begin_call(self):
        if self.closed or self.remaining <= 0:
            return False
        self.calls += 1
        return True

    @property
    def remaining(self):
        return max(0, self.budget.max_model_calls - final_reservation(self.budget) - self.calls)


class CoverageEvaluator:
    def assess(self, session, expert):
        statuses = {qid: session.results[qid].check.status if qid in session.results else "NOT_RUN"
                    for qid in QUESTION_DIMENSIONS}
        reasons = []
        for qid, result in session.results.items():
            if not session.current_finding(result):
                statuses[qid] = "ERROR"
        if "ERROR" in statuses.values():
            reasons.append("INVALIDATED_EVIDENCE")
        if "NOT_RUN" in statuses.values():
            reasons.append("UNASSESSED_DIMENSIONS")
        if session.failures:
            reasons.append("REPAIR_REQUIRED")
        readiness = finalization_readiness(session.state)
        if not readiness["usable_source_evidence_count"] or not any(
                r.check.evidence_ids and session.current_finding(r) for r in session.results.values()):
            reasons.append("NO_REGISTERED_EVIDENCE")
        unread = sorted(k for k in session.critical - session.read_ids if session.visible(session.sources[k]))
        if unread:
            reasons.append("UNREAD_CRITICAL_MATERIAL")
        phase = session.closed or ("READY" if not reasons else "CONTINUE")
        if phase == "FINALIZE" and reasons:
            phase = "PARTIAL_STOP"
        if session.end_reason:
            reasons.append(session.end_reason)
        if not session.closed and session.remaining == 0 and reasons:
            phase = "PARTIAL_STOP"
            reasons.append("BUDGET_RESERVED_FOR_REVIEW")
        suggestions = []
        if expert:
            suggestions.extend(f"Consider reading {doc}" for doc in unread)
            suggestions.extend(f"Repair {qid}: {reason}" for qid, reason in session.failures.items())
            if session.last_search and not session.last_search["candidates"]:
                suggestions.append(f"检索“{session.last_search['query']}”未命中；可改用型号、别名或另一比较对象。")
            for qid, status in statuses.items():
                if status != "ANSWERED":
                    question = session.state["questions"][qid]
                    needs = (session.results[qid].check.missing_information if qid in session.results else [])
                    suggestions.append(f"{qid} {question['question']} 可核查：" +
                                       "、".join(needs or question["required_evidence"]))
        return TurnDirective(phase=phase, reasons=reasons, questions=statuses,
                             suggestions=suggestions, remaining_research_calls=session.remaining,
                             repairs=session.failures.copy(),
                             remaining_searches=session.budget.max_history_searches - session.searches,
                             remaining_documents=session.budget.max_documents - len(session.read_ids),
                             remaining_read_characters=session.budget.max_research_characters - session.read_characters,
                             gaps={q: r.check.missing_information for q, r in session.results.items()
                                   if r.check.missing_information})


@dataclass(frozen=True)
class DomainPolicy:
    expert: bool

    def admit(self, session, move, directive):
        q = session.state["questions"].get(move.question.question_id)
        if session.closed:
            return "ALREADY_STOPPED"
        if not q or q["revision"] != move.question.revision:
            return "STALE_QUESTION"
        if move.action == "stop":
            return None if directive.phase in {"READY", "PARTIAL_STOP"} else (
                directive.reasons[0] if directive.reasons else "NOT_READY")
        if move.action in {"read", "search", "revise"} and not move.target.strip():
            return "TARGET_REQUIRED"
        if move.action == "defer" and move.question.question_id in session.failures:
            return "REPAIR_BEFORE_DEFERRAL"
        if move.action == "search" and session.searches >= session.budget.max_history_searches:
            return "SEARCH_BUDGET_EXHAUSTED"
        if move.action == "read":
            p = session.sources.get(move.target)
            if not p or not session.visible(p):
                return "SOURCE_NOT_ADMITTED"
            if move.target not in session.read_ids and len(session.read_ids) >= session.budget.max_documents:
                return "DOCUMENT_BUDGET_EXHAUSTED"
            if session.read_characters + len(p.text) > session.budget.max_research_characters:
                return "READ_BUDGET_EXHAUSTED"
        return None

    def finding(self, session, move):
        qid = move.question.question_id
        if move.predicate not in PRIMARY[qid] or not move.subject:
            raise ValueError("INVALID_DIMENSION_CLAIM")
        if not move.citations:
            raise ValueError("MISSING_CITATION")
        # Stage the binding so a rejected assertion cannot qualify the run for review.
        staged = dict(session.state)
        _, ids, _, errors = bind_citations(staged, qid, move.citations, session)
        if errors:
            raise ValueError("BAD_CITATION: " + errors[0]["reason"])
        passages = [session.sources[staged["evidence"][eid]["quote"]["document_id"]] for eid in ids]
        direct = [p for p in passages if p.subject == move.subject and p.predicate == move.predicate]
        if not direct:
            raise ValueError("UNSUPPORTED_SUBJECT_OR_EVENT")
        if move.owner:
            direct = [p for p in direct if p.owner == move.owner]
        if move.event_scope:
            direct = [p for p in direct if p.event_scope == move.event_scope]
        if not direct:
            raise ValueError("UNSUPPORTED_OWNER_OR_SCOPE")
        main = direct[0]
        if len({p.document_id for p in direct}) != 1:
            raise ValueError("AMBIGUOUS_PRIMARY_SOURCE")
        if any(p.predicate not in {*ROLES[qid], move.predicate} for p in passages):
            raise ValueError("IRRELEVANT_CITATION")
        if main.origin == "BUSINESS_POLICY":
            raise ValueError("PRIMARY_SOURCE_REQUIRED")
        if qid == "Q1" and main.origin != "CURRENT":
            raise ValueError("CURRENT_ARTICLE_REQUIRED")
        if qid == "Q3" and session.focal_subject and main.subject == session.focal_subject:
            raise ValueError("DISTINCT_COMPARATOR_REQUIRED")
        if qid == "Q4" and (not main.counterpart or main.counterpart == main.subject):
            raise ValueError("RELATION_ENDPOINT_REQUIRED")
        if qid == "Q5" and main.origin != "CURRENT":
            raise ValueError("CURRENT_ARTICLE_REQUIRED")
        if any(p.subject != move.subject for p in passages if p.predicate == move.predicate):
            raise ValueError("MIXED_SUBJECTS")
        # This slice checks typed fixture evidence. Only canonical source text is
        # returned as a finding; a free-form hypothesis never becomes a fact.
        required = ROLES[qid]
        if qid == "Q2":
            required = (move.predicate,)
        usable = [main]
        for p in passages:
            comparable = bool(main.comparison_key) and p.comparison_key == main.comparison_key
            if p.predicate == "precedent" and comparable and p.origin in {"DATABASE", "WEB"} and (
                    datetime.fromisoformat(p.published_at) < datetime.fromisoformat(main.published_at)
                    and p.text.strip() != main.text.strip()):
                usable.append(p)
            if p.predicate == "population" and comparable and p.population and (
                    p.population.eligibility == "ELIGIBLE" and p.population.scope.strip()
                    and p.population.coverage_statement.strip() and p.population.event_ids
                    and main.document_id in p.population.event_ids):
                usable.append(p)
            if p.predicate == "clause" and p.origin == "BUSINESS_POLICY" and p.clause_id and comparable:
                usable.append(p)
        roles = {p.predicate for p in usable}
        missing = [role for role in required if role not in roles]
        target = session.target_event
        if qid == "Q2" and target and any(getattr(main, key) != value for key, value in target.model_dump().items()):
            missing.append(f"仍缺 {target.owner} / {target.event_scope} / {target.subject} / {target.predicate} 的直接证据")
        status = "PARTIAL" if missing else "ANSWERED"
        supported = {p.document_id for p in usable}
        bound_ids = [eid for eid in ids if staged["evidence"][eid]["quote"]["document_id"] in supported]
        exclusions = {main.event_scope: main.excluded_subjects} if main.event_scope and main.excluded_subjects else {}
        session.state["evidence"].update({eid: staged["evidence"][eid] for eid in bound_ids})
        return DimensionResult(subject=move.subject, predicate=move.predicate, scoped_exclusions=exclusions,
                               owner=main.owner, event_scope=main.event_scope,
                               check=DimensionCheck(
            question=move.question, status=status, answer=" ".join(p.text for p in usable), evidence_ids=bound_ids,
            gap_kinds=["REFERENCE_CORPUS" if qid == "Q3" else
                       "INTERNAL_POLICY" if qid == "Q5" else "PUBLIC_EVIDENCE"] if missing else [],
            missing_information=missing, open_conflict_ids=[], traceability_checked=True))


@dataclass(frozen=True)
class DomainHarness:
    policy: DomainPolicy

    def methods(self):
        if not self.policy.expert:
            return ""
        from importlib.resources import files
        directory = files("radar5").joinpath("skills/radar-research/methods")
        return "\n".join(directory.joinpath(name + ".md").read_text(encoding="utf-8-sig")
                         for name in ["common", *(d.value for d in QUESTION_DIMENSIONS.values())])

    def assess(self, session):
        return CoverageEvaluator().assess(session, self.policy.expert)

    def open_turn(self, session, turn_id: str) -> bool:
        session.pending_turn = None
        if not session.begin_call():
            return False
        session.pending_turn = turn_id
        return True

    def step(self, session, move: ResearchMove, *, call_id: str, turn_id=None) -> DecisionEvent:
        """One proposed action per turn, including denied proposals and retries."""
        if call_id in session.receipts:
            previous = session.receipts[call_id]
            if previous.move != move:
                raise ValueError("CALL_ID_REUSED_WITH_DIFFERENT_MOVE")
            return previous
        if turn_id is None:
            available = session.begin_call()
        else:
            if session.pending_turn != turn_id:
                raise ValueError("UNAUTHORIZED_TURN")
            session.pending_turn = None
            available = True
        return self._settle(session, move, call_id, available)

    def finish(self, session, reason):
        if session.closed is None:
            directive = self.assess(session)
            session.closed = "FINALIZE" if directive.phase == "READY" and reason == "BUDGET_RESERVED_FOR_REVIEW" else "PARTIAL_STOP"
            session.end_reason = reason
        return {"directive": self.assess(session).model_dump(mode="json"),
                "calls": session.calls, "facts": [r.model_dump(mode="json") for r in session.facts.values() if session.current_finding(r)],
                "results": {k: v.model_dump(mode="json") for k, v in session.results.items() if session.current_finding(v)}}

    def _settle(self, session, move, call_id, available):
        """SDK adapter already charged the model request, including text-only turns."""
        before = self.assess(session)
        qid = move.question.question_id
        problem = self.policy.admit(session, move, before)
        if not available and not session.closed and move.action != "stop":
            problem = "BUDGET_RESERVED_FOR_REVIEW"
        receipt = {"call_id": call_id}
        if not problem:
            try:
                receipt.update(self._perform(session, move, before))
            except ValueError as exc:
                problem = str(exc)
        if move.action in {"submit", "defer", "revise"} and problem != "STALE_QUESTION" and available and not session.closed:
            check = {"question": move.question.model_dump()}
            item = {"question_id": qid, "reason": problem}
            result = ({"status": "PARTIAL", "rejected": [item]} if problem else
                      {"status": "SUCCESS", "checks": [check]})
            session.state["research_submission_repair"] = submission_receipt(session.state, {}, result, call_id)
            receipt["submission"] = result
        event = DecisionEvent(move=move, allowed=not problem, reason=problem or "ACCEPTED",
                              receipt=receipt, before=before, after=self.assess(session))
        session.events.append(event)
        session.receipts[call_id] = event
        return event

    def _perform(self, session, move, before):
        qid = move.question.question_id
        if move.action == "read":
            return session.read(move.target)
        if move.action == "search":
            session.searches += 1
            session.last_search = {"query": move.target, "candidates": [
                p.document_id for p in session.sources.values()
                if session.visible(p) and move.target.casefold() in p.text.casefold()]}
            return session.last_search
        if move.action == "revise":
            q = session.state["questions"][qid]
            q.update(question=move.target, revision=q["revision"] + 1)
            session.results.pop(qid, None)
            return {"revision": q["revision"]}
        if move.action == "stop":
            if before.phase == "PARTIAL_STOP":
                session.end_reason = "BUDGET_RESERVED_FOR_REVIEW"
            session.closed = "FINALIZE" if before.phase == "READY" else "PARTIAL_STOP"
            return {"stop": session.closed, "reasons": before.reasons}
        if move.action == "defer":
            check = DimensionCheck(question=move.question, status="INSUFFICIENT", answer="",
                                   evidence_ids=[], gap_kinds=["INTERNAL_POLICY" if qid == "Q5" else
                                   "REFERENCE_CORPUS" if qid == "Q3" else "PUBLIC_EVIDENCE"],
                                   missing_information=[move.gap], open_conflict_ids=[], traceability_checked=False)
            result = DimensionResult(check=check)
        else:
            result = self.policy.finding(session, move)
        if move.action == "submit":
            session.facts[(qid, move.question.revision, move.subject, move.predicate, tuple(result.check.evidence_ids))] = result
        # A later related observation must not erase a stronger answer to the same question.
        previous = session.results.get(qid)
        if (not previous or not session.current_finding(previous) or previous.check.status != "ANSWERED"
                or result.check.status == "ANSWERED"):
            session.results[qid] = result
        return {"finding": result.model_dump(mode="json")}


def configure_domain(name: str) -> DomainHarness:
    if name not in {"generic", "five-dimension"}:
        raise ValueError(f"Unknown domain provider: {name}")
    return DomainHarness(DomainPolicy(expert=name == "five-dimension"))
