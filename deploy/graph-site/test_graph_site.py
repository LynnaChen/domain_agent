"""Regression tests using the field compatibility kit's SQLite and Connector fixtures."""
import json
import unittest
from threading import Event
from unittest.mock import Mock, patch

from langchain_core.messages import AIMessage
from sqlalchemy import select

from radar5.retrieval.briefing_store import briefings
from radar5.retrieval.embeddings import LocalE5
from radar5.retrieval.vector_index import ArticleIndex

import test_compat as field


class GraphSiteTests(unittest.TestCase):
    setUp = field.CompatTests.setUp
    tearDown = field.CompatTests.tearDown
    graph_item = field.CompatTests.graph_item

    def test_anonymous_source_and_review(self):
        candidate_id, article, item = self.graph_item()
        response = self.client.get('/review/api/data')
        self.assertEqual(response.status_code, 200)
        candidate = response.json()['relations'][0]
        self.assertEqual(candidate['body']['url'], article['url'])
        self.assertEqual(candidate['body']['item']['quote'], item['quote'])
        self.assertNotIn('record', candidate['body'])
        headers = {**field.ORIGIN, 'X-Graph-Review': '1'}
        for action, status in [('approve', 'approved'), ('exclude', 'excluded')]:
            result = self.client.post('/review/api/decisions', headers=headers,
                                      json={'ids': [candidate_id], 'action': action})
            self.assertEqual(result.json()['results'][0]['status'], status)
        result = self.client.post('/review/api/batches/b/revoke', json={}, headers=headers)
        self.assertEqual(result.json()['status'], 'revoked')
        self.assertEqual(self.client.get('/review/api/data').json()['relations'][0]['status'], 'revoked')
        self.assertFalse(self.client.cookies)

    def test_other_sites_cannot_submit_browser_actions(self):
        candidate_id, _, _ = self.graph_item()
        for headers in [field.ORIGIN, {'Origin': 'https://other.example', 'X-Graph-Review': '1'}]:
            result = self.client.post('/review/api/decisions', headers=headers,
                                      json={'ids': [candidate_id], 'action': 'approve'})
            self.assertEqual(result.status_code, 403)
            self.assertEqual(self.client.post('/review/api/batches/b/revoke', json={}, headers=headers).status_code, 403)
        self.assertEqual(self.client.get('/review/api/data').json()['relations'][0]['status'], 'pending')
        self.assertEqual(self.client.get('/v1/research-capabilities').status_code, 401)

    def test_index_tab_uses_read_only_routes(self):
        from unittest.mock import Mock
        page = self.client.get('/review')
        self.assertIn('文章搜索与索引', page.text)
        self.assertIn("frame-ancestors 'none'", page.headers['Content-Security-Policy'])
        index = Mock()
        self.store.document_index = index
        index.status.return_value = {"articles":2, "retry":0}
        index.search.return_value = [{"content_id":5, "offset":2, "snippet":"Cold plate.", "routes":{"vector":1}}]
        self.assertEqual(self.client.get('/review/api/index/status').json()['articles'], 2)
        result = self.client.get('/review/api/index/search', params={'q':'芯片散热'}).json()
        self.assertEqual(result['hits'][0]['offset'], 2)
        index.search.assert_called_once_with(None, '芯片散热', limit=10)
        self.assertEqual(self.client.post('/review/api/index/search', json={'q':'x'}).status_code,405)
        self.assertEqual(self.client.get('/review/api/index/search',params={'q':''}).status_code,422)


ENDPOINT = '/review/api/briefings'
SAME_SITE = {**field.ORIGIN, 'X-Graph-Review': '1'}


class BriefingSiteTests(unittest.TestCase):
    setUp = field.CompatTests.setUp
    tearDown = field.CompatTests.tearDown

    def test_page_navigation_and_security_headers(self):
        self.assertIn('href="/briefing"', self.client.get('/review').text)
        page = self.client.get('/briefing')
        self.assertEqual(page.status_code, 200)
        self.assertIn('专题简报', page.text)
        self.assertIn('/review/static/briefing.js', page.text)
        self.assertEqual(self.client.get('/review/static/briefing.js').status_code, 200)
        self.assertEqual(page.headers['cache-control'], 'no-store')
        self.assertIn("frame-ancestors 'none'", page.headers['content-security-policy'])
        self.assertEqual(page.headers['x-content-type-options'], 'nosniff')
        self.assertEqual(self.client.get(ENDPOINT).json(), {'items': []})
        self.assertEqual(self.client.get(ENDPOINT + '/missing').status_code, 404)
        self.assertFalse(self.client.cookies)

    def test_post_requires_same_origin_header_and_running_index(self):
        for headers in ({}, field.ORIGIN, {'Origin':'https://elsewhere.test', 'X-Graph-Review':'1'}):
            self.assertEqual(self.client.post(ENDPOINT, headers=headers, json={'keywords':['CPO']}).status_code, 403)
        for body in ({'keywords':[]}, {'keywords':['a']*6}, {'keywords':['CPO'],'window':'2d'},
                     {'keywords':['CPO'],'force':'false'}, {'keywords':['CPO'],'max_calls':100}):
            self.assertEqual(self.client.post(ENDPOINT, headers=SAME_SITE, json=body).status_code, 422)
        self.assertEqual(self.client.post(ENDPOINT, headers=SAME_SITE, json={'keywords':['CPO']}).status_code, 503)
        self.store.document_index = Mock()
        response = self.client.post(ENDPOINT, headers=SAME_SITE, json={'keywords':['CPO']})
        self.assertEqual(response.status_code, 503)
        self.assertIn('模型', response.json()['detail'])

    def with_model(self, model):
        self.client.__exit__(None, None, None)
        app = field.create_app(self.store, self.connector, {'p':self.policy}, field.TOKEN,
                               model=model, start_worker=False)
        self.client = field.TestClient(app, base_url=field.ORIGIN['Origin'])
        self.client.__enter__()
        self.connector.values[1]['published_at'] = field.now()
        with patch.dict('os.environ', {'RADAR_EMBEDDING_PROVIDER':'local'}):
            index = ArticleIndex(self.store.engine, self.connector, None, self.tmp.name)
        index.embedder = Mock()
        index.embedder.provider = Mock(spec=LocalE5)
        index.embedder.provider.embed.return_value = [[1., 0.]]
        index.embedder.embed_documents.side_effect = lambda docs: [[0., 1.] for _ in docs]
        index.initialize()
        self.assertEqual(index.sync(1), 'indexed')
        self.store.document_index = index

    def generate(self, **params):
        return self.client.post(ENDPOINT, headers=SAME_SITE, json={'keywords':['announced'], **params})

    @staticmethod
    def response(messages):
        data = json.loads(messages[1].content)
        ref, = data['references']
        topic, = data['keywords']
        claim = dict(statement='Acme announced ChipX.', citations=[ref])
        report = dict(summary=claim, highlights=[dict(topic=topic, kind='fact', **claim)],
                      topic_sections=[dict(topic=topic, status='supported', findings=claim['statement'],
                                           gap='', citations=[ref])], cross_article_synthesis=[],
                      recommended_articles=[dict(citation_id=ref, reason='Product announcement')],
                      open_questions=['When will it ship?'])
        return AIMessage(content=json.dumps(report))

    def test_generate_cache_force_and_public_history(self):
        model = Mock()
        model.invoke.side_effect = self.response
        self.with_model(model)
        first = self.generate()
        self.assertEqual(first.status_code, 200, first.text)
        row = first.json()
        self.assertEqual((row['days'], row['status'], row['cached']), (7,'verified',False))
        ref, = row['briefing']['summary']['citations']
        self.assertEqual(row['references'][ref]['quote'], 'Acme announced ChipX with optical links.')
        self.assertNotIn('trace', row)
        self.assertNotIn('input', row)
        self.assertTrue(self.generate().json()['cached'])
        self.assertEqual(model.invoke.call_count, 1)
        second = self.generate(force=True).json()
        self.assertNotEqual(second['id'], row['id'])
        self.assertEqual(model.invoke.call_count, 2)
        self.store.document_index = None
        items = self.client.get(ENDPOINT).json()['items']
        self.assertEqual([item['id'] for item in items], [second['id'], row['id']])
        self.assertEqual(self.client.get(ENDPOINT + '/' + row['id']).json(), row)
        self.assertEqual(model.invoke.call_count, 2)
        self.assertFalse(self.connector.saved)

    def test_no_hits_all_windows_and_invalid_keyword(self):
        model = Mock()
        self.with_model(model)
        for window, days in [('1d',1), ('7d',7), ('30d',30), ('all',None)]:
            row = self.generate(keywords=['unrelated'], window=window).json()
            self.assertEqual(row['days'], days)
            self.assertEqual(row['status'], 'no_hits')
            self.assertIsNone(row['briefing'])
            self.assertEqual(row['references'], {})
        self.assertEqual(self.generate(keywords=[' ']).status_code, 422)
        model.invoke.assert_not_called()

    def test_missing_publish_timezone_recovers_after_empty_result_without_reindex(self):
        model = Mock()
        model.invoke.side_effect = self.response
        self.with_model(model)
        article = self.connector.values[1]
        article['published_at'] = None
        empty = self.generate().json()
        self.assertEqual(empty['status'], 'no_hits')
        model.invoke.assert_not_called()
        raw = field.now().split('+')[0].removesuffix('Z').replace('T', ' ')
        article['date_provenance'] = {'raw_publish_date':raw}
        row = self.generate().json()
        self.assertEqual(row['status'], 'verified')
        self.assertFalse(row['cached'])
        self.assertNotEqual(row['id'], empty['id'])
        ref, = row['references'].values()
        self.assertIsNone(ref['published_at'])
        self.assertEqual(ref['date_basis'], {'source':'raw_publish_date','value':raw,'approximate':True})
        self.assertEqual(self.client.get(ENDPOINT + '/' + row['id']).json(), row)
        self.assertTrue(self.generate().json()['cached'])
        article['date_provenance'] = {'raw_fetch_date':raw}
        fetched = self.generate(force=True).json()
        ref, = fetched['references'].values()
        self.assertIsNone(ref['published_at'])
        self.assertEqual(ref['date_basis']['source'], 'raw_fetch_date')
        self.assertTrue(ref['date_basis']['value'].endswith('+00:00'))
        self.assertEqual(model.invoke.call_count, 2)
        self.assertEqual(self.store.document_index.embedder.embed_documents.call_count, 1)
        self.assertFalse(self.connector.saved)

    def test_failed_validation_keeps_draft_private(self):
        model = Mock()
        model.invoke.return_value = AIMessage(content='<DSML>private candidate')
        self.with_model(model)
        res = self.generate()
        self.assertEqual(res.status_code, 502)
        self.assertNotIn('private candidate', res.text)
        self.assertEqual(self.client.get(ENDPOINT).json()['items'], [])
        with self.store.engine.connect() as db:
            draft = db.execute(select(briefings)).mappings().one()
        self.assertEqual(draft['state'], 'draft')
        self.assertEqual(self.client.get(ENDPOINT + '/' + draft['id']).status_code, 404)
        self.assertEqual(model.invoke.call_count, 2)

    def test_concurrent_submission_and_drain(self):
        from concurrent.futures import ThreadPoolExecutor
        entered, release = Event(), Event()
        def delayed(messages):
            entered.set()
            self.assertTrue(release.wait(10))
            return self.response(messages)
        model = Mock()
        model.invoke.side_effect = delayed
        self.with_model(model)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(self.generate)
            try:
                self.assertTrue(entered.wait(10))
                conflict = self.generate(force=True)
                self.assertEqual(conflict.status_code, 409)
                self.assertEqual(conflict.json()['detail'], 'BRIEFING_IN_PROGRESS')
                activity = self.client.post('/v1/admin/drain', headers=self.headers).json()
                self.assertFalse(activity['safe_to_replace'])
                self.assertEqual(activity['active_briefings'], 1)
                self.assertEqual(self.generate(window='1d').status_code, 503)
            finally:
                release.set()
            self.assertEqual(pending.result().status_code, 200)
        self.assertTrue(self.client.get('/v1/admin/drain', headers=self.headers).json()['safe_to_replace'])
        self.assertEqual(model.invoke.call_count, 1)
