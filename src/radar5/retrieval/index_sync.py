"""The single Agent worker owns scanning and publication. CLI only requests history."""
import argparse
from datetime import UTC, datetime, timedelta
import os
import sqlite3

from sqlalchemy import BigInteger, Column, Integer, String, Table, create_engine, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from radar5.retrieval.vector_index import heads, passages, schema, versions

streams = Table("radar5_index_streams", schema, Column("name", String(20), primary_key=True),
                Column("after_us", BigInteger, nullable=False), Column("after_id", Integer, nullable=False),
                Column("upper_us", BigInteger), Column("finished", Integer, nullable=False),
                Column("last_sync", String(48)), Column("error", String(120)))
queue = Table("radar5_index_work", schema, Column("article_id", Integer, primary_key=True),
              Column("version", String(64)), Column("stamp", BigInteger, nullable=False),
              Column("origin", String(20), nullable=False), Column("state", String(20), nullable=False),
              Column("attempts", Integer, nullable=False), Column("retry_at", String(48)),
              Column("error", String(120)), Column("indexed", Integer, nullable=False))


def now():
    return datetime.now(UTC).isoformat()


def request_backfill(engine):
    with engine.begin() as db:
        insert = pg_insert if db.dialect.name == "postgresql" else sqlite_insert
        result = db.execute(insert(streams).values(name="backfill", after_us=0, after_id=0,
                            finished=0).on_conflict_do_nothing(index_elements=["name"]).returning(streams.c.name))
        return result.scalar_one_or_none() is not None


class Coordinator:
    def __init__(self, index):
        self.index = index
        self.engine = index.engine
        self.page_size = int(os.getenv("RADAR_INDEX_PAGE_SIZE", "50"))
        self.overlap = int(os.getenv("RADAR_INDEX_OVERLAP_SECONDS", "120")) * 1_000_000
        if not 1 <= self.page_size <= 200 or self.overlap < 0:
            raise ValueError("Invalid change-feed page size or overlap")

    def scan(self, name):
        with self.engine.connect() as db:
            row = db.execute(select(streams).where(streams.c.name == name)).mappings().first()
        if row is None or row["after_id"] == -1:
            if name == "backfill":
                return False
            if row is None:
                # Record activation before contacting the Connector so an initial outage cannot
                # move the starting boundary past articles committed while it was unavailable.
                started = int(datetime.now(UTC).timestamp() * 1_000_000)
                with self.engine.begin() as db:
                    db.execute(streams.insert().values(name=name, after_us=started, after_id=-1, finished=0))
            else:
                started = row["after_us"]
            baseline = min(started, self.index.connector.changes(clock_only=True)["until_us"])
            with self.engine.begin() as db:
                db.execute(streams.update().where(streams.c.name == name).values(
                    after_us=baseline, after_id=0, finished=1))
            row = dict(after_us=baseline, after_id=0, upper_us=None, finished=1)
        if name == "backfill" and row["finished"]:
            return False
        after, aid = row["after_us"], row["after_id"]
        if name == "incremental" and row["finished"]:
            after, aid = max(0, after-self.overlap), 0
        page = self.index.connector.changes(after, aid, row["upper_us"], self.page_size)
        if page["more"] and tuple(page["cursor"]) <= (after, aid):
            raise ValueError("Connector cursor did not advance")
        with self.engine.begin() as db:
            for item in page["items"]:
                cid = item["content_id"]
                old = db.execute(select(queue).where(queue.c.article_id == cid)).mappings().first()
                values = dict(version=item["version"], stamp=item["changed_us"], state="pending",
                              attempts=0, error=None, retry_at=None)
                if old is None:
                    db.execute(queue.insert().values(article_id=cid, origin=name, indexed=0, **values))
                elif item["changed_us"] >= old["stamp"] and (
                    old["stamp"] != item["changed_us"] or old["version"] != item["version"]):
                    db.execute(queue.update().where(queue.c.article_id == cid).values(**values))
            cursor = page["cursor"] if page["more"] else [page["until_us"], 0]
            db.execute(streams.update().where(streams.c.name == name).values(
                after_us=cursor[0], after_id=cursor[1], upper_us=page["until_us"] if page["more"] else None,
                finished=int(not page["more"]), last_sync=now(), error=None))
        return page["more"]

    def tick(self, stop):
        more = False
        for name in ("incremental", "backfill"):
            try:
                more |= self.scan(name)
            except Exception as exc:
                with self.engine.begin() as db:
                    db.execute(streams.update().where(streams.c.name == name).values(error=type(exc).__name__))
                from radar5.retrieval.vector_index import log
                log.warning("%s feed: %s", name, type(exc).__name__)
        with self.engine.connect() as db:
            ready = db.execute(select(queue).where((queue.c.state == "pending") |
                ((queue.c.state == "retry") & (queue.c.retry_at <= now()))).order_by(
                    queue.c.attempts, queue.c.stamp, queue.c.article_id).limit(self.page_size)).mappings().all()
        for work in ready:
            if stop.is_set():
                break
            cid = work["article_id"]
            try:
                state = self.index.sync(cid)
                if state == "changed_during_indexing":
                    raise RuntimeError("Article changed before publication")
                values = dict(state=state if state == "unavailable" else "done", attempts=0,
                              indexed=int(state != "unavailable"), error=None, retry_at=None)
            except Exception as exc:
                attempts = work["attempts"] + 1
                due = datetime.now(UTC) + timedelta(seconds=min(3600, 5*2**min(attempts,10)))
                values = dict(state="retry", attempts=attempts, error=type(exc).__name__,retry_at=due.isoformat())
            with self.engine.begin() as db:
                db.execute(queue.update().where(queue.c.article_id == cid).values(**values))
        return "busy" if more or len(ready) == self.page_size else "idle"


def status(index):
    with index.engine.connect() as db:
        active = heads.join(versions, versions.c.id == heads.c.snapshot_id)
        count, chunks = db.execute(select(func.count(), func.sum(versions.c.count)).select_from(
            active).where(versions.c.config == index.config)).one()
        progress = [dict(row) for row in db.execute(select(streams)).mappings()]
        totals = dict(db.execute(select(queue.c.origin,func.count()).where(queue.c.indexed==1)
                                 .group_by(queue.c.origin)).all())
        pending = db.scalar(select(func.count()).select_from(queue).where(queue.c.state=="pending"))
        retry = db.scalar(select(func.count()).select_from(queue).where(queue.c.state=="retry"))
    calls = 0
    if index.embedder.path.exists():
        from contextlib import closing
        with closing(sqlite3.connect(index.embedder.path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='embedding_budgets'").fetchone():
                row = db.execute("SELECT calls FROM embedding_budgets WHERE budget_id=?",
                                 (index.embedder.budget.budget_id,)).fetchone()
                calls = row[0] if row else 0
    return dict(articles=count, active_passages=chunks or 0, pending=pending, retry=retry,
                incremental=totals.get("incremental",0), backfill=totals.get("backfill",0), embedding_calls=calls,
                streams=progress, model=index.embedder.config.model, dimension=index.dimension,
                pgvector=index.pgvector, mode="single" if index.article_id else "all")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Queue a resumable historical scan for the running all-article worker")
    parser.add_argument("command", choices=["backfill"])
    parser.parse_args()
    engine = create_engine(os.environ["RADAR_MEMORY_DATABASE_URL"])
    try:
        print("Backfill queued" if request_backfill(engine) else "Backfill already requested; see /review for progress")
    finally:
        engine.dispose()
