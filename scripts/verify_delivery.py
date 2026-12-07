"""Check the two authorized loopback jobs, their memory and exact delivery replays."""
import json
from collections import Counter
from pathlib import Path
import sys

import httpx
import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent))
from local_radar import ARTICLES, ROOT, db_url, secret_values
from radar5.retrieval.connector import ConnectorClient
from radar5.domain.website_contracts import digest
from observe_local import snapshot


def verify():
    jobs = []
    drafts = []
    initial = snapshot()
    connector = ConnectorClient(base_url="http://127.0.0.1:18766/v1", token=secret_values()["connector"])
    try:
        with psycopg.connect(db_url("radar5_memory")) as memory, psycopg.connect(db_url("radar5_site")) as site:
            for article in ARTICLES:
                rows = memory.execute("SELECT id,input,result,delivery FROM radar5_jobs WHERE article_id=%s ORDER BY created_at", (str(article),)).fetchall()
                applied = [row for row in rows if row[3] == "APPLIED"]
                assert len(applied) == 1, article
                for job_id, _, result, status in rows:
                    if status != "draft":
                        continue
                    for db, sql in ((memory, "SELECT count(*) FROM radar5_facts WHERE job_id=%s"),
                                    (memory, "SELECT count(*) FROM radar5_questions WHERE job_id=%s"),
                                    (site, "SELECT count(*) FROM radar_analysis_results WHERE job_id=%s")):
                        assert db.execute(sql, (job_id,)).fetchone()[0] == 0
                    drafts.append(dict(article=article, job_id=job_id, reason=result["stop_reason"], calls=result["review"]["model_calls"], facts=0, questions=0, deliveries=0))
                job_id, payload, result, _ = applied[0]
                def receipt():
                    return site.execute("SELECT request_hash,result_json,apply_status,created_at FROM radar_analysis_results WHERE job_id=%s", (job_id,)).fetchall()
                def article_metadata():
                    return site.execute("SELECT full_text FROM content WHERE id=%s", (article,)).fetchone()[0]
                before, metadata = receipt(), article_metadata()
                assert len(before) == 1 and before[0][2] == "APPLIED"
                assert json.loads(before[0][1]) == result
                assert json.loads(metadata)["agent_decision"]["expert_job_id"] == job_id
                retry = httpx.post("http://127.0.0.1:18767/api/expert-agent/jobs/"+job_id+"/retry-save",trust_env=False).raise_for_status().json()
                assert retry["delivery"]["status"] == "APPLIED"
                replay = connector.save(dict(id=job_id,input=payload,result=result))
                assert replay == dict(job_id=job_id,apply_status="APPLIED",created=False)
                assert before == receipt() and metadata == article_metadata()
                review = result["review"]
                grades = review["evaluations"]
                last = grades[-1]
                assert last["result"] == "satisfied" and last["candidate_hash"] == review["candidate_hash"] == digest(review["candidate"])
                assert {c["name"][:2] for c in last["criteria"] if c["passed"]} == {"Q1","Q2","Q3","Q4","Q5"}
                trace = review["trace"]
                findings = memory.execute("SELECT body->>'statement' FROM radar5_facts WHERE job_id=%s ORDER BY id",(job_id,)).fetchall()
                jobs.append(dict(article=article,job_id=job_id,decision=result["decision"], calls=review["model_calls"],
                    tool_counts=dict(Counter(e["tool"] for e in trace if e.get("tool"))),
                    skill_paths=[e["skill_path"] for e in trace if e.get("skill_path")],
                    models=sorted({e["model"] for e in trace if e.get("model")}),
                    memory_job_ids=review.get("memory_job_ids"),initial_memory_kinds=review.get("initial_memory_kinds"),
                    evaluations=[e["result"] for e in grades], grading_run_id=last["grading_run_id"],
                    sources=result["source_count"],citations=list(result["references"]),q2=next(a["conclusion"] for a in result["final_answers"] if a["question"]=="Q2"),
                    facts=[r[0] for r in findings],receipt=replay, saved_report_equals_connector=True))
    finally:
        connector.close()
    assert snapshot() == initial, "Research, delivery or budget changed during replay"
    assert jobs[0]["job_id"] in jobs[1]["memory_job_ids"]
    assert "research_archive" in jobs[1]["initial_memory_kinds"]
    report = dict(scope="Dedicated loopback handoff site, two synthetic news articles, real model and PostgreSQL",jobs=jobs,drafts=drafts,after_replay=initial)
    (ROOT/"evidence"/"live-business.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    for j in jobs:
        print(j["article"],j["evaluations"],j["tool_counts"],"sources",j["sources"])
    print("Exact replay and cross-task recall verified.")


if __name__ == "__main__":
    verify()
