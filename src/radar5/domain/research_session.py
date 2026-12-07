"""One job's source identities, authorized reads, recall and evidence validation."""
from datetime import datetime, UTC
import re
import httpx
from threading import RLock
from radar5.retrieval.business_store import facts, questions, jobs, relations
from radar5.domain.source import canonical_url, paragraphs, read_public, SourceDocument
from radar5.domain.website_contracts import digest


def source_spans(body):
    return [piece["text"][i:i+700] for piece in paragraphs(body)
            for i in range(0, len(piece["text"]), 700)]


class ResearchSession:
    def __init__(self, job, store, connector, *, page_reader=read_public, search=None):
        self.job, self.store, self.connector = job, store, connector
        self.page_reader, self.web_search = page_reader, search
        self.article = job["input"]["article"]
        self.start = datetime.fromisoformat(job["created_at"])
        self.cutoff = datetime.fromisoformat(self.article["published_at"]) if self.article["published_at"] else self.start
        self.sources, self.refs, self.question_ids = {}, {}, set()
        self.links = set()
        self.lock = RLock()
        self.clauses = {c["clause_id"]: c["text"] for section in ("business_policy","decision_policy")
                        for c in job["policy"].get(section, {}).get("clauses", [])}
        self.current = self.register_article(self.article)

    def register_article(self, a):
        return self.register(SourceDocument(source_id=f"kg:content:{a['content_id']}@{a['version']}",
            title=a["title"], url=a["url"], text=a["text"], origin="DATABASE",
            published_at=a["published_at"], observed_at=a["observed_at"], is_excerpt=a["body_kind"] == "excerpt"))

    def register(self, doc):
        match = re.fullmatch(r"kg:content:(\d+)@([a-f0-9]{64})", doc.source_id)
        version = digest({"title": doc.title, "url": doc.url, "text": doc.text})
        if doc.origin == "DATABASE" and (not match or match[2] != version):
            raise ValueError("INVALID_CONNECTOR_SOURCE")
        key = doc.source_id if match else "web:" + digest([canonical_url(doc.url), version])
        with self.lock:
            self.sources[key] = (doc, version)
        return key

    def search_sources(self, query):
        query = query.strip()
        if not query or len(query) > 500:
            raise ValueError("INVALID_SEARCH_QUERY")
        index = getattr(self.store, "document_index", None)
        hits = index.search(self, query) if index is not None else []
        if index is not None and index.article_id is None:
            return hits
        lexical_query = query if '"' in query else '("' + query + '")'
        rows = self.connector.search_history(lexical_query, self.cutoff, 15)
        for doc in rows:
            if doc.published_at and doc.published_at < self.cutoff and (
                    not doc.updated_at or doc.updated_at <= self.cutoff):
                if index is not None and doc.source_id.startswith(f"kg:content:{index.article_id}@"):
                    continue
                hits.append({"source": self.register(doc), "title": doc.title})
        return hits

    def search_external(self, query):
        if self.web_search is None:
            return {"status": "EXTERNAL_SEARCH_UNCONFIGURED"}
        items = self.web_search.search(query, self.start, 15).items
        with self.lock:
            self.links.update(item["url"] for item in items)
        return items

    def read(self, source, offset=0):
        with self.lock:
            fetch = source in self.links and source not in self.sources
        if fetch:
            doc = self.page_reader(source)
            if doc.published_at and doc.published_at > self.start:
                raise ValueError("SOURCE_BEYOND_CUTOFF")
            source = self.register(doc)
        with self.lock:
            if source not in self.sources or offset < 0:
                raise ValueError("UNKNOWN_SOURCE_OR_OFFSET")
            doc, version = self.sources[source]
        parts = source_spans(doc.text)
        spans = []
        for n, quote in enumerate(parts[offset:offset+5], offset):
            ref = "R-" + digest([canonical_url(doc.url), digest(doc.text), n])[:32]
            record = dict(source=source, version=version, url=doc.url, title=doc.title,
                          paragraph=n, quote=quote, published_at=doc.published_at.isoformat() if doc.published_at else None)
            links = [url.rstrip(".,，。；;)）") for url in re.findall(r"https?://[^\s<>\"']+", quote)]
            with self.lock:
                if ref not in self.refs or source.startswith("kg:"):
                    self.refs[ref] = record
                self.links.update(links)
            spans.append({"citation_id": ref, **record})
        return {"source": source, "spans": spans, "next": offset+5 if offset+5 < len(parts) else None}

    def authorize(self, record, cache):
        key = record["source"]
        if key not in cache:
            if key.startswith("kg:content:"):
                current = self.connector.article(int(key.split(":")[2].split("@")[0])).model_dump(mode="json")
                cache[key] = self.register_article(current)
            else:
                cache[key] = self.register(self.page_reader(record["url"]))
        with self.lock:
            if cache[key] != key or self.sources[key][1] != record["version"]:
                raise ValueError("SOURCE_VERSION_CHANGED")
        return key

    def verify_source(self, record, cache):
        key = record["source"]
        if not key.startswith("web:"):
            return self.authorize(record, cache)
        if key not in cache:
            with self.lock:
                snapshot = self.sources.get(key)
            if snapshot is None:
                raise ValueError("WEB_SNAPSHOT_MISSING")
            doc, stored_version = snapshot
            version = digest({"title": doc.title, "url": doc.url, "text": doc.text})
            expected = "web:" + digest([canonical_url(doc.url), version])
            if doc.origin != "WEB" or key != expected or stored_version != version:
                raise ValueError("SOURCE_VERSION_CHANGED")
            cache[key] = (version, doc.url)
        if cache[key] != (record["version"], record["url"]):
            raise ValueError("SOURCE_VERSION_CHANGED")
        return key

    def memory(self, query, *, initial=False, graph=False):
        cache, output = {}, []
        for row in self.store.lookup(relations if graph else facts, query, initial=initial):
            body = row["body"]
            if graph and not body["related_entity"] and body["subject"] == body["owner"]:
                continue
            try:
                for ref in body["references"].values():
                    self.authorize(ref, cache)
                if graph:
                    if any(not r.get("published_at") or datetime.fromisoformat(r["published_at"]) > self.cutoff
                           for r in body["references"].values()):
                        continue
                else:
                    historical = self.store.one(jobs.c.id, row["job_id"])
                    if not self.prior_visible(historical):
                        continue
            except (ValueError, LookupError, OSError, httpx.HTTPStatusError):
                continue
            output.append({"kind": "relation" if graph else "prior_finding", "owner":row["owner"],
                "subject":row["subject"], "related_entity":body["related_entity"], "scope":body["scope"],
                "event":body["event"], "statement":body["statement"], "job_id":row.get("job_id"),
                "sources":[{"source":r["source"], "paragraph":r["paragraph"]} for r in body["references"].values()]})
        if not graph:
            prior_jobs = {row["job_id"] for row in output if row.get("job_id")}
            for row in self.store.lookup(questions, query, initial=initial):
                old = self.store.one(jobs.c.id, row["job_id"])
                a = old["input"]["article"]
                if not self.prior_visible(old):
                    continue
                prior_jobs.add(row["job_id"])
                with self.lock:
                    self.question_ids.add(row["id"])
                output.append({"kind":"open_question", "id":row["id"], **row["body"]})
            for job_id in sorted(prior_jobs):
                prior = self.store.one(jobs.c.id, job_id)
                result = prior["result"]
                try:
                    for ref in result["references"].values():
                        self.authorize(ref, cache)
                except (ValueError, httpx.HTTPStatusError, LookupError):
                    continue
                output.append({"kind":"research_archive", "job_id":job_id,
                    "article":prior["input"]["article"]["title"], "answers":[
                        {"question":a["question"],"status":a["status"],"conclusion":a["conclusion"],"gap":a["gap"]}
                        for a in result["final_answers"]]})
        return output

    def prior_visible(self, job):
        a = job["input"]["article"]
        if a["content_id"] == self.article["content_id"] or not a["published_at"] or datetime.fromisoformat(a["published_at"]) >= self.cutoff:
            return False
        try:
            return self.connector.article(a["content_id"]).version == a["version"]
        except httpx.HTTPStatusError:
            return False

    def verify(self, report):
        if self.connector.article(self.article["content_id"]).version != self.article["version"]:
            raise ValueError("ARTICLE_CHANGED")
        if set(report.policy_clause_ids) - self.clauses.keys():
            raise ValueError("UNKNOWN_POLICY_CLAUSE")
        cited = {ref for entry in [*report.answers, *report.facts] for ref in entry.citations}
        if cited - self.refs.keys():
            raise ValueError("CITATION_NOT_READ")
        if report.decision != "ABSTAINED" and not cited:
            raise ValueError("DECISION_WITHOUT_EVIDENCE")
        cache = {}
        for ref in cited:
            record = self.refs[ref]
            key = self.verify_source(record, cache)
            # Re-derive the citation at the original offset from the authorized version.
            spans = self.read(key, record["paragraph"])["spans"]
            if not spans or spans[0]["citation_id"] != ref or spans[0]["quote"] != record["quote"]:
                raise ValueError("CITATION_CHANGED")
        for resolution in report.resolutions:
            if resolution.question_id not in self.question_ids or not 0 <= resolution.fact_index < len(report.facts):
                raise ValueError("UNKNOWN_RESOLUTION_BASIS")
        return {r: self.refs[r] for r in sorted(cited)}
