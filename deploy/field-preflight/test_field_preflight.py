"""Run against the staged field adapter, native SDK, and deterministic models."""
from sqlalchemy import select
from unittest.mock import patch

from compat.connector import Session, deliver
from compat.store import audit
from radar5.agent import business_flow
from radar5.retrieval.business_store import jobs
from radar5.domain.website_contracts import digest
import test_compat as field
from test_business_flow import Grader, Worker


class FieldPreflightTest(field.unittest.TestCase):
    setUp = field.CompatTests.setUp
    tearDown = field.CompatTests.tearDown

    def exercise(self, mode, grade):
        self.policy["business_policy"]["clauses"] = [{"clause_id": "liquid", "text": "fixture"}]
        job_id = field.CompatTests.submit(self).json()["id"]
        self.store.claim(job_id)
        with patch.object(business_flow, "ResearchSession", Session), patch.object(business_flow, "delivery", deliver):
            graph = business_flow.business_graph(self.store, self.connector, Worker(mode=mode),
                                                Grader(mode=grade), delivery_enabled=True)
            graph.invoke({"job_id": job_id})
        job = self.store.one(jobs.c.id, job_id)
        with self.store.engine.connect() as db:
            rows = list(db.scalars(select(audit.c.details).where(
                audit.c.target == job_id, audit.c.action == "candidate_preflight").order_by(audit.c.created_at)))
        for snapshot in rows:
            self.assertEqual(digest(snapshot["candidate"]), snapshot["candidate_hash"])
            self.assertTrue(snapshot["references"])
            self.assertEqual(snapshot["article_version"], job["input"]["article"]["version"])
        return job, rows

    def test_repair_then_regrade(self):
        job, rows = self.exercise("repair_refs", "once")
        self.assertEqual(job["delivery"], "STORED_RESEARCH", job["result"].get("stop_reason"))
        self.assertEqual([r["preflight"] for r in rows], ["repair", "passed", "passed"])
        self.assertEqual([r["phase"] for r in rows], ["research", "research", "revision"])
        grades = job["result"]["review"]["evaluations"]
        self.assertEqual([g["candidate_hash"] for g in grades], [r["candidate_hash"] for r in rows[1:]])
        self.assertEqual(len(self.connector.saved), 1)

    def test_failed_review_preserves_input(self):
        job, rows = self.exercise("ok", "spend")
        self.assertEqual(job["delivery"], "draft")
        self.assertEqual(job["result"]["stop_reason"], "MODEL_BUDGET_EXHAUSTED:first_review")
        self.assertEqual(len(rows), 1)
        self.assertEqual(self.connector.saved, [])

    def test_field_worker_pool_claims_two_jobs_once(self):
        import time
        from threading import Barrier, Lock
        from compat.app import create_app
        gate, mutex, claimed = Barrier(2, timeout=8), Lock(), []
        field_jobs = [field.CompatTests.submit(self, rid=f"request-{cid}-worker", cid=cid).json()["id"]
                      for cid in (1, 2)]

        def runner(job_id):
            with mutex:
                claimed.append(job_id)
            gate.wait()
            assert self.store.reserve_calls(self.store.one(jobs.c.id, job_id)["article_id"], 1)
            self.store.finish(job_id, {"run_status":"PARTIAL", "stop_reason":"fixture"})

        with patch.dict("os.environ", {"RADAR_INDEX_MODE":"off", "RADAR_WORKER_CONCURRENCY":"2",
                                       "RADAR_ARTICLE_LIFETIME_CALLS":"1"}):
            app = create_app(self.store, self.connector, {"p":self.policy}, field.TOKEN, runner=runner,
                             lock_dir=self.tmp.name)
            with field.TestClient(app) as client:
                self.assertEqual(client.get("/health").json()["version"], "0.6.1")
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    if all(self.store.one(jobs.c.id, j)["state"] == "failed" for j in field_jobs):
                        break
                    time.sleep(.05)
                self.assertCountEqual(claimed, field_jobs)
                for cid, job_id in enumerate(field_jobs, 1):
                    self.assertEqual(self.store.one(jobs.c.id, job_id)["result"]["stop_reason"], "fixture")
                    self.assertFalse(self.store.reserve_calls(cid, 1))

    def test_interrupted_briefing_releases_signature_on_restart(self):
        from compat.app import create_app
        from radar5.retrieval.briefing_store import BriefingStore, briefings
        store = BriefingStore(self.store.engine)
        store.initialize()
        row, created = store.submit(["CPO"])
        self.assertTrue(created)
        with patch.dict("os.environ", {"RADAR_INDEX_MODE":"off"}):
            app = create_app(self.store, self.connector, {"p":self.policy}, field.TOKEN,
                             runner=lambda job_id: None, lock_dir=self.tmp.name)
            with field.TestClient(app):
                with self.store.engine.connect() as db:
                    recovered = db.execute(select(briefings).where(briefings.c.id == row["id"])).mappings().one()
                self.assertEqual(recovered["state"], "draft")
                self.assertEqual(recovered["result"]["stop_reason"], "WORKER_RESTARTED")
                self.assertTrue(store.submit(["CPO"])[1])

    def test_field_grader_model_is_independently_configurable(self):
        import json
        from pathlib import Path
        from compat.app import application
        Path(self.tmp.name, "policy.json").write_text(json.dumps(self.policy), encoding="utf-8")
        env = {"AGENT_POLICY_DIR":self.tmp.name, "RADAR_MEMORY_DATABASE_URL":"postgresql+psycopg://unused",
               "CONNECTOR_URL":"https://unused.test", "CONNECTOR_TOKEN":"unused",
               "RADAR_LLM_API_KEY":"offline-test", "RADAR_LLM_BASE_URL":"https://unused.test",
               "EXPERT_SHARED_TOKEN":field.TOKEN, "RADAR_LLM_MODEL":"research"}
        with patch("compat.app.Store"), patch("compat.app.Connector"), patch("compat.app.create_app") as create:
            for configured, expected in (("", "research"), ("grader-fast", "grader-fast")):
                with patch.dict("os.environ", {**env, "RADAR_GRADER_MODEL":configured}):
                    application()
                self.assertEqual(create.call_args.args[4].model_name, "research")
                self.assertEqual(create.call_args.args[5].model_name, expected)


    def test_field_concurrent_alias_and_new_version_do_not_duplicate_job(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from compat.store import Store
        from radar5.retrieval.business_store import jobs
        from radar5.domain.website_contracts import digest
        from sqlalchemy import func
        stores = [self.store, Store(self.store.engine.url)]
        gate = Barrier(2, timeout=5)
        def submit(n):
            data = self.connector.snapshot(1)
            gate.wait()
            return stores[n].submit(dict(**data,policy_bundle_id="p",request_id=f"parallel-{n}"), self.policy)
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(submit, [0,1]))
            job_id = results[0][0]["id"]
            self.assertEqual(results[1][0]["id"], job_id)
            self.assertEqual(sum(created for _,created in results), 1)
            self.assertTrue(self.store.claim(job_id))
            updated = self.connector.values[1]
            updated["text"] = "Updated content during research"
            updated["version"] = digest({k:updated[k] for k in ("title", "url", "text")})
            response = field.CompatTests.submit(self, rid="different-version")
            self.assertEqual(response.status_code,409)
            self.assertEqual(response.json()["detail"], "ARTICLE_RESEARCH_IN_PROGRESS")
            for n in range(2):
                replay = field.CompatTests.submit(self,rid=f"parallel-{n}").json()
                self.assertEqual((replay["id"], replay["created"]), (job_id, False))
            with self.store.engine.connect() as db:
                self.assertEqual(db.scalar(select(func.count()).select_from(jobs)), 1)
        finally:
            stores[1].engine.dispose()
