import json
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import Column, MetaData, String, Text, JSON, Table, select, text, func
from radar5.retrieval.business_store import RadarStore, jobs, active_job, lock_submissions
from radar5.domain.website_contracts import digest

metadata = MetaData()
dates = Table('compat_dates', metadata,
    Column('id', String(100), primary_key=True), Column('content_id', String(24)),
    Column('version', String(64)), Column('body', JSON, nullable=False))
batches = Table('compat_batches', metadata, Column('id', String(80), primary_key=True),
    Column('created_at', String(48)), Column('state', String(32)), Column('details', JSON))
articles = Table('compat_pilot_articles', metadata, Column('id', String(120), primary_key=True),
    Column('batch_id', String(80)), Column('content_id', String(24)), Column('version', String(64)),
    Column('state', String(32)), Column('calls', String(8)), Column('details', JSON))
candidates = Table('compat_candidates', metadata, Column('id', String(64), primary_key=True),
    Column('batch_id', String(80), index=True), Column('content_id', String(24)),
    Column('version', String(64)), Column('status', String(24), nullable=False),
    Column('relation_id', String(64)), Column('body', JSON, nullable=False))
owned = Table('compat_owned_relations', metadata, Column('id', String(64), primary_key=True))
audit = Table('compat_review_audit', metadata, Column('id', String(40), primary_key=True),
    Column('created_at', String(48)), Column('action', String(32)), Column('target', Text), Column('details', JSON))
aliases = Table('compat_request_aliases', metadata, Column('id', String(128), primary_key=True),
    Column('job_id', String(48)), Column('content_id', String(24)), Column('policy_id', Text))
settings = Table('compat_settings', metadata, Column('id', String(80), primary_key=True), Column('body', JSON))


def now():
    return datetime.now(timezone.utc).isoformat()


def upsert(db, table, values):
    from sqlalchemy.dialects.postgresql import insert as pg
    from sqlalchemy.dialects.sqlite import insert as sq
    stmt = (pg if db.dialect.name == 'postgresql' else sq)(table).values(**values)
    db.execute(stmt.on_conflict_do_update(index_elements=['id'], set_={k: v for k, v in values.items() if k != 'id'}))


def lock(db, key):
    if db.dialect.name == 'postgresql':
        db.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))'), {'key': key})


class Store(RadarStore):
    def initialize(self):
        super().initialize()
        metadata.create_all(self.engine)

    def request(self, request_id):
        with self.engine.connect() as db:
            return self._request(db, request_id)

    def _request(self, db, request_id):
        job_id = db.scalar(select(aliases.c.job_id).where(aliases.c.id == request_id))
        match = jobs.c.id == job_id if job_id else jobs.c.request_id == request_id
        row = db.execute(select(jobs).where(match)).mappings().first()
        return dict(row) if row else None

    def submit(self, payload, policy):
        a = payload['article']
        with self.engine.begin() as db:
            lock_submissions(db)
            old = self._request(db, payload['request_id'])
            if old:
                if old['article_id'] != str(a['content_id']) or old['input']['policy_bundle_id'] != payload['policy_bundle_id']:
                    raise ValueError('REQUEST_ID_CONFLICT')
                return old, False
            if self.draining(db):
                raise ValueError('AGENT_DRAINING')
            old = active_job(db, a['content_id'])
            if old:
                if (old['input']['article']['version'] != a['version']
                        or old['input']['policy_bundle_id'] != payload['policy_bundle_id']):
                    raise ValueError('ARTICLE_RESEARCH_IN_PROGRESS')
            else:
                rows = db.execute(select(jobs).where(jobs.c.article_id == str(a['content_id']),
                    jobs.c.state == 'completed').order_by(jobs.c.created_at.desc())).mappings()
                old = next((r for r in rows if r['input']['article']['version'] == a['version']
                            and r['input']['policy_bundle_id'] == payload['policy_bundle_id']), None)
            created = old is None
            if created:
                job_id = 'expert-' + uuid4().hex
                db.execute(jobs.insert().values(id=job_id, request_id=payload['request_id'],
                    article_id=str(a['content_id']), state='queued', created_at=now(), input=payload,
                    policy=policy, delivery='pending'))
                old = db.execute(select(jobs).where(jobs.c.id == job_id)).mappings().one()
            upsert(db, aliases, {'id': payload['request_id'], 'job_id': old['id'],
                'content_id': str(a['content_id']), 'policy_id': payload['policy_bundle_id']})
            return dict(old), created

    def draining(self, db=None):
        if db is None:
            with self.engine.connect() as conn:
                return self.draining(conn)
        return bool(db.scalar(select(settings.c.body).where(settings.c.id == 'draining')))

    def set_draining(self, value):
        with self.engine.begin() as db:
            lock(db, 'submit')
            upsert(db, settings, {'id': 'draining', 'body': bool(value)})

    def activity(self):
        with self.engine.connect() as db:
            active = db.scalar(select(func.count()).select_from(jobs).where(jobs.c.state.in_(['queued', 'running'])))
            delivery = db.scalar(select(func.count()).select_from(jobs).where(jobs.c.state == 'completed', jobs.c.delivery == 'pending'))
        return {'draining': self.draining(), 'active_jobs': active, 'pending_delivery': delivery,
                'safe_to_replace': not active and not delivery}

    def finish(self, job_id, result, report=None):
        from .report import presentation
        if report is not None and result.get('run_status') == 'COMPLETED':
            result = presentation(result)
        super().finish(job_id, result, report)

    def verified_date(self, article_id, version):
        with self.engine.connect() as db:
            return db.scalar(select(dates.c.body).where(dates.c.id == f'{article_id}:{version}'))

    def save_date(self, article, date):
        with self.engine.begin() as db:
            lock(db, 'date:' + str(article['content_id']))
            old = db.scalar(select(dates.c.body).where(dates.c.id == f"{article['content_id']}:{article['version']}"))
            if old:
                if (old['lower'], old['upper']) != (date['lower'], date['upper']):
                    raise ValueError('VERIFIED_DATE_CONFLICT')
                return
            upsert(db, dates, {'id': f"{article['content_id']}:{article['version']}",
                'content_id': str(article['content_id']), 'version': article['version'], 'body': date})


def record_audit(db, action, target, details=None):
    db.execute(audit.insert().values(id=uuid4().hex, created_at=now(), action=action,
        target=str(target), details=details or {}))
