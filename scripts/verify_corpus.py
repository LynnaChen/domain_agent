"""Local multi-article acceptance using real Connector HTTP, local model and disposable databases."""
from contextlib import contextmanager
import json
import os
import tempfile
from pathlib import Path
from datetime import datetime, timedelta, UTC
from threading import Event
from unittest.mock import patch

from sqlalchemy import create_engine, text, inspect, select, func
from verify_semantic import serve_app, serve_connector, FIRST, SECOND, QUERY
from radar5.retrieval.connector import ConnectorClient
from radar5.retrieval.business_store import RadarStore, jobs
from radar5.retrieval.index_sync import Coordinator, request_backfill, queue, streams
from radar5.domain.research_session import ResearchSession
from radar5.retrieval.vector_index import ArticleIndex, watch_index
from radar5.domain.website_contracts import digest


def browser_check(store, connector):
    from compat.review import install_review
    from compat.store import metadata
    from fastapi import FastAPI
    from playwright.sync_api import sync_playwright, expect
    metadata.create_all(store.engine)
    app = FastAPI()
    install_review(app, store, connector)
    with serve_app(app) as base, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(base+"/review")
        page.get_by_role("button",name="文章搜索与索引").click()
        expect(page.locator("#index-status")).to_contain_text("已索引 3 篇")
        page.locator("#index-query").fill("optical fiber")
        page.get_by_role("button",name="搜索",exact=True).click()
        row = page.locator("#index-results article").first
        expect(row).to_contain_text("摘要")
        expect(row).to_contain_text("vector")
        expect(row).to_contain_text("lexical")
        expect(row.locator("a")).to_have_attribute("href","https://example.test/4")
        expect(row).to_contain_text("offset 0")
        assert not errors,errors
        browser.close()


@contextmanager
def test_connector(source, key):
    url = os.getenv("RADAR_TEST_CONNECTOR_URL")
    if url:
        client = ConnectorClient(base_url=url, token=key)
        try:
            assert client.call("GET", "/capabilities")["write_mode"] == "report_only"
            yield client
        finally:
            client.close()
    else:
        with serve_connector(source,key) as client:
            yield client


def verify(tmp):
    source_url = os.getenv("RADAR_DISPOSABLE_SOURCE_DB")
    if source_url and not source_url.endswith("/radar_changes_source_fixture"):
        raise ValueError("Dedicated source fixture database required")
    source = create_engine(source_url or "sqlite:///" + str(tmp/"website.sqlite"))
    if inspect(source).get_table_names():
        raise ValueError("Use an empty source fixture")
    stamp_type = "timestamp" if source.dialect.name == "postgresql" else "TEXT"
    db_url = os.getenv("RADAR_DISPOSABLE_PILOT_DB")
    if db_url and not db_url.endswith("/radar_semantic_pilot_fixture"):
        raise ValueError("Dedicated test database required")
    store = RadarStore(db_url or "sqlite:///" + str(tmp/"agent.sqlite"))
    if inspect(store.engine).get_table_names():
        raise ValueError("Use an empty test database")
    store.initialize()
    with source.begin() as db:
        db.execute(text(f"CREATE TABLE content(id INTEGER PRIMARY KEY,title TEXT,url TEXT,publish_date TEXT,full_text TEXT,status TEXT,source_id INTEGER,created_at {stamp_type},updated_at {stamp_type})"))
        db.execute(text(f"CREATE TABLE source(id INTEGER PRIMARY KEY,raw_text TEXT,fetch_date TEXT,updated_at {stamp_type})"))
        db.execute(text("CREATE TABLE content_feedback(id INTEGER,content_id INTEGER,feedback_type TEXT,note TEXT,learned_rule TEXT,created_at TEXT)"))

    def add(cid, body, kind, stamp, dated=True, excerpt=False):
        with source.begin() as db:
            db.execute(text("INSERT INTO source VALUES (:id,:body,NULL,:stamp)"),dict(id=cid,body=body,stamp=stamp))
            db.execute(text("INSERT INTO content VALUES (:id,:title,:url,:date,:meta,'public',:id,:stamp,:stamp)"),
                       dict(id=cid,title=f"Bulletin {cid}",url=f"https://example.test/{cid}",stamp=stamp,
                            date="2025-01-01T00:00:00+00:00" if dated else None,
                            meta=json.dumps(dict(kind=kind,detail_source="feed_summary" if excerpt else "detail_page"))))
    key = "corpus-acceptance-local-only-key"
    old = "2024-01-01T00:00:00+00:00"
    recent = (datetime.now(UTC)-timedelta(seconds=5)).isoformat()
    add(1, "The warehouse stores heavy machinery.", "monitored_site", old)
    add(2, "Unlisted private memo.", "private", old)
    active = Event()
    with test_connector(source,key) as connector, patch.dict(os.environ,RADAR_INDEX_PAGE_SIZE="1"):
        def reopen():
            idx = ArticleIndex(store.engine,connector,None,os.environ["AGENT_DATA_DIR"])
            idx.initialize()
            store.document_index = idx
            return idx, Coordinator(idx)
        index, sync = reopen()
        def drain():
            for _ in range(50):
                if sync.tick(active) != "busy":
                    return
            raise AssertionError("Feed did not finish")
        drain()
        assert index.status()["articles"] == 0
        add(3, "Quarterly sales.\n\n"+FIRST, "monitored_site",recent)
        add(4, "An optical fiber carries high speed signals.", "media_brief_site",recent,False,True)
        sync.tick(active)
        index, sync = reopen()
        drain()
        assert index.status()["articles"] == 2, index.status()
        assert request_backfill(store.engine) and not request_backfill(store.engine)
        sync.tick(active)
        index, sync = reopen()
        drain()
        assert index.status()["articles"] == 3 and index.status()["backfill"] == 1
        fields = dict(title="Current",url="https://example.test/current",text="Research query.")
        article = dict(content_id=10, version=digest(fields), published_at="2099-01-01T00:00:00+00:00",
                       observed_at=None, body_kind="full_text", **fields)
        session = ResearchSession({"created_at":article["published_at"],"input":{"article":article},"policy":{}},
                                  store, connector)
        hit = session.search_sources(QUERY)[0]
        assert hit["content_id"] == 3 and hit["routes"] == {"vector":1} and hit["offset"] == 1, hit
        assert session.read(hit["source"],hit["offset"])["spans"][0]["quote"] == FIRST
        assert all(h["content_id"] != 4 for h in session.search_sources("optical fiber"))
        before = index.embedder.usage()
        media = index.search(None,"optical fiber")[0]
        assert media["content_id"] == 4 and media["body_kind"] == "excerpt"
        assert set(media["routes"]) == {"lexical","vector"} and index.embedder.usage()==before
        with source.begin() as db:
            db.execute(text("UPDATE source SET raw_text=:body,updated_at=:t WHERE id=3"),
                       {"body":"Quarterly sales.\n\n"+SECOND,"t":datetime.now(UTC).isoformat()})
        with patch.object(index, "sync", side_effect=RuntimeError("test interruption")):
            drain()
        assert index.status()["retry"] == 1 and all(h["content_id"]!=3 for h in session.search_sources(QUERY))
        with store.engine.begin() as db:
            db.execute(queue.update().where(queue.c.state=="retry").values(retry_at=old))
        index, sync = reopen()
        drain()
        new = session.search_sources(QUERY)[0]
        assert new["snippet"] == SECOND and new["version"] != hit["version"]
        used = index.embedder.usage()
        drain()
        assert index.embedder.usage() == used
        with source.begin() as db:
            db.execute(text("UPDATE content SET full_text='{}' WHERE id=1"))
        assert all(h["content_id"]!=1 for h in index.search(None,"warehouse"))
        with store.engine.connect() as db:
            assert db.scalar(select(func.count()).select_from(jobs)) == 0
            expected_pg = os.getenv("RADAR_TEST_REQUIRE_PGVECTOR")
            if expected_pg is not None:
                assert index.pgvector == (expected_pg == "1")
            if index.pgvector:
                assert db.scalar(text("SELECT bool_and(vector_dims(vec)=384) FROM radar5_index_passages"))
        if os.getenv("RADAR_TEST_BROWSER") == "1":
            browser_check(store, connector)
        stats = index.status()
        # Exercise the production lifespan hook, with a new source ID inserted after startup.
        with patch.dict(os.environ, RADAR_INDEX_MODE="all", RADAR_INDEX_POLL_SECONDS="1"):
            with watch_index(store,connector):
                add(8,"A newly ingested battery announcement.", "monitored_site",datetime.now(UTC).isoformat())
                import time
                deadline = time.monotonic()+120
                while store.document_index.status()["articles"] < 4:
                    if time.monotonic()>deadline:
                        raise AssertionError("Running worker missed a new article")
                    time.sleep(0.5)
        print(json.dumps(dict(status=stats,watcher_discovered_new_id=True,source_db=source.dialect.name,
                              external_connector=bool(os.getenv("RADAR_TEST_CONNECTOR_URL")),first=hit,revised=new,media=media,backend=store.engine.dialect.name,
                              browser_checked=os.getenv('RADAR_TEST_BROWSER')=='1',cursor_restart=True,retry_restart=True,duplicate_cost=0,research_jobs=0),
                         ensure_ascii=False),flush=True)
    store.engine.dispose()
    source.dispose()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        verify(Path(work))
