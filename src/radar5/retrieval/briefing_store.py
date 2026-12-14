"""Independent topic history in the Agent database. No article job or memory writes."""
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import JSON, Column, Integer, MetaData, String, Table, select

from radar5.domain.website_contracts import digest
from radar5.retrieval.business_store import lock_submissions


briefings = Table("radar5_briefings", MetaData(),
    Column("id", String(48), primary_key=True),
    Column("signature", String(64), nullable=False, index=True),
    Column("keywords", JSON, nullable=False),
    Column("days", Integer),
    Column("state", String(32), nullable=False),
    Column("created_at", String(48), nullable=False),
    Column("input", JSON, nullable=False),
    Column("result", JSON))


def normalize_keywords(keywords):
    if not isinstance(keywords, (tuple, list)) or not 1 <= len(keywords) <= 5:
        raise ValueError("INVALID_BRIEFING_KEYWORDS")
    unique = {}
    for value in keywords:
        if not isinstance(value, str):
            raise ValueError("INVALID_BRIEFING_KEYWORDS")
        keyword = " ".join(value.split())
        if not 1 <= len(keyword) <= 80 or not any(c.isalnum() for c in keyword):
            raise ValueError("INVALID_BRIEFING_KEYWORDS")
        unique.setdefault(keyword.casefold(), keyword)
    return list(unique.values())


class BriefingStore:
    def __init__(self, engine):
        self.engine = engine

    def initialize(self):
        briefings.create(self.engine, checkfirst=True)

    def submit(self, keywords, *, days=7, force=False):
        keywords = normalize_keywords(keywords)
        if days is not None and (type(days) is not int or days not in (1, 7, 30)):
            raise ValueError("INVALID_BRIEFING_WINDOW")
        signature = digest([sorted(word.casefold() for word in keywords), days])
        same = select(briefings).where(briefings.c.signature == signature)
        with self.engine.begin() as db:
            # Hold the common submission lock only for admission, never during inference.
            lock_submissions(db)
            active = same.where(briefings.c.state.in_(("queued", "running")))
            if db.execute(active.limit(1)).first():
                raise ValueError("BRIEFING_IN_PROGRESS")
            now = datetime.now(UTC)
            if not force:
                previous = db.execute(same.where(briefings.c.state == "completed")
                    .order_by(briefings.c.created_at.desc()).limit(1)).mappings().first()
                if previous and previous["result"].get("status") == "verified":
                    generated = datetime.fromisoformat(previous["result"]["generated_at"])
                    if timedelta() <= now - generated < timedelta(hours=1):
                        return dict(previous), False
            row = dict(id="brief-" + uuid4().hex, signature=signature, keywords=keywords,
                       days=days, state="running", created_at=now.isoformat(),
                       input={"keywords": keywords, "days": days, "force": force}, result=None)
            db.execute(briefings.insert().values(**row))
            return row, True

    def finish(self, row, result, *, draft=False):
        state = "draft" if draft else "completed"
        result = {**result, "generated_at": datetime.now(UTC).isoformat()}
        with self.engine.begin() as db:
            changed = db.execute(briefings.update().where(
                briefings.c.id == row["id"], briefings.c.state == "running"
            ).values(state=state, result=result))
            if changed.rowcount != 1:
                raise ValueError("BRIEFING_NOT_RUNNING")
        return {**row, "state": state, "result": result}

    def history(self, limit=30):
        if not 1 <= limit <= 100:
            raise ValueError("INVALID_HISTORY_LIMIT")
        query = select(briefings.c.id, briefings.c.keywords, briefings.c.days, briefings.c.created_at,
                       briefings.c.result["generated_at"].as_string().label("generated_at")
                       ).where(briefings.c.state == "completed").order_by(briefings.c.created_at.desc())
        with self.engine.connect() as db:
            return [dict(row) for row in db.execute(query.limit(limit)).mappings()]

    def get(self, briefing_id):
        with self.engine.connect() as db:
            row = db.execute(select(briefings).where(
                briefings.c.id == briefing_id, briefings.c.state == "completed"
            )).mappings().first()
            return dict(row) if row else None
