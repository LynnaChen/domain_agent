"""Website-compatible Radar worker and HTTP endpoints. Explicitly configure production resources."""
from contextlib import asynccontextmanager
import hmac
import json
import os
from pathlib import Path
from threading import Event, Thread, Lock
from fastapi import Depends, FastAPI, Header, HTTPException
from sqlalchemy import update
from radar5.api.worker_lock import worker_concurrency, work_queue
from radar5.agent.business_flow import business_graph, delivery
from radar5.retrieval.business_store import jobs, RadarStore
from radar5.retrieval.connector import ConnectorClient
from radar5.domain.source import TavilySearch
from radar5.domain.website_contracts import JobInput, SubmitInput, digest


def create_app(store, connector, policies, model, grader, *, token, delivery_enabled=False, web_search=None,
               start_worker=True, max_calls=20, page_reader=None, lock_dir=None, fallbacks=()):
    if len(token) < 24 or not policies:
        raise ValueError("Configure a shared token and an authoritative policy bundle")
    if max_calls < 1:
        raise ValueError("Expected a positive model call limit")
    graph = business_graph(store, connector, model, grader, page_reader=page_reader, web_search=web_search,
                           max_calls=max_calls, delivery_enabled=delivery_enabled, fallbacks=fallbacks)
    stop = Event()
    submit_lock = Lock()

    def process(job_id):
        if not store.claim(job_id):
            return
        try:
            graph.invoke({"job_id":job_id})
        except Exception as exc:
            store.finish(job_id, {"run_status":"PARTIAL", "reason":type(exc).__name__,
                                  "requires_human_review":True})

    concurrency = worker_concurrency()

    def work():
        retry = (lambda job_id: delivery(store, connector, job_id)) if delivery_enabled else None
        work_queue(store, stop, process, retry, concurrency)

    @asynccontextmanager
    async def lifespan(app):
        from radar5.api.worker_lock import ProcessLock
        store.initialize()
        from radar5.retrieval.vector_index import watch_index
        lock = None
        try:
            if start_worker:
                directory = Path(lock_dir or ".radar5")
                directory.mkdir(parents=True, exist_ok=True)
                lock = ProcessLock(directory / "worker.lock")
                lock.acquire()
                with store.engine.begin() as db:
                    db.execute(update(jobs).where(jobs.c.state == "running").values(state="interrupted",
                        result={"run_status":"PARTIAL", "stop_reason":"WORKER_RESTARTED", "reason":"WORKER_RESTARTED"},
                        delivery="draft"))
            with watch_index(store, connector, enabled=start_worker):
                thread = None
                if start_worker:
                    stop.clear()
                    thread = Thread(target=work, daemon=True, name="radar-worker")
                    thread.start()
                try:
                    yield
                finally:
                    stop.set()
                    if thread:
                        thread.join()
        finally:
            if lock:
                lock.release()
            connector.close()
            store.engine.dispose()

    app = FastAPI(title="Radar Research", lifespan=lifespan)
    app.state.process_job = process

    def auth(x_expert_token: str = Header(default="")):
        if not hmac.compare_digest(x_expert_token,token):
            raise HTTPException(401, "Invalid token")

    protected = [Depends(auth)]
    def get(job_id):
        job = store.one(jobs.c.id,job_id)
        if not job:
            raise HTTPException(404, "Unknown job")
        return job

    def view(job):
        return {"id":job["id"], "request_id":job["request_id"], "status":job["state"],
                "phase":job["state"].upper(), "created_at":job["created_at"],
                "content_id":int(job["article_id"]), "article_version":job["input"]["article"]["version"],
                "title":job["input"]["article"]["title"], "feedback_revision":job["input"]["feedback_revision"],
                "policy_hash":digest(job["policy"]), "error":(job["result"] or {}).get("stop_reason"),
                "delivery":{"status":"DISABLED" if not delivery_enabled and job["delivery"]=="pending" else job["delivery"]}}

    @app.get("/health")
    def health():
        return {"status":"ok","delivery_enabled":delivery_enabled}

    @app.post("/v1/jobs",status_code=202,dependencies=protected)
    def submit(req: SubmitInput):
        with submit_lock:
            old = store.one(jobs.c.request_id,req.request_id)
            if old:
                if int(old["article_id"]) != req.content_id or old["input"]["policy_bundle_id"] != req.policy_bundle_id:
                    raise HTTPException(409,"Request ID conflict")
                return {**view(old),"created":False}
            if req.policy_bundle_id not in policies:
                raise HTTPException(422,"Unknown policy")
            try:
                snapshot = connector.snapshot(req.content_id)
                payload = JobInput(request_id=req.request_id,policy_bundle_id=req.policy_bundle_id,
                                   **snapshot).model_dump(mode="json")
            except Exception as exc:
                import httpx
                code = exc.response.status_code if isinstance(exc,httpx.HTTPStatusError) else 503
                raise HTTPException(code if code in {404,422} else 503,"Article snapshot unavailable") from None
            try:
                job, created = store.submit(payload,policies[req.policy_bundle_id])
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from None
            return {**view(job),"created":created}

    @app.get("/v1/jobs/{job_id}",dependencies=protected)
    def status(job_id:str):
        return view(get(job_id))

    @app.get("/v1/jobs/{job_id}/result",dependencies=protected)
    def result(job_id:str):
        job = get(job_id)
        if job["state"] not in {"completed","failed","interrupted"}:
            raise HTTPException(409,"Research in progress")
        return {**view(job),"result":job["result"]}

    @app.get("/v1/jobs/{job_id}/details",dependencies=protected)
    def details(job_id:str):
        job = get(job_id)
        return {**view(job),"review":(job["result"] or {}).get("review",{}),
                "references":(job["result"] or {}).get("references",{})}

    @app.get("/v1/articles/{content_id}/results",dependencies=protected)
    def history(content_id:int):
        return [view(job) for job in store.recent(content_id)]

    @app.post("/v1/jobs/{job_id}/retry-save",dependencies=protected)
    def retry(job_id:str):
        job = get(job_id)
        if not delivery_enabled:
            raise HTTPException(403,"Delivery is disabled")
        if job["state"] != "completed":
            raise HTTPException(409,"Reviewed result required")
        delivery(store,connector,job_id)
        return view(get(job_id))

    return app


def application():
    from langchain_openai import ChatOpenAI
    policy_dir = Path(os.environ["AGENT_POLICY_DIR"])
    policies = {}
    for file in policy_dir.glob("*.json"):
        policy = json.loads(file.read_text(encoding="utf-8-sig"))
        if policy["bundle_id"] in policies:
            raise ValueError("Duplicate policy")
        policies[policy["bundle_id"]] = policy
    args = dict(api_key=os.environ["RADAR_LLM_API_KEY"],base_url=os.environ["RADAR_LLM_BASE_URL"],
                max_retries=0,timeout=120,temperature=0)
    model = ChatOpenAI(model=os.environ["RADAR_LLM_MODEL"],**args)
    grader = ChatOpenAI(model=os.getenv("RADAR_GRADER_MODEL") or os.environ["RADAR_LLM_MODEL"],**args)
    url = os.environ["RADAR_MEMORY_DATABASE_URL"]
    if not url.startswith("postgresql+psycopg://"):
        raise ValueError("RADAR_MEMORY_DATABASE_URL must identify the Radar PostgreSQL database")
    connector = ConnectorClient(base_url=os.environ["CONNECTOR_URL"],token=os.environ["CONNECTOR_TOKEN"])
    return create_app(RadarStore(url),connector,policies,model,grader,token=os.environ["EXPERT_SHARED_TOKEN"],
        web_search=TavilySearch(os.environ["TAVILY_API_KEY"]) if os.getenv("TAVILY_API_KEY") else None,
        delivery_enabled=os.getenv("AGENT_DELIVERY_ENABLED","false").lower()=="true",
        fallbacks=[ChatOpenAI(model=name.strip(),**args) for name in os.getenv("RADAR_FALLBACK_MODELS","").split(",")
                   if name.strip() and name.strip()!=os.environ["RADAR_LLM_MODEL"]],
        lock_dir=os.getenv("AGENT_DATA_DIR"),max_calls=int(os.getenv("RADAR_MAX_MODEL_CALLS","20")))
