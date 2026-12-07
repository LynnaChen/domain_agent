"""Regression tests using the field compatibility kit's SQLite and Connector fixtures."""
import unittest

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
