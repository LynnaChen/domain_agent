"""LangGraph coordinates the business transaction. The SDK runs the research loop."""
from typing_extensions import TypedDict
import httpx
from langgraph.graph import START, END, StateGraph
from radar5.agent.business_agent import research
from radar5.domain.business_types import Report
from radar5.domain.source import canonical_url
from radar5.retrieval.business_store import jobs
from radar5.domain.research_session import ResearchSession
from radar5.domain.website_contracts import public_result, digest


class Task(TypedDict, total=False):
    job_id: str
    session: object
    candidate: Report | None
    audit: dict
    result: dict


def delivery(store, connector, job_id):
    job = store.one(jobs.c.id, job_id)
    if job["state"] != "completed" or job["delivery"] not in {"pending","blocked"}:
        return job["delivery"]
    try:
        reply = connector.save(job)
        status = reply["apply_status"]
        if reply.get("job_id") != job_id or status not in {"APPLIED","ARTICLE_CHANGED","HUMAN_DECISION_PRESERVED"}:
            raise ValueError("UNEXPECTED_RECEIPT")
    except httpx.HTTPStatusError as exc:
        status = "pending" if exc.response.status_code >= 500 or exc.response.status_code in {408,429} else "blocked"
    except httpx.RequestError:
        status = "pending"
    except (KeyError, ValueError):
        status = "blocked"
    store.delivery(job_id, status)
    return status


def business_graph(store, connector, model, grader, *, web_search=None, page_reader=None,
                   max_calls=20, delivery_enabled=False, fallbacks=()):
    def initialize(state):
        job = store.one(jobs.c.id, state["job_id"])
        options = {"search":web_search}
        if page_reader:
            options["page_reader"] = page_reader
        return {"session":ResearchSession(job, store, connector, **options)}

    def investigate(state):
        report, review = research(state["session"], model, grader, limit=max_calls, fallbacks=fallbacks)
        return {"candidate":report, "audit":review}

    def verify(state):
        session, report, review = state["session"], state.get("candidate"), state["audit"]
        base = {"job_id":session.job["id"], "article_version":session.article["version"],
                "policy_bundle_id":session.job["input"]["policy_bundle_id"],
                "engine_version":"radar5-business-v1", "policy_hash":digest(session.job["policy"]),
                "review":review}
        if report:
            try:
                references = session.verify(report)
            except Exception as exc:
                review["error"] = str(exc) if type(exc) is ValueError else type(exc).__name__
                report = None
        if report is None:
            return {"candidate":None, "result":{**base, "run_status":"PARTIAL", "stop_reason":review["error"],
                                                "reason":review["error"], "requires_human_review":True}}
        abstain = report.decision == "ABSTAINED"
        result = public_result({"run_status":"COMPLETED", "outcome":"ABSTAINED" if abstain else "DECIDED",
            "decision":None if abstain else report.decision, "stop_reason":"REVIEWED",
            "assessment":{"final_answers":[a.model_dump() for a in report.answers],
                          "requires_human_review":abstain, "abstention_reason":report.reason}})
        names = ["新颖性","技术发展","稀缺性","技术关联","业务相关性"]
        lines = [session.article["title"], report.reason]
        for answer in sorted(report.answers, key=lambda a:a.question):
            lines.append(f"## {answer.question} {names[int(answer.question[1])-1]} · {answer.status}")
            lines.append(answer.conclusion)
            if answer.gap:
                lines.append("待查：" + answer.gap)
            for rid in answer.citations:
                ref = references[rid]
                lines.append(f"依据：{ref['title']} · 片段 {ref['paragraph'] + 1} · {ref['url']}\n「{ref['quote']}」")
        return {"result":{**base, **result, "reason":report.reason, "policy_clause_ids":report.policy_clause_ids,
            "references":references, "source_count":len({canonical_url(r["url"]) for r in references.values()}),
            "evidence":[{"quote":{"text":r["quote"]}, "url":r["url"], "version":r["version"]}
                        for r in references.values()], "summary_markdown":"\n\n".join(lines),
            "research":report.model_dump(mode="json")}}

    def consolidate(state):
        try:
            store.finish(state["job_id"], state["result"], state.get("candidate"))
        except (ValueError, LookupError) as exc:
            # Failed transaction rolled back memory and delivery; keep the candidate and its review.
            draft = {**state["result"], "run_status":"PARTIAL", "stop_reason":str(exc),
                     "reason":str(exc), "requires_human_review":True}
            store.finish(state["job_id"],draft)
            return {"candidate":None,"result":draft}
        return {}

    def send(state):
        delivery(store, connector, state["job_id"])
        return {}

    graph = StateGraph(Task)
    for name, op in [("initialize",initialize),("research",investigate),("verify",verify),
                     ("consolidate",consolidate),("deliver",send)]:
        graph.add_node(name, op)
    graph.add_edge(START,"initialize")
    graph.add_edge("initialize","research")
    graph.add_edge("research","verify")
    graph.add_edge("verify","consolidate")
    graph.add_conditional_edges("consolidate",lambda s:"deliver" if delivery_enabled and s.get("candidate") else END)
    graph.add_edge("deliver",END)
    return graph.compile()
