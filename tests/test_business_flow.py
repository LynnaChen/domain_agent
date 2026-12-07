"""Fixed models, real Deep Agents/Rubric/LangGraph/HTTP API; no remote credentials."""
import json
import time
from threading import Barrier, Lock
from importlib.resources import files
import httpx
import pytest
from anyio.from_thread import start_blocking_portal
from functools import partial
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from sqlalchemy import func, select
from radar5.api.business_api import create_app
from radar5.retrieval.business_store import facts, questions, jobs, relations, RadarStore
from radar5.retrieval.connector import ConnectorClient
from radar5.legacy.probe_model import ScriptedModel
from radar5.domain.website_contracts import digest

TOKEN = "local-test-token-not-for-production"
HEADERS = {"X-Expert-Token": TOKEN}
POLICY = {"bundle_id":"radar-policy-20261030-v1","business_policy":{"clauses":[
    {"clause_id":"liquid","text":"关注有原文支持的液冷发展节点。"}]},"decision_policy":{"clauses":[]}}


def article(index, title, body, month):
    material = {"title":title,"text":body,"url":f"https://example.test/news/{index}"}
    return {**material,"content_id":index,"version":digest(material),"body_kind":"full_text",
            "published_at":f"2026-{month}-01T00:00:00+00:00","observed_at":None}


class LocalHTTP:
    def __init__(self, july):
        self.articles = {1:article(1,"甲公司三月公告","甲公司的 A 冷板已送样。","03"),
                         2:article(2,"甲公司七月新闻",july,"07")}
        self.sent = []
        self.drop = False
        self.status = "APPLIED"

    def handle(self, request):
        path = request.url.path
        if path.endswith("/feedback-rules"):
            return httpx.Response(200,json={"rules":[]})
        if "/articles/" in path:
            item = self.articles[int(path.rsplit("/",1)[1])]
            return httpx.Response(200,json={"article":item,"feedback":[],"feedback_revision":"9"*64})
        if "/analysis-results/" in path:
            self.sent.append(request.content)
            if self.drop:
                self.drop = False
                raise httpx.ReadError("Lost response",request=request)
            return httpx.Response(200,json={"job_id":path.rsplit("/",1)[1],"apply_status":self.status})
        if path.endswith("/history/search"):
            a = self.articles[1]
            return httpx.Response(200,json={"documents":[{"source_id":f"kg:content:1@{a['version']}",
                 "title":a["title"],"url":a["url"],"text":a["text"],"origin":"DATABASE","published_at":a["published_at"]}]})
        raise AssertionError(path)


class Worker(ScriptedModel):
    read_results: list[dict] = []
    mode: str = "ok"
    def _generate(self,messages,stop=None,run_manager=None,**kwargs):
        task = next(json.loads(m.text) for m in messages if isinstance(m,HumanMessage) and m.text.startswith("{"))
        page = task["first_page"]["spans"][0]
        self.received.append(task)
        if self.mode == "unknown_policy":
            replies = [m.text for m in messages if isinstance(m, ToolMessage) and m.name == "read_policy"]
            if not replies:
                call = dict(name="read_policy", args={"clause_id":"wrong"}, id="bad-clause")
                return ChatResult(generations=[ChatGeneration(message=AIMessage(content="", tool_calls=[call]))])
            self.read_results.append({"policy": replies[-1]})
        if self.mode == "parallel_read":
            self.read_results.extend(json.loads(m.text) for m in messages if isinstance(m, ToolMessage)
                                     and m.name == "read_source" and m.status == "success")
        if self.mode == "parallel_read" and not any(isinstance(m,ToolMessage) and m.name == "read_source" for m in messages):
            urls = page["quote"].split()[-3:]
            answer = AIMessage(content="", tool_calls=[dict(name="read_source", args={"source": url},
                id=f"page-{n}") for n, url in enumerate(urls)])
        elif self.mode not in {"preloaded", "parallel_read"} and not any(
                isinstance(m,ToolMessage) and m.name == "read_file" for m in messages):
            answer = AIMessage(content="",tool_calls=[dict(name="read_file",
                args={"file_path":"/skills/radar-research/SKILL.md"},id="skill")])
        elif "七月" in task["article"] and not any(isinstance(m,ToolMessage) and m.name=="graphrag_search" for m in messages):
            answer = AIMessage(content="",tool_calls=[dict(name="graphrag_search",args={"entity":"A"},id="graph")])
        else:
            ref = page["citation_id"] if self.mode != "badcite" else "R-forged"
            text = page["quote"]
            march = "三月" in task["article"]
            subject = "A" if march or "交付 A" in text else "B" if "B" in text else "甲公司"
            if self.mode == "revise" and not any(getattr(m,"name","") == "rubric_grader" or
                    ("revise" in m.text.lower() and isinstance(m,HumanMessage)) for m in messages[2:]):
                text = "A 已批量交付"
            claim = dict(owner="甲公司",subject=subject,event="送样" if march else "交付",
                scope=task["article"],statement=text,citations=[ref],related_entity="甲公司" if subject!="甲公司" else "")
            answers = [dict(question=f"Q{i}",status="ANSWERED" if i==2 else "INSUFFICIENT",
                            conclusion=text if i==2 else "资料不足",gap="" if i==2 else "待补充来源",
                            citations=[ref] if i==2 else []) for i in range(1,6)]
            pending = [a for a in task["history"] if a["kind"]=="open_question"]
            report = dict(answers=answers,decision="ABSTAINED",reason="政策条件未完全证实",
                policy_clause_ids=["liquid"],facts=[claim],open_questions=[
                dict(owner="甲公司",subject="A",event="交付",question="A 是否交付？",criterion="具名交付清单")] if march else [],
                resolutions=[{"question_id":pending[0]["id"],"fact_index":0}] if pending and subject=="A" and not march else [])
            if self.mode == "repair_refs" and not any(
                    isinstance(m, HumanMessage) and "CITATION_NOT_READ" in m.text for m in messages):
                report["facts"][0]["citations"] = ["R-unread"]
                report["reason"] = "依据 liquid 条款"
                report["policy_clause_ids"] = []
                report["decision"] = "TRACK"
            if self.mode == "bad_resolution" and not any(
                    isinstance(m, HumanMessage) and "UNKNOWN_RESOLUTION_BASIS" in m.text for m in messages):
                report["resolutions"] = [{"question_id": "Q1", "fact_index": 9}]
            if self.mode == "long_report":
                report["reason"] = "依据 liquid 条款；" + ("详细核验说明" * 700)
            output = json.dumps(report, ensure_ascii=False)
            if self.mode == "wrapped":
                output = "好的，修正后的报告如下：\n" + output + "\n以上是本次报告。"
            if self.mode == "dsml" and any(getattr(m,"name",None) == "rubric_grader" for m in messages):
                if not any(isinstance(m, HumanMessage) and "RAW_TOOL_MARKUP" in m.text for m in messages):
                    output = "<｜DSML｜function_calls><｜DSML｜invoke name='read_source'>"
            answer = AIMessage(content=output)
        return ChatResult(generations=[ChatGeneration(message=answer)])


class Grader(ScriptedModel):
    mode: str = "pass"
    def _generate(self,messages,stop=None,run_manager=None,**kwargs):
        import re
        wire = [m.text for m in messages if isinstance(m, HumanMessage)]
        transcript = "".join(part.partition("\n")[2] for part in wire)
        self.received.append({"transcript": transcript, "wire": wire})
        if self.mode == "unknown_policy":
            replies = [m.text for m in messages if isinstance(m, ToolMessage) and m.name == "check_policy"]
            if not replies:
                call = dict(name="check_policy", args={"clause_id":"typo"}, id="bad-grader-clause")
                return ChatResult(generations=[ChatGeneration(message=AIMessage(content="", tool_calls=[call]))])
            self.received[-1]["policy"] = replies[-1]
        if self.mode == "error":
            raise RuntimeError("Fixed grader error")
        if self.mode == "spend" or (self.mode != "direct" and not any(isinstance(m,ToolMessage) for m in messages)):
            ref = re.search(r"R-[0-9a-f]{32}", transcript)
            if ref:
                answer = AIMessage(content="",tool_calls=[dict(name="verify_citation",
                    args={"citation_id":ref[0]},id="verify")])
                return ChatResult(generations=[ChatGeneration(message=answer)])
        revise = self.mode == "fail" or (self.mode == "once" and len(self.received)<=2)
        criteria = [{"name":f"Q{i} evidence","passed":not (i==2 and revise)} for i in range(1,6)]
        if revise:
            criteria[1]["gap"]="Undisclosed model: revise the company/product attribution."
        args = {"result":"needs_revision" if revise else "satisfied","explanation":"仅核对附带原文", "criteria":criteria}
        msg = AIMessage(content="",tool_calls=[dict(name="GraderResponse",args=args,id="verdict")])
        return ChatResult(generations=[ChatGeneration(message=msg)])


@pytest.fixture(scope="module", autouse=True)
def asgi_portal():
    # Create the Windows event-loop wakeup socket before the per-test network guard.
    global portal
    with start_blocking_portal() as portal:
        yield


class InProcessClient:
    def __init__(self, app):
        self.lifecycle = app.router.lifespan_context(app)
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test")

    def __enter__(self):
        portal.call(self.lifecycle.__aenter__)
        return self

    def __exit__(self, *exc):
        portal.call(self.http.aclose)
        portal.call(self.lifecycle.__aexit__, *exc)

    def post(self, path, **kwargs):
        return portal.call(partial(self.http.post, path, **kwargs))

    def get(self, path, **kwargs):
        return portal.call(partial(self.http.get, path, **kwargs))


def setup(tmp_path, *, july="甲公司的液冷设备已交付，型号未披露。", mode="ok",grade="pass",budget=20):
    store = RadarStore("sqlite:///"+(tmp_path/"radar.sqlite").as_posix())
    http = LocalHTTP(july)
    bridge = ConnectorClient(httpx.Client(transport=httpx.MockTransport(http.handle)),base_url="https://connector/v1",token=TOKEN)
    worker, grader = Worker(mode=mode), Grader(mode=grade)
    app = create_app(store,bridge,{POLICY["bundle_id"]:POLICY},worker,grader,token=TOKEN,
                     start_worker=False,delivery_enabled=True,max_calls=budget)
    return InProcessClient(app),app,store,http,worker,grader


def run(client,app,index):
    resp = client.post("/v1/jobs",headers=HEADERS,json={"content_id":index,"request_id":f"test-request-{index}"})
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["id"]
    app.state.process_job(job_id)
    return client.get(f"/v1/jobs/{job_id}/result",headers=HEADERS).json()


@pytest.mark.parametrize("july,subject,closed",[
    ("甲公司的液冷设备批量交付，未说明型号。","甲公司",False), ("甲公司确认交付 A 冷板。","A",True),
    ("甲公司确认交付 B 冷板，其他型号未披露。","B",False), ("甲公司本批次唯一型号为 B 冷板。","B",False)])
def test_two_articles_and_exact_delivery_retry(tmp_path,july,subject,closed):
    client,app,store,http,worker,grader = setup(tmp_path,july=july)
    with client:
        first = run(client,app,1)
        assert first["status"]=="completed", first["result"]
        assert first["result"]["review"]["evaluations"][-1]["result"]=="satisfied"
        http.drop = True
        second = run(client,app,2)
        assert second["status"]=="completed", second["result"]
        assert second["result"]["research"]["facts"][0]["subject"]==subject
        assert any(i["kind"]=="research_archive" for i in worker.received[-1]["history"])
        with store.engine.connect() as db:
            assert bool(db.scalar(select(questions.c.resolution))) == closed
            assert db.scalar(select(func.count()).select_from(facts))==2
        assert second["delivery"]["status"]=="pending"
        calls = len(worker.received)
        retry = client.post(f"/v1/jobs/{second['id']}/retry-save",headers=HEADERS)
        assert retry.json()["delivery"]["status"]=="APPLIED"
        assert http.sent[-1]==http.sent[-2] and len(worker.received)==calls
        assert second["result"]["review"]["model_calls"] > 2


@pytest.mark.parametrize("mode,grade,budget",[
    ("badcite","pass",20), ("ok","fail",20), ("ok","error",20), ("ok","pass",1)])
def test_drafts_do_not_publish(tmp_path,mode,grade,budget):
    client,app,store,http,_,grader = setup(tmp_path,mode=mode,grade=grade,budget=budget)
    with client:
        result = run(client,app,1)
        assert result["status"]=="failed" and result["result"]["stop_reason"] and not http.sent
        with store.engine.connect() as db:
            assert db.scalar(select(func.count()).select_from(facts))==0
        if grade=="fail":
            assert result["result"]["review"]["evaluations"][-1]["result"]=="max_iterations_reached"
        if mode == "badcite":
            assert not grader.received
            assert result["result"]["stop_reason"] == "PREFLIGHT_UNRESOLVED:research"


def test_preflight_repairs_before_paid_review(tmp_path):
    client,app,_,_,_,grader = setup(tmp_path, mode="repair_refs")
    with client:
        result = run(client,app,1)
    assert result["status"] == "completed", result["result"]
    audit = result["result"]["review"]
    checks = [x for x in audit["trace"] if "preflight" in x]
    assert [x["preflight"] for x in checks] == ["repair","passed"]
    assert set(checks[0]["issues"]) == {"reason: POLICY_NOT_LISTED liquid",
                                       "A decision requires an authoritative policy clause",
                                       "facts[0].citations[0]: CITATION_NOT_READ R-unread"}
    assert checks[1]["candidate_hash"] == audit["evaluations"][0]["candidate_hash"]
    assert audit["phase_calls"]["research"] == 3
    assert audit["phase_calls"]["first_review"] == len(grader.received) == 2


def test_grader_cannot_spend_revision_reserve(tmp_path):
    client,app,store,http,_,grader = setup(tmp_path, grade="spend")
    with client:
        result = run(client,app,1)
    assert result["status"] == "failed"
    audit = result["result"]["review"]
    assert audit["error"] == "MODEL_BUDGET_EXHAUSTED:first_review"
    assert audit["model_calls"] == audit["phase_ceilings"]["first_review"] == 13
    assert audit["phase_calls"]["first_review"] == len(grader.received)
    assert not http.sent
    with store.engine.connect() as db:
        assert db.scalar(select(func.count()).select_from(facts)) == 0


def test_revision_binds_last_report_and_preserves_human_decision(tmp_path):
    client,app,store,http,worker,grader = setup(tmp_path,mode="revise",grade="once")
    http.status="HUMAN_DECISION_PRESERVED"
    with client:
        result = run(client,app,1)
        assert result["delivery"]["status"]=="HUMAN_DECISION_PRESERVED",result["result"]
        review = result["result"]["review"]
        assert [g["result"] for g in review["evaluations"]]==["needs_revision","satisfied"]
        assert all(review["phase_calls"].values())
        assert sum(review["phase_calls"].values()) == review["model_calls"] <= 20
        assert review["candidate_hash"]==review["evaluations"][-1]["candidate_hash"]
        assert review["candidate_hash"] != review["evaluations"][0]["candidate_hash"]
        assert result["result"]["research"]["facts"][0]["statement"] == "甲公司的 A 冷板已送样。"
        assert len(worker.received)>=3


def test_preflight_catches_bad_resolutions_before_review(tmp_path):
    client, app, store, _, _, grader = setup(tmp_path, mode="bad_resolution")
    with client:
        result = run(client, app, 1)
    assert result["status"] == "completed", result["result"]
    audit = result["result"]["review"]
    checks = [x for x in audit["trace"] if "preflight" in x]
    assert [x["preflight"] for x in checks] == ["repair", "passed"]
    assert any("resolutions[0].question_id: UNKNOWN_RESOLUTION_BASIS Q1" in i for i in checks[0]["issues"])
    assert any("resolutions[0].fact_index: UNKNOWN_RESOLUTION_BASIS 9" in i for i in checks[0]["issues"])
    assert len(grader.received) == 2
    with store.engine.connect() as db:
        assert db.scalar(select(func.count()).select_from(facts)) == 1


def test_long_report_labels_segments_and_verified_clauses_for_grader(tmp_path):
    client, app, _, _, _, grader = setup(tmp_path, mode="long_report")
    with client:
        result = run(client, app, 1)
    assert result["status"] == "completed", result["result"]
    transcript = grader.received[0]["transcript"]
    assert "[程序预检已通过]" in transcript
    assert POLICY["bundle_id"] in transcript
    assert "liquid" in transcript
    assert "[候选报告第 1/" in transcript
    assert "[候选报告第 2/" in transcript


def test_skill_and_complete_evidence_reach_real_sdk_without_tool_roundtrips(tmp_path, monkeypatch):
    clause = "冻结条款<仅供核对>。" * 1200 + "最终条款"
    monkeypatch.setitem(POLICY["business_policy"]["clauses"][0], "text", clause)
    client, app, _, _, worker, grader = setup(tmp_path, mode="preloaded", grade="direct")
    with client:
        result = run(client, app, 1)
    assert result["status"] == "completed", result
    task, = worker.received
    root = files("radar5") / "skills" / "radar-research"
    paths = ["SKILL.md", *("methods/" + name + ".md" for name in
             ("common", "novelty", "dynamics", "rarity", "connections", "business_relevance"))]
    assert task["radar_research_skill"] == {p:root.joinpath(*p.split("/")).read_text(encoding="utf-8-sig") for p in paths}
    review = result["result"]["review"]
    assert review["phase_calls"]["first_review"] == 1 and review["tool_calls"] == 0
    assert review["evaluations"][0]["result"] == "satisfied"
    request, = grader.received
    assert max(map(len, request["wire"])) < 3500
    packet = json.loads("".join(m.partition("\n")[2] for m in request["wire"] if m.startswith("[只读证据附件")))
    assert packet["clauses"] == {"liquid": clause}
    assert packet["citations"] == result["result"]["references"]
    assert all(v["quote"] == "甲公司的 A 冷板已送样。" for v in packet["citations"].values())


def test_parallel_read_tools_overlap_and_register_every_reference(tmp_path):
    from radar5.domain.source import SourceDocument
    urls = [f"https://example.test/attachment/{n}" for n in range(3)]
    gate = Barrier(3, timeout=4)
    timings = {}
    guard = Lock()

    def slow(url):
        start = time.monotonic()
        gate.wait()
        time.sleep(0.3)
        with guard:
            timings[url] = (start, time.monotonic())
        return SourceDocument(source_id=url, title=url, url=url, text="Evidence " + url, origin="WEB")

    store = RadarStore("sqlite:///" + (tmp_path / "reads.sqlite").as_posix())
    http = LocalHTTP("七月")
    http.articles[1] = article(1, "甲公司三月公告", "甲公司的 A 冷板已送样。 " + " ".join(urls), "03")
    bridge = ConnectorClient(httpx.Client(transport=httpx.MockTransport(http.handle)),base_url="https://connector/v1",token=TOKEN)
    worker = Worker(mode="parallel_read")
    app = create_app(store,bridge,{POLICY["bundle_id"]:POLICY},worker,Grader(mode="direct"), token=TOKEN,
                     start_worker=False, page_reader=slow)
    with InProcessClient(app) as client:
        result = run(client, app, 1)
    assert result["status"] == "completed", result
    assert set(timings) == set(urls)
    starts, ends = zip(*timings.values())
    assert max(ends) - min(starts) < 0.8
    assert len(worker.received) == 2
    refs = [result["spans"][0] for result in worker.read_results]
    assert len({ref["citation_id"] for ref in refs}) == len({ref["source"] for ref in refs}) == 3
    assert {ref["url"] for ref in refs} == set(urls)
    assert sum(x.get("settled") == "read_source" and x["status"] == "success"
               for x in result["result"]["review"]["trace"]) == 3


def test_two_worker_jobs_overlap_and_commit_once(tmp_path, monkeypatch):
    from collections import Counter
    from radar5.retrieval.business_store import call_limits
    monkeypatch.setenv("RADAR_INDEX_MODE", "off")
    monkeypatch.delenv("RADAR_WORKER_CONCURRENCY", raising=False)
    monkeypatch.setenv("RADAR_ARTICLE_LIFETIME_CALLS", "20")
    store = RadarStore("sqlite:///" + (tmp_path / "workers.sqlite").as_posix())
    http = LocalHTTP("七月新闻")
    bridge = ConnectorClient(httpx.Client(transport=httpx.MockTransport(http.handle)),base_url="https://connector/v1",token=TOKEN)
    gate, guard, claimed = Barrier(2, timeout=8), Lock(), []
    original = store.claim

    def claim(job_id):
        won = original(job_id)
        if won:
            with guard:
                claimed.append(job_id)
            gate.wait()
        return won

    monkeypatch.setattr(store, "claim", claim)
    app = create_app(store,bridge,{POLICY["bundle_id"]:POLICY},Worker(mode="preloaded"),Grader(mode="direct"),
                     token=TOKEN, lock_dir=tmp_path)
    with InProcessClient(app) as client:
        ids = [client.post("/v1/jobs", headers=HEADERS, json={"content_id":i,
               "request_id":f"worker-job-{i}"}).json()["id"] for i in [1,2]]
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if all(store.one(jobs.c.id, j)["state"] == "completed" for j in ids):
                break
            time.sleep(.05)
        results = [store.one(jobs.c.id, j) for j in ids]
        assert [r["state"] for r in results] == ["completed"] * 2, results
        assert Counter(claimed) == Counter(ids)
        with store.engine.connect() as db:
            assert dict(db.execute(select(call_limits.c.article_id, call_limits.c.calls)).all()) == {
                r["article_id"]:r["result"]["review"]["model_calls"] for r in results}
            assert db.scalar(select(func.count()).select_from(facts)) == 2

@pytest.mark.parametrize("configured", ["0", "5", "invalid"])
def test_worker_rejects_invalid_concurrency(monkeypatch, configured):
    from radar5.api.worker_lock import worker_concurrency
    monkeypatch.setenv("RADAR_WORKER_CONCURRENCY", configured)
    with pytest.raises(ValueError, match="1 to 4"):
        worker_concurrency()

def test_dsml_in_revision_is_repaired_and_saved(tmp_path):
    client, app, store, _, _, _ = setup(tmp_path, mode="dsml", grade="once")
    with client:
        job = run(client, app, 1)
    assert job["delivery"]["status"] == "APPLIED", job
    review = job["result"]["review"]
    assert review["phase_ceilings"] == {"research":10,"first_review":13,"revision":17,"final_review":20}
    repair, = [event for event in review["trace"] if event.get("preflight") == "repair"]
    assert repair["phase"] == "revision" and "RAW_TOOL_MARKUP" in repair["issues"][0]
    assert [g["result"] for g in review["evaluations"]] == ["needs_revision", "satisfied"]
    with store.engine.connect() as db:
        assert db.scalar(select(func.count()).select_from(facts)) == 1


def test_bad_policy_ids_return_full_frozen_catalog(tmp_path, monkeypatch):
    clauses = [{"clause_id":"liquid","text":"正文" * 800 + "全文结束"},
               {"clause_id":"another", "text":"政策二"}]
    monkeypatch.setitem(POLICY["business_policy"], "clauses", clauses)
    client, app, _, _, worker, grader = setup(tmp_path, mode="unknown_policy", grade="unknown_policy")
    with client:
        job = run(client, app, 1)
    assert job["delivery"]["status"] == "APPLIED", job
    assert worker.received[0]["clauses"] == {c["clause_id"]:c["text"] for c in clauses}
    for reply in [worker.read_results[-1]["policy"], grader.received[-1]["policy"]]:
        assert reply.startswith("UNKNOWN_CLAUSE:")
        assert json.loads(reply.split("Valid clause_ids: ")[1]) == ["another","liquid"]


def test_wrapped_report_binds_only_graded_json(tmp_path):
    from radar5.domain.business_types import Report
    client, app, _, _, _, grader = setup(tmp_path, mode="wrapped", grade="direct")
    with client:
        job = run(client, app, 1)
    assert job["status"] == "completed", job
    result = job["result"]
    review = result["review"]
    canonical = Report.model_validate(result["research"]).model_dump_json()
    checked, = [e for e in review["trace"] if e.get("preflight") == "passed"]
    assert review["candidate"] == canonical
    assert digest(canonical) == checked["candidate_hash"] == review["candidate_hash"] == review["evaluations"][0]["candidate_hash"]
    assert canonical in grader.received[0]["transcript"] and "好的，修正后的报告如下" not in grader.received[0]["transcript"]


def test_standard_api_active_conflict_and_replay(tmp_path):
    client, app, store, _, _, _ = setup(tmp_path)
    def submit(rid):
        return client.post("/v1/jobs", headers=HEADERS, json={"content_id":1, "request_id":rid})
    with client:
        first = submit("original-request").json()
        assert submit("second-request").status_code == 409
        assert store.claim(first["id"])
        assert submit("second-request").status_code == 409
        assert submit("original-request").json()["created"] is False
        store.finish(first["id"], {"run_status":"PARTIAL"})
        assert submit("second-request").json()["created"] is True
