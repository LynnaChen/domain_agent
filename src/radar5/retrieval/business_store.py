"""Radar-owned tables. PostgreSQL in service; SQLite also runs isolated contract tests."""
from datetime import UTC, datetime, timedelta
from uuid import uuid4
from sqlalchemy import Column, Integer, MetaData, String, Text, JSON, Table, create_engine, select, update, or_, text
from radar5.domain.website_contracts import digest

metadata = MetaData()
jobs = Table("radar5_jobs", metadata,
    Column("id", String(48), primary_key=True), Column("request_id", String(128), unique=True, nullable=False),
    Column("article_id", String(24), index=True), Column("state", String(32), nullable=False),
    Column("created_at", String(48)), Column("input", JSON), Column("policy", JSON),
    Column("result", JSON), Column("delivery", String(32)), Column("retry_at", String(48)))
facts = Table("radar5_facts", metadata, Column("id", String(64), primary_key=True),
    Column("owner", Text), Column("subject", Text), Column("related_entity", Text),
    Column("body", JSON), Column("job_id", String(48)))
questions = Table("radar5_questions", metadata, Column("id", String(64), primary_key=True),
    Column("owner", Text), Column("subject", Text), Column("body", JSON),
    Column("job_id", String(48)), Column("resolution", String(64)))


relations = Table("radar5_source_relations", metadata, Column("id", String(64), primary_key=True),
    Column("owner", Text), Column("subject", Text), Column("related_entity", Text), Column("body", JSON))


call_limits = Table("radar5_model_usage", metadata, Column("article_id", String(32), primary_key=True),
                    Column("calls", Integer, nullable=False))


def insert_once(db, table, values):
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert
    insert = pg_insert if db.dialect.name == "postgresql" else sqlite_insert
    db.execute(insert(table).values(**values).on_conflict_do_nothing(index_elements=["id"]))


def now():
    return datetime.now(UTC).isoformat()


def lock_submissions(db):
    # The same transaction protects the idempotency lookup, active job lookup
    # and insert on both API entry points, including independent service instances.
    if db.dialect.name == "sqlite":
        db.exec_driver_sql("BEGIN IMMEDIATE")
    else:
        db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('submit', 0))"))


def active_job(db, article_id):
    return db.execute(select(jobs).where(jobs.c.article_id == str(article_id),
        jobs.c.state.in_(("queued", "running"))).order_by(jobs.c.created_at).limit(1)).mappings().first()


class RadarStore:
    def __init__(self, url):
        self.engine = create_engine(url, pool_pre_ping=True)

    def initialize(self):
        metadata.create_all(self.engine)

    def one(self, column, value):
        with self.engine.connect() as db:
            row = db.execute(select(jobs).where(column == value)).mappings().first()
            return dict(row) if row else None

    def submit(self, payload, policy):
        rid = payload["request_id"]
        job_id = "expert-" + uuid4().hex
        article_id = str(payload["article"]["content_id"])
        with self.engine.begin() as db:
            lock_submissions(db)
            old = db.execute(select(jobs).where(jobs.c.request_id == rid)).mappings().first()
            if old:
                if old["article_id"] != article_id or old["input"]["policy_bundle_id"] != payload["policy_bundle_id"]:
                    raise ValueError("REQUEST_ID_CONFLICT")
                return dict(old), False
            if active_job(db, article_id):
                raise ValueError("ARTICLE_RESEARCH_IN_PROGRESS")
            db.execute(jobs.insert().values(id=job_id, request_id=rid, article_id=article_id,
                state="queued", created_at=now(), input=payload, policy=policy, delivery="pending"))
            job = db.execute(select(jobs).where(jobs.c.id == job_id)).mappings().one()
            return dict(job), True

    def available_calls(self, article_id, per_job):
        import os
        cap = os.getenv("RADAR_ARTICLE_LIFETIME_CALLS")
        if not cap:
            return per_job
        with self.engine.connect() as db:
            used = db.scalar(select(call_limits.c.calls).where(call_limits.c.article_id == str(article_id))) or 0
        return max(0, min(per_job, int(cap) - used))

    def reserve_calls(self, article_id, count):
        """Atomically enforce a configured article-wide live-call allowance across restarts."""
        import os
        cap = os.getenv("RADAR_ARTICLE_LIFETIME_CALLS")
        if not cap:
            return True
        key = str(article_id)
        with self.engine.begin() as db:
            from sqlalchemy.dialects.postgresql import insert as pg_insert
            from sqlalchemy.dialects.sqlite import insert as sqlite_insert
            insert = pg_insert if db.dialect.name == "postgresql" else sqlite_insert
            db.execute(insert(call_limits).values(article_id=key,calls=0).on_conflict_do_nothing())
            return bool(db.execute(call_limits.update().where(call_limits.c.article_id==key,
                call_limits.c.calls + count <= int(cap)).values(calls=call_limits.c.calls+count)).rowcount)

    def claim(self, job_id):
        with self.engine.begin() as db:
            return bool(db.execute(update(jobs).where(jobs.c.id == job_id, jobs.c.state == "queued")
                                   .values(state="running")).rowcount)

    def recent(self, article_id):
        with self.engine.connect() as db:
            return db.execute(select(jobs).where(jobs.c.article_id == str(article_id))
                              .order_by(jobs.c.created_at.desc()).limit(10)).mappings().all()

    def next_jobs(self, state):
        cond = (jobs.c.state == "queued") if state == "queued" else (
            (jobs.c.state == "completed") & (jobs.c.delivery == "pending") &
            or_(jobs.c.retry_at == None, jobs.c.retry_at <= now()))
        with self.engine.connect() as db:
            return list(db.scalars(select(jobs.c.id).where(cond).order_by(jobs.c.created_at).limit(5)))

    def lookup(self, table, query, *, initial=False, limit=8):
        # Bind values and escape wildcards. Initial input may contain a known owner or product.
        from sqlalchemy import literal
        term = query.strip()[:4000]
        if not term:
            return []
        fields = [table.c.subject, table.c.owner]
        if table is facts or table is relations:
            fields.append(table.c.related_entity)
        def match(col):
            if initial:
                from sqlalchemy import func
                return (col != "") & (func.strpos(literal(term), col) > 0) if self.engine.dialect.name == "postgresql" else (
                    (col != "") & (func.instr(literal(term), col) > 0))
            return (col != "") & col.icontains(term, autoescape=True)
        statement = select(table).where(or_(*(match(c) for c in fields)))
        if table is questions:
            statement = statement.where(questions.c.resolution == None)
        with self.engine.connect() as db:
            return [dict(row) for row in db.execute(statement.order_by(table.c.id).limit(limit)).mappings()]

    def finish(self, job_id, result, report=None):
        # One transaction fixes the graded report, its delivery payload and all memory changes.
        with self.engine.begin() as db:
            changed = db.execute(update(jobs).where(jobs.c.id == job_id, jobs.c.state == "running")
                .values(state="completed" if report else "failed", result=result,
                        delivery="pending" if report else "draft")).rowcount
            if not changed or report is None:
                return
            ids = []
            for fact in report.facts:
                body = fact.model_dump()
                refs = {ref: result["references"][ref] for ref in sorted(set(fact.citations))}
                body["citations"] = sorted(refs)
                fid = digest(body)
                ids.append(fid)
                insert_once(db, facts, dict(id=fid, job_id=job_id, owner=fact.owner, subject=fact.subject,
                    related_entity=fact.related_entity, body={**body, "references": refs}))
                if fact.related_entity:
                    insert_once(db, relations, dict(id=fid, owner=fact.owner, subject=fact.subject,
                        related_entity=fact.related_entity, body={**body,"references":refs}))
            for q in report.open_questions:
                body = q.model_dump()
                insert_once(db, questions, dict(id=digest(body), owner=q.owner, subject=q.subject, body=body, job_id=job_id))
            for resolution in report.resolutions:
                fact = report.facts[resolution.fact_index]
                row = db.execute(select(questions).where(questions.c.id == resolution.question_id)
                                 .with_for_update()).mappings().one()
                if (row["owner"], row["subject"], row["body"]["event"]) != (fact.owner, fact.subject, fact.event):
                    raise ValueError("RESOLUTION_SUBJECT_MISMATCH")
                if row["resolution"] not in {None, ids[resolution.fact_index]}:
                    raise ValueError("QUESTION_RESOLUTION_CONFLICT")
                db.execute(questions.update().where(questions.c.id == row["id"]).values(resolution=ids[resolution.fact_index]))

    def delivery(self, job_id, status):
        with self.engine.begin() as db:
            db.execute(jobs.update().where(jobs.c.id == job_id, jobs.c.state == "completed",
                jobs.c.delivery.in_(["pending","blocked"])).values(delivery=status,
                    retry_at=(datetime.now(UTC) + timedelta(seconds=15)).isoformat() if status == "pending" else None))
