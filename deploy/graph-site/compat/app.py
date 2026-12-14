import hmac
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Event, Lock, Thread

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException
from sqlalchemy import select, update
from radar5.api.worker_lock import worker_concurrency, work_queue
from radar5.retrieval.briefing_store import BriefingStore, briefings
from radar5.retrieval.business_store import jobs
from radar5.domain.website_contracts import JobInput, SubmitInput, digest
from .store import Store
from .connector import Connector, Session, deliver


def view(job):
    return {'id': job['id'], 'request_id': job['request_id'], 'status': job['state'],
        'phase': job['state'].upper(), 'created_at': job['created_at'],
        'content_id': int(job['article_id']), 'article_version': job['input']['article']['version'],
        'title': job['input']['article']['title'], 'policy_hash': digest(job['policy']),
        'error': (job['result'] or {}).get('stop_reason'),
        'report_available': job['delivery'] == 'STORED_RESEARCH', 'delivery': {'status': job['delivery']}}


def create_app(store, connector, policies, token, model=None, grader=None, *, start_worker=True,
               web_search=None, review_password=None, lock_dir='/data', max_calls=20, runner=None):
    if len(token) < 24 or not policies:
        raise ValueError('Shared token and authoritative policy required')
    stop = Event()
    briefing_store = BriefingStore(store.engine)
    briefing_lock = Lock()
    active_briefings = 0
    if runner is None and start_worker:
        import radar5.agent.business_flow as flow
        # Dependency substitutions are confined to this process; upstream research/verification stay unchanged.
        flow.ResearchSession = Session
        flow.delivery = deliver
        graph = flow.business_graph(store, connector, model, grader, web_search=web_search,
                                    max_calls=max_calls, delivery_enabled=True)
        runner = lambda job_id: graph.invoke({'job_id': job_id})

    concurrency = worker_concurrency()

    def process(job_id):
        if store.claim(job_id):
            try:
                runner(job_id)
            except Exception as exc:
                store.finish(job_id, {'run_status': 'PARTIAL', 'stop_reason': type(exc).__name__,
                    'requires_human_review': True})

    def work():
        work_queue(store, stop, process, lambda job_id: deliver(store, connector, job_id), concurrency)

    @asynccontextmanager
    async def lifespan(app):
        from radar5.api.worker_lock import ProcessLock
        store.initialize()
        briefing_store.initialize()
        from radar5.retrieval.vector_index import watch_index
        lock = None
        try:
            if start_worker:
                directory = Path(lock_dir or ".radar5")
                directory.mkdir(parents=True, exist_ok=True)
                lock = ProcessLock(directory / "worker.lock")
                lock.acquire()
                with store.engine.begin() as db:
                    # The process lock rules out another live generator on this deployment.
                    db.execute(update(briefings).where(briefings.c.state.in_(("queued", "running")))
                               .values(state="draft", result={"status":"draft", "stop_reason":"WORKER_RESTARTED"}))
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

    app = FastAPI(title='Radar 0.2 Compatibility', lifespan=lifespan)
    def auth(x_expert_token: str = Header(default='')):
        if not hmac.compare_digest(x_expert_token, token):
            raise HTTPException(401, 'Invalid token')
    protected = [Depends(auth)]

    def capabilities():
        try:
            return connector.capabilities()
        except Exception:
            raise HTTPException(503, 'Report-only Connector unavailable') from None

    def get(job_id):
        job = store.one(jobs.c.id, job_id)
        if not job:
            raise HTTPException(404, 'Unknown job; historical saved reports remain in website database')
        return job

    @app.get('/health')
    def health():
        return {'status': 'ok', 'version': '0.6.1', 'api_version': 'v1',
            'data_format': 'radar5-postgres-v1', 'write_mode': 'report_only',
            'configured_for_live': bool(model is not None and web_search is not None)}

    @app.get('/v1/research-capabilities', dependencies=protected)
    def research_capabilities():
        return capabilities()

    @app.get('/v1/policies', dependencies=protected)
    def policy_list():
        return [{'bundle_id': k, 'policy_hash': digest(v)} for k, v in policies.items()]

    @app.post('/v1/jobs', status_code=202, dependencies=protected)
    def submit(req: SubmitInput):
        capabilities()
        old = store.request(req.request_id)
        if old:
            if int(old['article_id']) != req.content_id or old['input']['policy_bundle_id'] != req.policy_bundle_id:
                raise HTTPException(409, 'Request ID conflict')
            return {**view(old), 'created': False}
        if store.draining():
            raise HTTPException(409, 'Agent draining; no new jobs accepted')
        if req.policy_bundle_id not in policies:
            raise HTTPException(422, 'Unknown policy')
        try:
            payload = JobInput(request_id=req.request_id, policy_bundle_id=req.policy_bundle_id,
                              **connector.snapshot(req.content_id)).model_dump(mode='json')
        except Exception:
            raise HTTPException(422, 'Article snapshot unavailable or invalid') from None
        try:
            job, created = store.submit(payload, policies[req.policy_bundle_id])
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return {**view(job), 'created': created}

    @app.get('/v1/research-statuses', dependencies=protected)
    def statuses(content_ids: str):
        try:
            ids = list(dict.fromkeys(int(v) for v in content_ids.split(',')))
            if not ids or len(ids) > 100 or min(ids) <= 0:
                raise ValueError()
        except ValueError:
            raise HTTPException(422, 'Expected 1-100 positive content IDs') from None
        with store.engine.connect() as db:
            rows = db.execute(select(jobs).where(jobs.c.article_id.in_(list(map(str, ids))))
                .order_by(jobs.c.created_at.desc())).mappings()
            latest = {}
            for row in rows:
                latest.setdefault(row['article_id'], view(row))
        return list(latest.values())

    @app.get('/v1/jobs/{job_id}', dependencies=protected)
    def status(job_id: str):
        return view(get(job_id))

    @app.get('/v1/jobs/{job_id}/result', dependencies=protected)
    def result(job_id: str):
        job = get(job_id)
        if job['state'] not in {'completed', 'failed', 'interrupted'}:
            raise HTTPException(409, 'Research in progress')
        return {**view(job), 'result': job['result']}

    @app.get('/v1/articles/{content_id}/results', dependencies=protected)
    def history(content_id: int):
        return [view(j) for j in store.recent(content_id)]

    @app.post('/v1/jobs/{job_id}/retry-save', dependencies=protected)
    def retry_save(job_id: str):
        capabilities()
        job = get(job_id)
        if job['state'] != 'completed':
            raise HTTPException(409, 'Completed report required')
        deliver(store, connector, job_id)
        return view(get(job_id))

    def run_briefing(index, keywords, days, force):
        nonlocal active_briefings
        if model is None:
            raise HTTPException(503, '简报模型未配置')
        from radar5.agent.briefing_agent import generate_briefing
        with briefing_lock:
            if store.draining():
                raise HTTPException(503, '正在维护，暂时无法生成简报')
            active_briefings += 1
        try:
            return generate_briefing(briefing_store, index, model, keywords, days=days, force=force)
        finally:
            with briefing_lock:
                active_briefings -= 1

    @app.get('/v1/admin/drain', dependencies=protected)
    def drain_status():
        with briefing_lock:
            activity = store.activity()
            activity['active_briefings'] = active_briefings
            if active_briefings:
                activity['safe_to_replace'] = False
            return activity

    @app.post('/v1/admin/drain', dependencies=protected)
    def drain():
        store.set_draining(True)
        return drain_status()

    @app.post('/v1/admin/resume', dependencies=protected)
    def resume():
        store.set_draining(False)
        return drain_status()

    from .review import install_review
    install_review(app, store, connector, briefing_store=briefing_store, run_briefing=run_briefing)
    return app


def application():
    from .models import CompatibleChatOpenAI as ChatOpenAI
    from radar5.domain.source import TavilySearch
    policies = {}
    for file in Path(os.environ['AGENT_POLICY_DIR']).glob('*.json'):
        data = json.loads(file.read_text(encoding='utf-8-sig'))
        if data['bundle_id'] in policies:
            raise ValueError('Duplicate policy')
        policies[data['bundle_id']] = data
    url = os.environ['RADAR_MEMORY_DATABASE_URL']
    if not url.startswith('postgresql+psycopg://'):
        raise ValueError('Agent-owned PostgreSQL required')
    store = Store(url)
    connector = Connector(store, base_url=os.environ['CONNECTOR_URL'], token=os.environ['CONNECTOR_TOKEN'])
    args = dict(api_key=os.environ['RADAR_LLM_API_KEY'], base_url=os.environ['RADAR_LLM_BASE_URL'],
                max_retries=0, timeout=120, temperature=0, disable_streaming=True)
    return create_app(store, connector, policies, os.environ['EXPERT_SHARED_TOKEN'],
        ChatOpenAI(model=os.environ['RADAR_LLM_MODEL'], **args),
        ChatOpenAI(model=os.getenv('RADAR_GRADER_MODEL') or os.environ['RADAR_LLM_MODEL'], **args),
        web_search=TavilySearch(os.environ['TAVILY_API_KEY']) if os.getenv('TAVILY_API_KEY') else None,
        lock_dir=os.getenv('AGENT_DATA_DIR', '/data'),
        max_calls=int(os.getenv('RADAR_MAX_MODEL_CALLS', '20')))
