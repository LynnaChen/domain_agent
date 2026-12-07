import json
import subprocess
import sys
import pytest
from radar5.legacy.core import Profile, compose
from radar5.domain.contracts import QUESTION_DIMENSIONS, QuestionPlan
from radar5.legacy.domain_cases import exercise, proposal, sample
from radar5.legacy.domain_types import Budget, Passage
from radar5.legacy.harness import Session


def provider(binding="five-dimension"):
    return compose(Profile("off", "off", binding)).domain


def send(h, session, action, qid="Q2", **params):
    return h.step(session, proposal(action, qid, **params), call_id=f"test-{len(session.events)}")


@pytest.mark.parametrize("binding", ["generic", "five-dimension"])
@pytest.mark.parametrize("case,phase,q2", [
    ("company", "FINALIZE", "PARTIAL"), ("a", "FINALIZE", "ANSWERED"), ("b", "FINALIZE", "PARTIAL"),
    ("unread", "CONTINUE", "PARTIAL"), ("insufficient", "CONTINUE", "INSUFFICIENT"),
    ("budget", "PARTIAL_STOP", "NOT_RUN"), ("bad-citation", "CONTINUE", "PARTIAL")])
def test_decision_tree(binding, case, phase, q2):
    h, s = provider(binding), sample(case)
    view = exercise(h, s, case)
    assert (view.phase, view.questions["Q2"]) == (phase, q2)
    assert set(view.questions) == set(QUESTION_DIMENSIONS)
    facts = {(r.subject, r.predicate) for r in s.facts.values()}
    if case not in {"budget", "insufficient"}:
        assert {("A", "sampling"), ("甲公司", "delivery")} <= facts
        assert (("A", "delivery") in facts) == (case == "a")
        assert any(e.reason == "UNSUPPORTED_SUBJECT_OR_EVENT" for e in s.events) or case == "bad-citation"
    if case == "b":
        assert ("B", "delivery") in facts
        assert s.results["Q2"].scoped_exclusions == {"甲公司七月交付批次": ["A"]}
    if case == "unread":
        assert "UNREAD_CRITICAL_MATERIAL" in view.reasons
    if case == "insufficient":
        assert "NO_REGISTERED_EVIDENCE" in view.reasons
    if case == "budget":
        assert s.calls == 1 and not s.read_ids
        assert s.events[1].reason == "BUDGET_RESERVED_FOR_REVIEW"
    if case == "bad-citation":
        assert view.repairs["Q2"].startswith("BAD_CITATION")
    assert all(e.receipt["call_id"] for e in s.events)


def with_sources(*docs):
    base = sample()
    plan = QuestionPlan(article_type="product", questions=list(base.state["questions"].values()))
    return Session(plan, list(docs), Budget())


def doc(key, role, **changes):
    data = dict(document_id=key, subject="甲", predicate=role, text=f"核验原文 {key}",
                origin="CURRENT", comparison_key="机构级冷板/同一阶段/20C")
    return Passage(**(data | changes))


@pytest.mark.parametrize("qid,main,additional,outcome", [
    ("Q1", doc("now", "disclosure"), doc("early", "precedent", subject="乙", origin="WEB",
        published_at="2026-03-01T00:00:00+00:00"), "ANSWERED"),
    ("Q1", doc("now", "disclosure"), doc("later", "precedent", origin="DATABASE"), "PARTIAL"),
    ("Q1", doc("now", "disclosure"), doc("other", "precedent", origin="DATABASE", comparison_key="30C",
        published_at="2026-03-01T00:00:00+00:00"), "PARTIAL"),
    ("Q3", doc("peer", "peer", subject="乙"), doc("set", "population", population={
        "population_id":"p", "scope":"2026", "coverage_statement":"指定样本全收录",
        "event_ids":["peer"], "eligibility":"ELIGIBLE"}), "ANSWERED"),
    ("Q3", doc("peer", "peer"), doc("set", "population"), "PARTIAL"),
    ("Q4", doc("link", "adoption", counterpart="冷却组件"), None, "ANSWERED"),
    ("Q4", doc("mention", "adoption"), None, "RELATION_ENDPOINT_REQUIRED"),
    ("Q5", doc("deployment", "deployment"), doc("rule", "clause", origin="BUSINESS_POLICY",
        clause_id="policy-7"), "ANSWERED"),
    ("Q5", doc("deployment", "deployment"), doc("press", "clause", origin="WEB",
        clause_id="policy-7"), "PARTIAL")])
def test_independent_dimensions(qid, main, additional, outcome):
    h = provider()
    passages = [main, additional] if additional else [main]
    s = with_sources(*passages)
    ids = [send(h, s, "read", qid, target=p.document_id).receipt["spans"][0]["citation_id"] for p in passages]
    event = send(h, s, "submit", qid, subject=main.subject, predicate=main.predicate, citations=ids)
    if not event.allowed:
        assert event.reason == outcome and not s.state["evidence"]
    else:
        assert event.after.questions[qid] == outcome
        assert len(s.results[qid].check.evidence_ids) == (len(passages) if outcome == "ANSWERED" else 1)
    assert all(status == "NOT_RUN" for key, status in event.after.questions.items() if key != qid)


def test_revision_receipts_and_local_repair():
    h, s = provider(), sample()
    read = proposal("read", target="march")
    first = h.step(s, read, call_id="same")
    assert h.step(s, read, call_id="same") == first and s.calls == 1
    with pytest.raises(ValueError, match="REUSED"):
        h.step(s, proposal("read", target="july"), call_id="same")
    ref = first.receipt["spans"][0]["citation_id"]
    assert send(h, s, "submit", subject="A", predicate="sampling", citations=[ref]).allowed
    invalid = send(h, s, "submit", "Q1", subject="A", predicate="disclosure", citations=[ref,"R-bad"])
    assert "Q1" in invalid.after.repairs and s.results["Q2"].check.evidence_ids
    assert send(h, s, "defer", "Q1").reason == "REPAIR_BEFORE_DEFERRAL"
    assert send(h, s, "revise", target="A 的下一阶段有何证据？").allowed
    assert send(h, s, "submit", subject="A", predicate="sampling", citations=[ref]).reason == "STALE_QUESTION"
    eid = next(iter(s.state["evidence"]))
    accepted = send(h, s, "submit", revision=2, subject="A", predicate="sampling", citations=[eid])
    assert accepted.allowed and accepted.after.repairs.keys() == {"Q1"}
    s.state["documents"]["march"]["version"] = "v2"
    stale = send(h, s, "submit", revision=2, subject="A", predicate="sampling", citations=[ref])
    assert stale.reason.startswith("BAD_CITATION")


def test_capability_guidance_and_paths():
    for binding in ["generic", "five-dimension"]:
        h, s = provider(binding), sample("a")
        assert bool(h.methods()) == (binding == "five-dimension")
        assert bool(h.assess(s).suggestions) == (binding == "five-dimension")
        if binding == "generic":
            assert send(h, s, "search", target="冷板").receipt["candidates"]
        assert send(h, s, "read", target="annex").allowed
    with pytest.raises(ValueError, match="Unknown domain"):
        provider("typo")


def test_permission_and_date_guards_hide_candidates_and_bytes():
    s = with_sources(doc("restricted", "delivery", allowed=False),
                     doc("future", "delivery", origin="DATABASE", published_at="2027-01-01T00:00:00+00:00"))
    h = provider()
    assert send(h, s, "search", target="核验").receipt["candidates"] == []
    for key in s.sources:
        assert send(h, s, "read", target=key).reason == "SOURCE_NOT_ADMITTED"
    assert not s.read_ids and not s.state["evidence"]


def test_cli_installed_without_model_or_sdk(tmp_path):
    out = tmp_path / "trace.json"
    script = ("import sys; from radar5.legacy.domain_cli import main; main(); "
              "assert not {'deepagents','langgraph','langchain'} & sys.modules.keys()")
    subprocess.run([sys.executable, "-I", "-c", script, "--case", "a", "--output", str(out)], check=True)
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["trace"][-1]["after"]["phase"] == "FINALIZE"


def test_identical_model_name_from_other_owner_or_batch():
    from radar5.legacy.domain_types import EventTarget
    h = provider()
    other = doc("export", "delivery", subject="A", owner="乙", event_scope="六月批次")
    s = with_sources(other)
    s.target_event = EventTarget(subject="A", predicate="delivery", owner="甲", event_scope="七月批次")
    citation = send(h, s, "read", target="export").receipt["spans"][0]["citation_id"]
    wrong = send(h, s, "submit", subject="A", predicate="delivery", owner="甲", citations=[citation])
    assert wrong.reason == "UNSUPPORTED_OWNER_OR_SCOPE" and not s.state["evidence"]
    valid = send(h, s, "submit", subject="A", predicate="delivery", owner="乙", citations=[citation])
    assert valid.allowed and valid.after.questions["Q2"] == "PARTIAL"
    assert valid.receipt["finding"]["event_scope"] == "六月批次"


def test_invalidated_finding_cannot_be_forwarded_to_review():
    h, s = provider(), sample()
    citation = send(h, s, "read", target="july").receipt["spans"][0]["citation_id"]
    assert send(h, s, "submit", subject="甲公司", predicate="delivery", citations=[citation]).allowed
    eid = s.results["Q2"].check.evidence_ids[0]
    s.state["evidence"][eid]["semantic_review"] = "HUMAN_REJECTED"
    assert h.assess(s).questions["Q2"] == "ERROR"
    assert not send(h, s, "stop").allowed
    result = h.finish(s, "MODEL_ENDED_WITHOUT_ACCEPTED_STOP")
    assert not result["facts"] and "Q2" not in result["results"]


def test_empty_search_changes_guidance_without_forcing_action():
    h, s = provider(), sample()
    miss = send(h, s, "search", target="no exact match")
    assert any("no exact match" in item for item in miss.after.suggestions)
    assert send(h, s, "read", target="march").allowed
    assert send(h, s, "search", target="甲公司").allowed


def test_rarity_rejects_subject_as_its_own_peer():
    h, s = provider(), with_sources(doc("self", "peer"))
    s.focal_subject = "甲"
    citation = send(h, s, "read", "Q3", target="self").receipt["spans"][0]["citation_id"]
    event = send(h, s, "submit", "Q3", subject="甲", predicate="peer", citations=[citation])
    assert event.reason == "DISTINCT_COMPARATOR_REQUIRED" and not s.state["evidence"]


def test_independent_search_and_read_budgets():
    h, s = provider(), sample()
    s.budget = Budget(max_history_searches=0, max_documents=1)
    assert send(h, s, "search", target="A").reason == "SEARCH_BUDGET_EXHAUSTED"
    assert send(h, s, "read", target="march").allowed
    rejected = send(h, s, "read", target="july")
    assert rejected.reason == "DOCUMENT_BUDGET_EXHAUSTED" and s.read_ids == {"march"}
    h, s = provider(), sample()
    s.budget = Budget(max_research_characters=1)
    rejected = send(h, s, "read", target="march")
    assert rejected.reason == "READ_BUDGET_EXHAUSTED"
    assert rejected.after.remaining_read_characters == 1 and not s.read_ids


def test_naming_b_without_exclusivity_leaves_a_unresolved():
    h, s = provider(), sample("b")
    annex = s.sources["annex"].model_copy(update={"text": "甲公司交付了 B 型，其他型号未披露。",
                                                 "excluded_subjects": []})
    s.sources["annex"] = annex
    exercise(h, s, "b")
    assert s.results["Q2"].subject == "B" and not s.results["Q2"].scoped_exclusions
    assert s.results["Q2"].check.status == "PARTIAL"
