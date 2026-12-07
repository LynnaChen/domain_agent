from datetime import datetime
import re
import httpx
from sqlalchemy import select
from radar5.retrieval.connector import ConnectorClient
from radar5.domain.source import SourceDocument
from radar5.domain.research_session import ResearchSession
from radar5.domain.website_contracts import ArticleInput
from .store import dates, record_audit
from .source_reader import read_public, SourceReadFailure


class Connector(ConnectorClient):
    def __init__(self, store, **kwargs):
        super().__init__(**kwargs)
        self.store = store

    def capabilities(self):
        caps = self.call('GET', '/capabilities')
        if caps.get('write_mode') != 'report_only' or caps.get('protocol') != 'deep-research-v1':
            raise ValueError('REPORT_ONLY_CONNECTOR_REQUIRED')
        return caps

    def dated(self, value):
        a = dict(value)
        date = self.store.verified_date(a['content_id'], a['version'])
        if date:
            # Upper bound is conservative for historic evidence; never display it as an exact timestamp.
            a['published_at'] = date['upper']
            a['date_provenance'] = {**a.get('date_provenance', {}), 'verified_interval': date}
        return a

    def snapshot(self, content_id):
        self.capabilities()
        data = super().snapshot(content_id)
        data['article'] = self.dated(data['article'])
        return data

    def article(self, content_id):
        data = self.call('GET', f'/articles/{int(content_id)}')
        return ArticleInput.model_validate(self.dated(data['article']))

    def search_history(self, query, cutoff, timeout):
        found = super().search_history(query, cutoff, timeout)
        seen = {d.source_id for d in found}
        groups = [re.findall(r'"([^"\n]+)"', g) for g in re.split(r'\s+AND\s+', query, flags=re.I)]
        if not groups or any(not g for g in groups):
            return found
        with self.store.engine.connect() as db:
            verified = db.execute(select(dates).order_by(dates.c.id).limit(300)).mappings().all()
        for row in verified:
            if len(found) >= 20 or datetime.fromisoformat(row['body']['upper']) >= cutoff:
                continue
            try:
                a = self.article(row['content_id']).model_dump(mode='json')
                if a['version'] != row['version']:
                    continue
                body = (a['title'] + '\n' + a['text']).casefold()
                if not all(any(term.casefold() in body for term in group) for group in groups):
                    continue
                key = f"kg:content:{a['content_id']}@{a['version']}"
                if key in seen:
                    continue
                found.append(SourceDocument(source_id=key, title=a['title'], url=a['url'], text=a['text'],
                    origin='DATABASE', published_at=a['published_at'], observed_at=a['observed_at'], is_excerpt=a['body_kind'] == 'excerpt'))
                seen.add(key)
            except (httpx.HTTPError, ValueError):
                continue
        return found

    def save(self, job):
        self.capabilities()
        return super().save(job)


class Session(ResearchSession):
    def record_candidate(self, text, check):
        # Keep failed and superseded drafts in the agent-only audit table. The
        # published result and Connector payload contain only the check summary.
        with self.store.engine.begin() as db:
            record_audit(db, 'candidate_preflight', self.job['id'], {
                **check, 'candidate': text, 'references': dict(self.refs),
                'article_version': self.article['version'],
                'policy_bundle_id': self.job['input']['policy_bundle_id'],
            })

    def __init__(self, job, store, connector, **kwargs):
        kwargs.setdefault('page_reader', read_public)
        super().__init__(job, store, connector, **kwargs)
        self.unavailable_sources = {}
        date = store.verified_date(self.article['content_id'], self.article['version'])
        if date:
            self.cutoff = datetime.fromisoformat(date['lower'])

    def read(self, source, offset=0):
        with self.lock:
            if source in self.unavailable_sources:
                return dict(self.unavailable_sources[source])
        try:
            return super().read(source, offset)
        except SourceReadFailure as exc:
            # A failed supplementary page is a gap, never a citation or a fact.
            result = {'source': source, 'spans': [], 'next': None, 'error': exc.code,
                'unavailable': True, 'instruction': 'No evidence retrieved. Use another authorized source or report an evidence gap. Do not cite this failure as evidence.'}
            with self.store.engine.begin() as db:
                record_audit(db, 'source_read_failed', self.job['id'],
                    {'source': source, 'url': exc.url, 'code': exc.code, 'hops': exc.hops})
            with self.lock:
                self.unavailable_sources[source] = result
            return dict(result)


def deliver(store, connector, job_id):
    from radar5.retrieval.business_store import jobs
    job = store.one(jobs.c.id, job_id)
    if job['state'] != 'completed' or job['delivery'] not in {'pending', 'blocked'}:
        return job['delivery']
    try:
        reply = connector.save(job)
        if reply.get('job_id') != job_id or reply.get('apply_status') != 'STORED_RESEARCH':
            raise ValueError('REPORT_ONLY_RECEIPT_REQUIRED')
        status = 'STORED_RESEARCH'
    except httpx.HTTPStatusError as exc:
        status = 'pending' if exc.response.status_code >= 500 or exc.response.status_code in {408, 429} else 'blocked'
    except httpx.RequestError:
        status = 'pending'
    except (ValueError, KeyError):
        status = 'blocked'
    store.delivery(job_id, status)
    return status
