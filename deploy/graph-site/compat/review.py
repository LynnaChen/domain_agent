from pathlib import Path

from fastapi import Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import select
from .store import candidates, articles, batches
from .graph import review_candidate, revoke_batch


class Review(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=100)
    action: str


def install_review(app, store, connector):
    static = Path(__file__).parent / 'static'
    app.mount('/review/static', StaticFiles(directory=static), name='review-static')

    @app.middleware('http')
    async def review_headers(request, call_next):
        response = await call_next(request)
        if request.url.path.startswith('/review'):
            response.headers['Cache-Control'] = 'no-store'
            response.headers['X-Content-Type-Options'] = 'nosniff'
            response.headers['Referrer-Policy'] = 'no-referrer'
            response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        return response

    def same_site_action(request: Request):
        # The graph is shared. Only the graph page may submit browser edits.
        origin = f'{request.url.scheme}://{request.url.netloc}'
        if request.headers.get('origin') != origin or request.headers.get('x-graph-review') != '1':
            raise HTTPException(403, 'Open the graph page to submit a review')

    @app.get('/review', include_in_schema=False)
    def page():
        return FileResponse(static / 'index.html')

    def current_index():
        index = getattr(store, "document_index", None)
        if index is None:
            raise HTTPException(503, "文章索引未启用")
        return index

    @app.get('/review/api/index/status')
    def index_status():
        return current_index().status()

    @app.get('/review/api/index/search')
    def index_search(q: str = Query(min_length=1, max_length=500)):
        try:
            return {"hits": current_index().search(None, q, limit=10)}
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get('/review/api/data')
    def data():
        with store.engine.connect() as db:
            batch_rows = db.execute(select(batches.c.id, batches.c.state)).mappings()
            batch_list = [dict(row) for row in batch_rows]
            article_list = []
            for row in db.execute(select(articles)).mappings():
                article_list.append({
                    'batch_id': row['batch_id'], 'content_id': row['content_id'],
                    'state': row['state'], 'calls': row['calls'],
                    'details': {'title': (row['details'] or {}).get('title')},
                })
            graph = []
            for row in db.execute(select(candidates).order_by(candidates.c.batch_id, candidates.c.id)).mappings():
                body = row['body']
                graph.append({
                    'id': row['id'], 'batch_id': row['batch_id'], 'content_id': row['content_id'],
                    'status': row['status'], 'version': row['version'],
                    'body': {
                        'title': body['title'], 'url': body['url'],
                        'date': {k: body['date'].get(k) for k in ('display', 'precision', 'evidence')},
                        'item': {k: body['item'][k] for k in
                                 ('owner', 'subject', 'other', 'relation', 'offset', 'quote')},
                    },
                })
        return {'batches': batch_list, 'articles': article_list, 'relations': graph}

    @app.post('/review/api/decisions', dependencies=[Depends(same_site_action)])
    def decisions(body: Review):
        if body.action not in {'approve', 'exclude'}:
            raise HTTPException(422, 'Invalid action')
        results = []
        for cid in dict.fromkeys(body.ids):
            try:
                results.append({'id': cid, 'status': review_candidate(store, connector, cid, body.action)})
            except Exception as exc:
                results.append({'id': cid, 'error': type(exc).__name__})
        return {'results': results}

    @app.post('/review/api/batches/{batch_id}/revoke', dependencies=[Depends(same_site_action)])
    def revoke(batch_id: str):
        try:
            revoke_batch(store, batch_id)
        except Exception:
            raise HTTPException(409, 'Batch could not be revoked') from None
        return {'status': 'revoked'}
