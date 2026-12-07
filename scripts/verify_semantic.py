"""One unresearched article, real Connector, real embeddings, isolated disposable databases."""
import json
import math
import os
import tempfile
import time
import socket
from contextlib import contextmanager
from pathlib import Path
from threading import Thread
from unittest.mock import patch

import uvicorn
from sqlalchemy import create_engine, event, func, select, text

from connector_app.app import create_app
from radar5.retrieval.business_store import RadarStore, jobs
from radar5.retrieval.connector import ConnectorClient
from radar5.domain.research_session import ResearchSession
from radar5.retrieval.vector_index import MODEL_REPO, MODEL_REVISION, heads, monitor_status, passages, versions, watch_index
from radar5.domain.website_contracts import digest

QUERY = "服务器里发热的芯片可以怎样降温"
FIRST = "Liquid flows through a metal cold plate and carries heat away from the processor."
SECOND = "An immersion bath now removes heat directly from the processor in the server."


@contextmanager
def serve_app(app):
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        worker = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        worker.start()
        deadline = time.monotonic() + 30
        try:
            while not server.started:
                if not worker.is_alive() or time.monotonic() >= deadline:
                    raise RuntimeError("Fixture Connector failed to start")
                time.sleep(0.05)
            yield f"http://127.0.0.1:{port}"
        finally:
            server.should_exit = True
            worker.join(timeout=30)



@contextmanager
def serve_connector(source, key):
    with serve_app(create_app(engine=source, token=key)) as base:
        client = ConnectorClient(base_url=base+"/v1", token=key)
        try:
            yield client
        finally:
            client.close()
            source.dispose()


def verify(directory):
    source = create_engine("sqlite:///" + str(directory/"website.sqlite"))
    # Only accept a fresh disposable database explicitly named for this test.
    db_url = os.getenv("RADAR_DISPOSABLE_PILOT_DB")
    if db_url and not db_url.endswith("/radar_semantic_pilot_fixture"):
        raise ValueError("Use a dedicated empty radar_semantic_pilot_fixture database")
    store = RadarStore(db_url or "sqlite:///" + str(directory/"agent.sqlite"))
    from sqlalchemy import inspect
    if inspect(store.engine).get_table_names():
        raise ValueError("Pilot requires an empty test database")
    store.initialize()
    with source.begin() as db:
        for ddl in (
            "CREATE TABLE content(id integer primary key,title text,url text,publish_date text,full_text text,status text,source_id integer)",
            "CREATE TABLE source(id integer primary key,raw_text text,fetch_date text,updated_at text)",
            "CREATE TABLE content_feedback(id integer,content_id integer,feedback_type text,note text,learned_rule text,created_at text)",
        ):
            db.execute(text(ddl))
    key = "synthetic-article-integration-token"
    with serve_connector(source, key) as connector:
        fields = dict(title="Test query context",url="https://example.test/query",text="Read historical evidence.")
        probe = dict(content_id=2, version=digest(fields), published_at="2099-01-01T00:00:00+00:00",
                     observed_at=None,body_kind="full_text",**fields)
        session = ResearchSession({"created_at":probe["published_at"], "input":{"article":probe}, "policy":{}},
                                  store, connector)
        result = []
        def original(sentence):
            return "\n\n".join(["Annual sales and currency exchange rates increased.", sentence,
                               "The factory cafeteria introduced vegetarian meals."])
        def wait_version(expected):
            deadline = time.monotonic()+900
            while time.monotonic()<deadline:
                with store.engine.connect() as db:
                    v = db.scalar(select(versions.c.version).join(heads, heads.c.snapshot_id==versions.c.id))
                    state = db.scalar(select(monitor_status.c.state))
                if v == expected:
                    return
                if state and state.startswith("retry:"):
                    raise AssertionError(f"Index worker failed: {state}")
                time.sleep(1)
            raise AssertionError("Index watcher did not publish expected version")
        def check(sentence):
            live = connector.article(1)
            wait_version(live.version)
            hits = session.search_sources(QUERY)
            hit = hits[0]
            assert hit["offset"] == 1 and hit["version"] == live.version, hits
            assert hit["routes"] == {"vector":1}, hits
            ref = session.read(hit["source"],hit["offset"])["spans"][0]
            assert ref["quote"] == sentence and ref["version"] == live.version
            assert session.authorize(ref,{}) == hit["source"]
            mixed = session.search_sources("processor")[0]
            assert set(mixed["routes"]) == {"lexical","vector"}
            result.append({"version":live.version, "source":hit["source"], "offset":hit["offset"],
                           "routes":hit["routes"], "mixed_routes":mixed["routes"],"citation":ref["citation_id"],
                           "quote":ref["quote"]})
        with patch.dict(os.environ, RADAR_INDEX_ARTICLE_ID="1",RADAR_INDEX_POLL_SECONDS="1"):
            with watch_index(store,connector):
                with source.begin() as db:
                    db.execute(text("INSERT INTO source VALUES (1,:body,NULL,NULL)"),{"body":original(FIRST)})
                    db.execute(text("INSERT INTO content VALUES (1,'Company bulletin','https://example.test/bulletin',"
                                    "'2025-01-01T00:00:00+00:00',:meta,'public',1)"),
                               {"meta":json.dumps({"kind":"monitored_site"})})
                check(FIRST)
                index = store.document_index
                with index.lock:
                    with source.begin() as db:
                        db.execute(text("UPDATE source SET raw_text=:body WHERE id=1"), {"body":original(SECOND)})
                    def interrupt_publish(conn, cursor, statement, parameters, context, executemany):
                        if statement.startswith("INSERT INTO radar5_index_heads"):
                            raise InterruptedError("simulated interruption before index commit")
                    event.listen(store.engine, "before_cursor_execute", interrupt_publish)
                    try:
                        try:
                            index._sync()
                        except InterruptedError:
                            pass
                        else:
                            raise AssertionError("Test did not interrupt publication")
                    finally:
                        event.remove(store.engine, "before_cursor_execute", interrupt_publish)
                    with store.engine.connect() as db:
                        assert db.scalar(select(func.count()).select_from(versions)) == 1
                        assert db.scalar(select(func.count()).select_from(passages)) == 3
                    assert not session.search_sources(QUERY), "Stale version escaped during update"
                check(SECOND)
                from datetime import datetime
                before_update = datetime.fromisoformat("2025-02-01T00:00:00+00:00")
                with patch.object(session, "cutoff", before_update):
                    assert not session.search_sources("processor"), "Future revision escaped cutoff"
                embedder = store.document_index.embedder
                probe_dimensions = None
                if not db_url:
                    probe_vector = embedder.provider.embed(["离线 CPU 查询验证"], purpose="QUERY")[0]
                    probe_dimensions = len(probe_vector)
                    assert probe_dimensions == 384 and math.isclose(math.hypot(*probe_vector), 1.0, rel_tol=1e-5)
                before = embedder.usage()
                assert store.document_index.sync()=="unchanged"
                assert store.document_index.embedder.usage()==before
                with store.engine.connect() as db:
                    assert db.scalar(select(func.count()).select_from(passages))==6
                    assert db.scalar(select(func.count()).select_from(versions))==2
                    assert db.scalar(select(func.count()).select_from(jobs))==0
                    old = db.scalar(select(versions.c.snapshot).where(versions.c.version==result[0]["version"]))
                    assert old["text"] == original(FIRST)
                with source.begin() as db:
                    db.execute(text("UPDATE content SET full_text='{}' WHERE id=1"))
                assert not session.search_sources(QUERY), "Revoked article remained searchable"
                assert index.sync() == "unavailable"
                with source.begin() as db:
                    db.execute(text("UPDATE content SET full_text=:meta WHERE id=1"),
                               {"meta":json.dumps({"kind":"media_brief_site"})})
                    db.execute(text("UPDATE source SET raw_text=:body WHERE id=1"), {"body":original(FIRST)})
                index.sync()
                assert session.search_sources(QUERY)[0]["version"] == result[0]["version"]
                with patch.object(session, "cutoff", before_update):
                    assert not session.search_sources("processor"), "Restored version escaped cutoff"
                print(json.dumps({"versions":result,"archived_old_version":True,"research_jobs":0,
                      "database":store.engine.dialect.name, "pgvector":store.document_index.pgvector,
                      "model":MODEL_REPO,"revision":MODEL_REVISION,"dimension":384,
                      "articles_indexed":1,"backfilled":0,"passages":6,"active_passages_before_revocation":3,
                      "cutoff_and_revocation_checked":True,"restored_media_version_checked":True,
                      "interrupted_publish_recovered":True,
                      "unchanged_reindex_cost":0,
                      "uncached_cpu_probe_dimensions":probe_dimensions,
                      "cumulative_embedding_usage_in_data_volume":before},ensure_ascii=False),flush=True)
    store.engine.dispose()
    source.dispose()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        verify(Path(directory))
