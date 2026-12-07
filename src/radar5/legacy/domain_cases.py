"""Bounded, annotated inputs for offline P1 acceptance. No source labels come from the model."""
import json
from importlib.resources import files
from radar5.domain.contracts import QUESTION_DIMENSIONS, QuestionPlan, ResearchQuestion
from radar5.legacy.domain_types import Budget, EventTarget, Passage, ResearchMove
from radar5.legacy.harness import Session


def proposal(action, qid="Q2", gap="七月交付的型号仍需核实", revision=1, **fields):
    return ResearchMove(question={"question_id": qid, "revision": revision},
                        action=action, gap=gap, **fields)


def sample(case="company", max_calls=20):
    spec = json.loads(files("radar5").joinpath("domain/radar_spec.json").read_text(encoding="utf-8-sig"))
    questions = []
    for qid, dim in QUESTION_DIMENSIONS.items():
        item = spec["dimensions"][dim.value]
        questions.append(ResearchQuestion(question_id=qid, dimension=dim,
            question="七月交付是否点名 A 冷板？" if qid == "Q2" else item["general_question"],
            article_relation="甲公司的液冷新闻", required_evidence=item["required_evidence"],
            retrieval_reason="按问题回查可核验原文"))
    docs = [
        Passage(document_id="march", text="三月公告：甲公司的 A 冷板已送样。", origin="DATABASE",
                published_at="2026-03-03T00:00:00+00:00", subject="A", predicate="sampling",
                owner="甲公司", event_scope="甲公司三月送样"),
        Passage(document_id="july", text="七月新闻：甲公司的液冷产品已批量交付。", origin="CURRENT",
                subject="甲公司", predicate="delivery", owner="甲公司", event_scope="甲公司七月交付批次")]
    critical = []
    if case in {"a", "b", "unread"}:
        product = "B" if case == "b" else "A"
        docs.append(Passage(document_id="annex", text=f"甲公司七月交付清单：本批次唯一型号为 {product} 冷板。",
                            origin="CURRENT", owner="甲公司", subject=product, predicate="delivery", event_scope="甲公司七月交付批次",
                            excluded_subjects=["A"] if case == "b" else []))
        critical.append("annex")
    return Session(QuestionPlan(article_type="product", questions=questions), docs,
                   Budget(max_model_calls=3 if case == "budget" else max_calls), critical,
                   EventTarget(subject="A", predicate="delivery", owner="甲公司", event_scope="甲公司七月交付批次"),
                   focal_subject="甲公司")


def exercise(provider, session, case):
    def send(move):
        return provider.step(session, move, call_id=f"case-{len(session.events) + 1}")
    def read(doc):
        event = send(proposal("read", target=doc))
        return event.receipt["spans"][0]["citation_id"]
    def submit(subject, predicate, ref):
        return send(proposal("submit", subject=subject, predicate=predicate, citations=[ref],
                             hypothesis=f"核查 {subject} 的 {predicate} 事件"))
    if case == "budget":
        send(proposal("search", target="冷板"))
        send(proposal("read", target="march"))
    elif case != "insufficient":
        submit("A", "sampling", read("march"))
        july = read("july")
        submit("甲公司", "delivery", july)
        submit("A", "delivery", "R-invented" if case == "bad-citation" else july)
        if case in {"a", "b"}:
            ref = read("annex")
            submit("A", "delivery", ref)
            if case == "b":
                submit("B", "delivery", ref)
        elif case != "bad-citation":
            submit("甲公司", "delivery", july)
    for qid in QUESTION_DIMENSIONS:
        if case != "budget" and qid not in session.results:
            send(proposal("defer", qid, gap=session.state["questions"][qid]["required_evidence"][0]))
    send(proposal("stop", gap="申请按当前证据收尾"))
    return provider.assess(session)
