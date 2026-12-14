"""Rank active passages globally, then resolve authorized original texts for evidence."""
import json
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from itertools import batched
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import text
from radar5.retrieval.embeddings import LocalE5
from radar5.domain.briefing_types import briefing_date
from radar5.domain.research_session import source_spans
from radar5.domain.source import canonical_url
from radar5.domain.website_contracts import digest
from radar5.retrieval.vector_index import cosine, terms


def ranked_rows(engine, sql, params, batch):
    offset = 0
    while True:
        with engine.connect() as db:
            rows = db.execute(text(sql + " LIMIT :batch OFFSET :skip"),
                              {**params,"batch":batch,"skip":offset}).mappings().all()
        yield from rows
        if len(rows) < batch:
            break
        offset += batch


def search(index, session, query, limit=6):
    return _search(index, session, query, limit)


def _search(index, session, query, limit, *, topic_terms=None, documents=None,
            since=None, until=None, per_article=None):
    query = query.strip()
    if not query or len(query) > 500 or not 1 <= limit <= 20:
        raise ValueError("Invalid search query or limit")
    join = """ FROM radar5_index_passages p JOIN radar5_index_heads h ON h.snapshot_id=p.snapshot_id
               JOIN radar5_index_versions v ON v.id=h.snapshot_id """
    where = " WHERE v.config=:config"
    args = {"config":index.config}
    if index.article_id is not None:
        where += " AND h.article_id=:article"
        args["article"] = index.article_id
    if session is not None:
        where += " AND h.article_id<>:current"
        args["current"] = session.article["content_id"]
    select_cols = "SELECT p.id,h.article_id,v.version,v.updated_version_at,p.offset AS pos"
    if topic_terms:
        select_cols += ",p.terms"
    with index.engine.connect() as db:
        if not db.scalar(text("SELECT 1" + join + where + " LIMIT 1"), args):
            return []
        if session is None:
            # Anonymous diagnostics must not charge cloud credentials or write query/budget rows.
            if not isinstance(index.embedder.provider, LocalE5):
                raise ValueError("Review search requires the local embedding model")
            needle = index.embedder.provider.embed([query], purpose="QUERY")[0]
        else:
            needle = index.embedder.embed_query(query, source_ids=[str(index.article_id or "corpus")])
        if index.pgvector:
            similarity = ",1 - (p.vec <=> CAST(:needle AS vector)) AS similarity" if topic_terms else ""
            semantic = ranked_rows(index.engine, select_cols + similarity + join + where + " AND p.vec IS NOT NULL "
                                   "ORDER BY p.vec <=> CAST(:needle AS vector), p.id",
                                   {**args,"needle":json.dumps(needle)}, max(32, 4*limit))
        else:
            rows = db.execute(text(select_cols + ",p.embedding" + join + where), args).mappings()
            def distance(row):
                vec = row["embedding"]
                return -cosine(needle, json.loads(vec) if isinstance(vec, str) else vec), row["id"]
            semantic = sorted(rows, key=distance)
        keywords = list(dict.fromkeys(terms(query)))
        lexical = []
        if keywords:
            if db.dialect.name == "postgresql":
                sql = select_cols + join + where + """ AND to_tsvector('simple',p.terms) @@ to_tsquery('simple',:q)
                      ORDER BY ts_rank_cd(to_tsvector('simple',p.terms),to_tsquery('simple',:q)) DESC,p.id"""
                expr = " | ".join(keywords)
            else:
                sql = select_cols + join + " JOIN radar5_passage_fts ON radar5_passage_fts.id=p.id " + where
                sql += " AND radar5_passage_fts MATCH :q ORDER BY bm25(radar5_passage_fts),p.id"
                expr = " OR ".join('"'+term+'"' for term in keywords)
            lexical = ranked_rows(index.engine, sql, {**args,"q":expr}, max(32, 4*limit))

    if documents is None:
        documents = {}
    hits = {}
    ranks = defaultdict(dict)

    def resolve(cid):
        try:
            article = index.connector.article(cid)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in (403, 404, 422):
                raise
            article = None
        if article and session is not None:
            source_update = article.date_provenance.get("source_updated_at")
            unknown_update = article.date_provenance.get("raw_source_updated_at") and not source_update
            if (unknown_update or not article.published_at or article.published_at >= session.cutoff
                    or (source_update and datetime.fromisoformat(source_update) > session.cutoff)
                    or (article.observed_at and article.observed_at > session.cutoff)):
                article = None
        date_basis = None
        if article and topic_terms:
            date_basis = briefing_date(article, since=since, until=until)
            if date_basis is None:
                article = None
        return article, source_spans(article.text) if article else [], date_basis

    with ThreadPoolExecutor(max_workers=4, thread_name_prefix="radar-source-check") as pool:
        for route, rows in (("lexical", lexical), ("vector", semantic)):
            rank = 0
            article_counts = defaultdict(int)
            if topic_terms:
                rows = (row for row in rows if _relevant(row, topic_terms, needle))
            for batch in batched(rows, 4):
                for row in batch:
                    cid = row["article_id"]
                    if cid not in documents:
                        documents[cid] = pool.submit(resolve, cid)
                for row in batch:
                    cid = row["article_id"]
                    article, spans, date_basis = documents[cid].result()
                    if not article or article.content_id != cid or article.version != row["version"]:
                        continue
                    if topic_terms and (article_counts[cid] >= per_article or not 0 <= row["pos"] < len(spans)):
                        continue
                    updated = row["updated_version_at"]
                    if session is not None and updated and datetime.fromisoformat(updated) > session.cutoff:
                        continue
                    rank += 1
                    if topic_terms:
                        article_counts[cid] += 1
                    pid = row["id"]
                    ranks[pid][route] = rank
                    if pid not in hits:
                        source = (session.register_article(article.model_dump(mode="json")) if session else
                                  f"kg:content:{cid}@{article.version}")
                        hits[pid] = dict(source=source, content_id=cid, title=article.title, url=article.url,
                                         version=article.version, offset=row["pos"], snippet=spans[row["pos"]],
                                         body_kind=article.body_kind)
                        if topic_terms:
                            hits[pid].update(published_at=article.published_at.isoformat() if article.published_at else None,
                                             date_basis=date_basis, text_hash=digest(article.text))
                    if rank >= limit:
                        break
                if rank >= limit:
                    break
    for pid, hit in hits.items():
        hit.update(routes=ranks[pid], score=sum(1/(60+n) for n in ranks[pid].values()))
    return [hits[k] for k in sorted(hits, key=lambda k:(-hits[k]["score"], k))[:limit]]


# Nearest neighbours always exist, even for an unrelated query. A semantic-only
# candidate must clear an absolute cosine floor, not just have a high RRF rank.
MIN_TOPIC_COSINE = 0.90


def _relevant(row, alternatives, needle):
    tokens = set(row["terms"].split())
    if any(group <= tokens for group in alternatives):
        return True
    if "similarity" in row:
        return row["similarity"] >= MIN_TOPIC_COSINE
    if "embedding" in row:
        vector = row["embedding"]
        return cosine(needle, json.loads(vector) if isinstance(vector, str) else vector) >= MIN_TOPIC_COSINE
    return False


def search_topics(index, topic_queries, *, days=None, max_articles=12, per_article=2, as_of=None):
    """Search one query per original topic, sharing live source checks across translations."""
    until = as_of or datetime.now(UTC)
    if days not in (None, 1, 7, 30) or max_articles < 1 or per_article < 1:
        raise ValueError("Invalid briefing search bounds")
    since = until - timedelta(days=days) if days else None
    documents, merged = {}, {}
    article_topics = defaultdict(set)
    for topic, aliases in topic_queries.items():
        variants = list(dict.fromkeys([topic, *aliases]))
        groups = [tokens for value in variants if (tokens := set(terms(value)))]
        if not groups:
            continue
        hits = _search(index, None, " ".join(variants), 20, topic_terms=groups, documents=documents,
                       since=since, until=until, per_article=per_article)
        for hit in hits:
            url = canonical_url(hit["url"])
            key = (url, hit["text_hash"], hit["offset"])
            article_topics[url].add(topic)
            if key not in merged:
                merged[key] = dict(hit, topics=[topic])
            else:
                saved = merged[key]
                if topic not in saved["topics"]:
                    saved["topics"].append(topic)
                saved["score"] = max(saved["score"], hit["score"])

    def priority(key):
        hit = merged[key]
        return (-len(article_topics[key[0]]), -len(hit["topics"]), -hit["score"], key)

    # Reserve room for less frequent topics before filling out the ranked list.
    ranked = sorted(merged, key=priority)
    covered = set()
    representatives = []
    for key in ranked:
        topics = merged[key]["topics"]
        if not covered.issuperset(topics):
            representatives.append(key)
            covered.update(topics)
    by_url = defaultdict(list)
    for key in dict.fromkeys(representatives + ranked):
        url = key[0]
        if url not in by_url and len(by_url) >= max_articles:
            continue
        if len(by_url[url]) < per_article:
            by_url[url].append(merged[key])
    return [rows[n] for n in range(per_article) for rows in by_url.values() if n < len(rows)]
