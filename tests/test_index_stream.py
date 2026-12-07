from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

from sqlalchemy import create_engine, select

from radar5.retrieval.index_sync import Coordinator, queue, request_backfill, schema, streams


def test_feed_outage_preserves_start_boundary_and_reports_recovery(tmp_path):
    engine = create_engine("sqlite:///" + str(tmp_path / "index.sqlite"))
    schema.create_all(engine)
    client = Mock()
    index = SimpleNamespace(engine=engine, connector=client, sync=Mock(return_value="indexed"))
    coordinator = Coordinator(index)
    client.changes.side_effect = TimeoutError()
    coordinator.tick(Event())
    with engine.connect() as db:
        state = db.execute(select(streams)).mappings().one()
        assert state["error"] == "TimeoutError" and state["after_id"] == -1
    page = dict(items=[dict(content_id=7,version="new",changed_us=200000003)], more=False,
                until_us=200000004,cursor=[200000003,7])
    client.changes.side_effect = [{"until_us":200000000}, page]
    coordinator.tick(Event())
    index.sync.assert_called_once_with(7)
    with engine.connect() as db:
        assert db.scalar(select(streams.c.after_us)) == page["until_us"]
        assert db.scalar(select(streams.c.error)) is None
        assert db.scalar(select(queue.c.state)) == "done"
    engine.dispose()


def test_stalled_backfill_cursor_does_not_skip_or_reset(tmp_path):
    engine = create_engine("sqlite:///" + str(tmp_path / "work.sqlite"))
    schema.create_all(engine)
    assert request_backfill(engine) and not request_backfill(engine)
    client = Mock()
    client.changes.return_value = {"items":[],"more":True,"until_us":100,"cursor":[0,0]}
    coord = Coordinator(SimpleNamespace(engine=engine, connector=client))
    import pytest
    with pytest.raises(ValueError, match="advance"):
        coord.scan("backfill")
    with engine.connect() as db:
        row = db.execute(select(streams)).mappings().one()
        assert not row["finished"] and row["after_us"]==row["after_id"]==0
    engine.dispose()


def test_all_index_concurrent_version_checks_preserve_ranks_and_cutoff(tmp_path):
    import time
    from collections import Counter
    from datetime import UTC, datetime
    from threading import Barrier, Lock
    import httpx
    from sqlalchemy import text
    from radar5.domain.research_session import ResearchSession
    from radar5.retrieval.vector_index import ArticleIndex, versions, heads, passages
    from radar5.domain.website_contracts import ArticleInput, digest

    engine = create_engine("sqlite:///" + str(tmp_path / "ranks.sqlite"))
    connector = Mock()
    index = ArticleIndex.__new__(ArticleIndex)
    index.engine, index.connector, index.config = engine, connector, "offline-rank-test"
    index.pgvector, index.article_id = False, None
    index.embedder = Mock()
    index.embedder.embed_query.return_value = [1., 0.]
    index.initialize()
    cutoff = datetime(2026, 7, 1, tzinfo=UTC)
    records = {}
    with engine.begin() as db:
        for i in range(1, 7):
            fields = dict(title=f"Article {i}", url=f"https://example.test/{i}", text="cooling")
            version = digest(fields)
            records[i] = ArticleInput(content_id=i, version=version, **fields, body_kind="full_text",
                observed_at=None, published_at=cutoff.replace(month=3 if i != 3 else 7))
            db.execute(versions.insert().values(id=str(i),article_id=i,config=index.config,
                version="stale" if i == 5 else version, snapshot={}, count=1,
                updated_version_at=cutoff.replace(month=8).isoformat() if i == 6 else None))
            db.execute(heads.insert().values(article_id=i,snapshot_id=str(i)))
            db.execute(passages.insert().values(id=str(i),snapshot_id=str(i),offset=0,terms="cooling",embedding=[1.,0.]))
            db.execute(text("INSERT INTO radar5_passage_fts VALUES (:id, 'cooling')"), {"id":str(i)})
    counts, guard, gate = Counter(), Lock(), Barrier(4, timeout=4)

    def article(cid):
        with guard:
            counts[cid] += 1
        if cid <= 4:
            gate.wait()
            time.sleep(.01 * (4-cid))
        if cid == 4:
            resp = httpx.Response(403, request=httpx.Request("GET", "https://example.test/4"))
            resp.raise_for_status()
        return records[cid]

    connector.article.side_effect = article
    current = records[3].model_copy(update={"content_id":99}).model_dump(mode="json")
    job = dict(input={"article":current}, policy={}, created_at=cutoff.isoformat())
    session = ResearchSession(job, SimpleNamespace(document_index=index), connector)
    hits = session.search_sources("cooling")
    connector.search_history.assert_not_called()
    assert [h["content_id"] for h in hits] == [1,2]
    assert [h["routes"] for h in hits] == [{"vector":i, "lexical":i} for i in (1,2)]
    assert counts == {i:1 for i in records}
    assert [h["score"] for h in hits] == [2/61, 2/62]
    connector.search_history.return_value = []
    session.store.document_index = SimpleNamespace(article_id=1, search=lambda *args: [])
    session.search_sources("cooling")
    session.store.document_index = None
    session.search_sources("cooling")
    assert connector.search_history.call_count == 2
    engine.dispose()
