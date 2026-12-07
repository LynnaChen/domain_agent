"""Connector v1 access for the service, history tool and async import path."""
import httpx

from radar5.domain.source import SourceDocument


class ConnectorClient:
    def __init__(self, http_client=None, *, base_url=None, token=None):
        self.http = http_client
        self.base_url = base_url.rstrip('/') if base_url else None
        self.token = token
        if self.base_url is not None and self.http is None:
            self.http = httpx.Client(timeout=20, trust_env=False, follow_redirects=False)

    def call(self, method, path, payload=None, *, timeout=None):
        if self.base_url is None or self.token is None:
            raise ValueError('Synchronous Connector access requires a base URL and token')
        options = {'json': payload, 'headers': {'X-Expert-Token': self.token}}
        if timeout is not None:
            options['timeout'] = timeout
        response = self.http.request(method, self.base_url + path, **options)
        response.raise_for_status()
        return response.json()

    def changes(self, after_us=0, after_id=0, until_us=None, limit=50, clock_only=False):
        from urllib.parse import urlencode
        params = dict(after_us=after_us, after_id=after_id, limit=limit, clock_only=str(clock_only).lower())
        if until_us is not None:
            params["until_us"] = until_us
        return self.call("GET", "/articles/changes?" + urlencode(params))

    def snapshot(self, content_id):
        data = self.call('GET', f'/articles/{content_id}')
        data['feedback_rules_snapshot'] = self.call('GET', '/feedback-rules')
        return data

    def search_history(self, query, cutoff, timeout):
        data = self.call('POST', '/history/search',
                         {'query': query, 'before': cutoff.isoformat(), 'limit': 20}, timeout=timeout)
        return [SourceDocument.model_validate(value) for value in data['documents']]

    def save(self, job):
        payload = job['input']
        return self.call('PUT', '/analysis-results/' + job['id'], {
            'content_id': payload['article']['content_id'], 'article_version': payload['article']['version'],
            'feedback_revision': payload['feedback_revision'], 'result': job['result']})

    def close(self):
        if self.http is not None:
            self.http.close()

    def article(self, content_id):
        from radar5.domain.website_contracts import ArticleInput
        data = self.call("GET", f"/articles/{int(content_id)}")
        return ArticleInput.model_validate(data["article"])
