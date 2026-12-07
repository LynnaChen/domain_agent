"""Versioned article index, independent of research jobs and graph review."""
import json
import logging
import math
import os
import re
from collections import defaultdict
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from threading import Event, Lock, Thread

import httpx
from sqlalchemy import Column, Integer, JSON, MetaData, String, Table, Text, select, text
from sqlalchemy.exc import DBAPIError
from radar5.retrieval.embeddings import EmbeddingClient, EmbeddingConfig, LocalE5, MODEL_REPO, MODEL_REVISION, OpenAIEmbeddingProvider
from radar5.domain.research_session import source_spans
from radar5.domain.website_contracts import digest

log = logging.getLogger(__name__)
schema = MetaData()
versions = Table("radar5_index_versions", schema,
    Column("id", String(64), primary_key=True), Column("article_id", Integer, nullable=False),
    Column("version", String(64), nullable=False), Column("config", String(64), nullable=False),
    Column("snapshot", JSON, nullable=False), Column("count", Integer, nullable=False),
    Column("updated_version_at", String(48)))
passages = Table("radar5_index_passages", schema,
    Column("id", String(64), primary_key=True), Column("snapshot_id", String(64), index=True),
    Column("offset", Integer, nullable=False), Column("terms", Text, nullable=False),
    Column("embedding", JSON, nullable=False))
heads = Table("radar5_index_heads", schema, Column("article_id", Integer, primary_key=True),
              Column("snapshot_id", String(64), nullable=False))
monitor_status = Table("radar5_index_monitor", schema, Column("article_id", Integer, primary_key=True),
                       Column("state", String(100), nullable=False), Column("transition_at", String(48), nullable=False))


def terms(value):
    result = []
    for word in re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", value.casefold()):
        if len(word) > 1 and ord(word[0]) >= 0x3400:
            result.extend(word[i:i+2] for i in range(len(word)-1))
        else:
            result.append(word)
    return result


def cosine(left, right):
    denominator = math.sqrt(sum(x*x for x in left) * sum(y*y for y in right))
    return sum(x*y for x, y in zip(left, right, strict=True)) / denominator if denominator else 0.


class ArticleIndex:
    def __init__(self, engine, connector, article_id, data_dir):
        self.engine, self.connector, self.article_id = engine, connector, article_id
        self.lock = Lock()
        provider_name = os.getenv("RADAR_EMBEDDING_PROVIDER", "local")
        self.http = None
        if provider_name == "local":
            config = EmbeddingConfig(provider="onnx-cpu", model=MODEL_REPO, model_version=MODEL_REVISION,
                                     dimension=384)
            provider = LocalE5(data_dir)
            budget = dict(max_calls=100000, max_items=2000000, max_characters=1500000000)
        elif provider_name == "openai":
            config = EmbeddingConfig(provider="openai-compatible", model=os.environ["RADAR_EMBEDDING_MODEL"],
                model_version=os.environ["RADAR_EMBEDDING_MODEL_REVISION"],
                dimension=int(os.environ["RADAR_EMBEDDING_DIMENSION"]))
            budget = {name: int(os.environ["RADAR_EMBEDDING_"+name.upper()])
                      for name in ("max_calls", "max_items", "max_characters")}
            self.http = httpx.Client(trust_env=False, follow_redirects=False)
            provider = OpenAIEmbeddingProvider(self.http, endpoint=os.environ["RADAR_EMBEDDING_BASE_URL"],
                                               api_key=os.environ["RADAR_EMBEDDING_API_KEY"], model=config.model)
        else:
            raise ValueError("Unsupported RADAR_EMBEDDING_PROVIDER")
        self.dimension = config.dimension
        self.config = config.identity
        self.embedder = EmbeddingClient(Path(data_dir) / "embedding-cache.sqlite", config=config,
            budget={"budget_id": "pilot-" + config.identity, **budget}, provider=provider,
            access=lambda sid, action: action == "EMBED" and ((article_id is None and (sid == "corpus" or sid.isdecimal())) or sid == str(article_id)))
        self.pgvector = False

    def initialize(self):
        schema.create_all(self.engine)
        with self.engine.begin() as db:
            if db.dialect.name == "postgresql":
                db.execute(text("CREATE INDEX IF NOT EXISTS radar5_passage_fts ON radar5_index_passages "
                                "USING gin(to_tsvector('simple', terms))"))
                try:
                    with db.begin_nested():
                        db.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
                except DBAPIError as exc:
                    if getattr(exc.orig, "sqlstate", None) not in {"42501", "0A000", "58P01"}:
                        raise
                    log.info("Vector extension unavailable; using exact similarity")
                self.pgvector = self.dimension == 384 and bool(db.scalar(text("SELECT to_regtype('vector') IS NOT NULL")))
                if self.pgvector:
                    db.execute(text("ALTER TABLE radar5_index_passages ADD COLUMN IF NOT EXISTS vec vector(384)"))
                    db.execute(text("UPDATE radar5_index_passages SET vec=CAST(embedding::text AS vector(384)) "
                                    "WHERE vec IS NULL AND json_array_length(embedding)=384"))
                    db.execute(text("CREATE INDEX IF NOT EXISTS radar5_passage_cosine ON radar5_index_passages "
                                    "USING hnsw (vec vector_cosine_ops)"))
            else:
                db.execute(text("CREATE VIRTUAL TABLE IF NOT EXISTS radar5_passage_fts USING fts5(id UNINDEXED,terms)"))

    def sync(self, article_id=None):
        with self.lock:
            return self._sync(article_id)

    def _sync(self, article_id=None):
        article_id = article_id or self.article_id
        try:
            article = self.connector.article(article_id)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in (403, 404, 422):
                raise
            with self.engine.begin() as db:
                db.execute(heads.delete().where(heads.c.article_id == article_id))
            return "unavailable"
        if article.content_id != article_id:
            raise ValueError("CONNECTOR_ARTICLE_MISMATCH")
        key = digest([article_id, article.version, self.config])
        with self.engine.connect() as db:
            exists = db.scalar(select(versions.c.id).where(versions.c.id == key))
            active = db.scalar(select(heads.c.snapshot_id).where(heads.c.article_id == article_id))
            old_version = db.scalar(select(versions.c.version).where(versions.c.id == active))
            known = db.scalar(select(versions.c.id).where(versions.c.article_id == article_id).limit(1))
        if exists and active == key:
            return "unchanged"
        chunks = source_spans(article.text)
        if not chunks:
            raise ValueError("EMPTY_SOURCE")
        if not exists:
            values = self.embedder.embed_documents([{"text": chunk, "source_id": str(article_id)}
                                                   for chunk in chunks])
        if self.connector.article(article_id).version != article.version:
            return "changed_during_indexing"
        changed_at = datetime.now(UTC).isoformat() if known and old_version != article.version else None
        with self.engine.begin() as db:
            if not exists:
                db.execute(versions.insert().values(id=key, article_id=article_id, version=article.version,
                    config=self.config, snapshot=article.model_dump(mode="json"), count=len(chunks),
                    updated_version_at=changed_at))
                rows = [dict(id=digest([key, offset]), snapshot_id=key, offset=offset,
                             terms=" ".join(terms(article.title+" "+chunk)), embedding=values[offset])
                        for offset, chunk in enumerate(chunks)]
                db.execute(passages.insert(), rows)
                if self.pgvector:
                    db.execute(text("UPDATE radar5_index_passages SET vec=CAST(embedding::text AS vector(384)) "
                                    "WHERE snapshot_id=:key"), {"key":key})
                if db.dialect.name == "sqlite":
                    db.execute(text("INSERT INTO radar5_passage_fts(id,terms) VALUES (:id,:terms)"), rows)
            elif changed_at:
                db.execute(versions.update().where(versions.c.id == key).values(updated_version_at=changed_at))
            db.execute(heads.delete().where(heads.c.article_id == article_id))
            db.execute(heads.insert().values(article_id=article_id, snapshot_id=key))
        return "indexed"

    def search(self, session, query, limit=6):
        from radar5.retrieval.index_search import search
        return search(self, session, query, limit)

    def status(self):
        from radar5.retrieval.index_sync import status
        return status(self)


@contextmanager
def watch_index(store, connector, enabled=True):
    value = os.getenv("RADAR_INDEX_ARTICLE_ID", "").strip()
    mode = os.getenv("RADAR_INDEX_MODE", "single" if value else "all")
    if mode not in {"off", "single", "all"}:
        raise ValueError("Invalid RADAR_INDEX_MODE")
    if not enabled or mode == "off":
        yield
        return
    article_id = int(value) if mode == "single" else None
    interval = float(os.getenv("RADAR_INDEX_POLL_SECONDS", "60"))
    if (article_id is not None and article_id < 1) or not math.isfinite(interval) or interval < 1:
        raise ValueError("Expected a positive article ID and poll interval >= 1 second")
    index = ArticleIndex(store.engine, connector, article_id, os.getenv("AGENT_DATA_DIR", "/data"))
    from radar5.retrieval.index_sync import Coordinator
    index.initialize()
    coordinator = Coordinator(index) if mode == "all" else None
    store.document_index = index
    stop = Event()
    def monitor():
        previous = None
        while not stop.is_set():
            try:
                state = coordinator.tick(stop) if coordinator else index.sync()
            except Exception as exc:
                state = "retry:" + type(exc).__name__
            if coordinator:
                if state.startswith("retry:"):
                    log.warning("Article feed %s", state)
                stop.wait(0.1 if state == "busy" else interval)
                continue
            if previous != state:
                log.info("Article index id=%s state=%s", article_id, state)
                try:
                    with store.engine.begin() as db:
                        db.execute(monitor_status.delete().where(monitor_status.c.article_id == article_id))
                        db.execute(monitor_status.insert().values(article_id=article_id, state=state,
                                                                  transition_at=datetime.now(UTC).isoformat()))
                    previous = state
                except Exception as exc:
                    log.warning("Could not persist article index state: %s", type(exc).__name__)
            stop.wait(max(interval, 30) if state.startswith("retry:") else interval)
    thread = Thread(target=monitor, name="article-index", daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()
        store.document_index = None
        if index.http is not None:
            index.http.close()
