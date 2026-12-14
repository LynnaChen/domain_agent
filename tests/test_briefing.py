"""Offline briefing acceptance: real SQLite index, local fixtures and recorded model requests."""
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
import json
from threading import Barrier, Lock
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from langchain_core.messages import AIMessage
from sqlalchemy import create_engine, select

from radar5.agent.briefing_agent import generate_briefing
from radar5.domain.briefing_types import briefing_issues, parse_briefing, verify_briefing
from radar5.domain.research_session import ResearchSession
from radar5.domain.website_contracts import ArticleInput, digest
from radar5.retrieval.briefing_store import BriefingStore, briefings
from radar5.retrieval.embeddings import LocalE5
from radar5.retrieval.index_search import search_topics
from radar5.retrieval.vector_index import ArticleIndex


@pytest.fixture
def corpus(tmp_path):
    engine = create_engine("sqlite:///" + (tmp_path / "briefing.sqlite").as_posix())
    index = ArticleIndex.__new__(ArticleIndex)
    index.engine, index.article_id, index.config = engine, None, "briefing-test"
    index.pgvector = False
    index.connector = Mock()
    index.embedder = Mock()
    index.embedder.provider = Mock(spec=LocalE5)
    index.embedder.provider.embed.return_value = [[1., 0.]]
    index.lock = Lock()
    index.initialize()
    store = BriefingStore(engine)
    store.initialize()
    records = {}
    index.connector.article.side_effect = records.__getitem__
    now = datetime.now(UTC)

    def add(cid, text, *, age=timedelta(hours=1), title="News", vector=(0., 1.), url=None):
        data = dict(title=title, url=url or f"https://example.org/{cid}", text=text)
        records[cid] = ArticleInput(content_id=cid, version=digest(data), **data,
            published_at=now-age if age is not None else None, body_kind="full_text")
        index.embedder.embed_documents.side_effect = lambda docs: [list(vector) for _ in docs]
        assert index.sync(cid) == "indexed"
        return records[cid]

    yield SimpleNamespace(index=index, store=store, add=add, now=now, records=records)
    engine.dispose()


def body(ref, topic="CPO"):
    return dict(summary=dict(statement="厂商披露产品进展。", citations=[ref]),
        highlights=[dict(topic=topic, kind="fact", statement="已开始送样。", citations=[ref])],
        topic_sections=[dict(topic=topic, status="supported", findings="已送样", gap="量产待核实", citations=[ref])],
        cross_article_synthesis=[], recommended_articles=[dict(citation_id=ref, reason="原始公告")],
        open_questions=["何时开始批量交付？"])


def answer(messages):
    data = json.loads(messages[1].content)
    ref = next(iter(data["references"]))
    return AIMessage(content=json.dumps(body(ref, data["keywords"][0]), ensure_ascii=False))


def test_or_weight_quotas_aliases_and_no_duplicate_sources(corpus):
    corpus.add(1, "Broadcom AVGO")
    corpus.add(2, "cold plate\n\nliquid cooling\n\ncold plate details")
    corpus.add(3, "Broadcom liquid cooling")
    corpus.add(4, "Broadcom AVGO", url="https://example.org/1?utm_source=press")
    corpus.add(5, "unrelated entertainment")
    corpus.index.connector.article.reset_mock()
    queries = {"博通": ["Broadcom", "AVGO"], "液冷": ["cold plate", "liquid cooling"]}
    hits = search_topics(corpus.index, queries, days=7)
    assert hits[0]["content_id"] == 3 and hits[0]["topics"] == ["博通", "液冷"]
    assert sum(h["content_id"] == 2 for h in hits) == 2
    assert sum(h["snippet"] == "Broadcom AVGO" for h in hits) == 1
    assert len(hits) == 4 and all(h["published_at"] and h["version"] for h in hits)
    assert sum(c.args == (3,) for c in corpus.index.connector.article.call_args_list) == 1
    assert len(search_topics(corpus.index, queries, max_articles=1, per_article=1)) == 1


@pytest.mark.parametrize("days,expected", [(1,{1,2}), (7,{1,2,3}), (30,{1,2,3,4}), (None,{1,2,3,4,5,6})])
def test_time_boundaries_and_missing_dates(corpus, days, expected):
    for cid, age in enumerate([timedelta(), timedelta(days=1), timedelta(days=7), timedelta(days=30),
                               timedelta(days=30, microseconds=1), None, timedelta(seconds=-1)], 1):
        corpus.add(cid, "CPO", age=age)
    hits = search_topics(corpus.index, {"CPO":[]}, days=days, as_of=corpus.now)
    assert {h["content_id"] for h in hits} == expected


def test_filter_before_top_k_and_reject_stale_index(corpus):
    for i in range(1, 24):
        corpus.add(i, "CPO", age=timedelta(days=10), vector=(1., 0.))
    corpus.add(24, "CPO today")
    corpus.add(25, "CPO stale")
    corpus.records[25] = corpus.records[25].model_copy(update={"version":"a"*64})
    hits = search_topics(corpus.index, {"CPO":[]}, days=1)
    assert [h["content_id"] for h in hits] == [24]


def test_semantic_only_needs_absolute_relevance(corpus):
    corpus.add(1, "Near match", vector=(1.,.1))
    corpus.add(2, "Unrelated", vector=(.1,1.))
    hit, = search_topics(corpus.index, {"液冷":[]})
    assert hit["content_id"] == 1 and set(hit["routes"]) == {"vector"}


def test_expansion_verified_history_and_citation_parity_with_single_article(corpus):
    article = corpus.add(1, "Intro\n\nBroadcom samples shipped")
    model = Mock()
    model.invoke.side_effect = lambda messages: (
        AIMessage(content='{"博通":["Broadcom","AVGO"]}') if "同义词" in messages[0].content else answer(messages))
    row = generate_briefing(corpus.store, corpus.index, model, ["博通"])
    result = row["result"]
    assert row["state"] == "completed" and result["status"] == "verified"
    assert result["model_calls"] == model.invoke.call_count == 2
    assert result["queries"] == {"博通":["Broadcom","AVGO"]}
    assert "事实" in result["summary_markdown"] and result["generated_at"]
    session = ResearchSession({"input":{"article":article.model_dump(mode="json")}, "policy":{},
                               "created_at":corpus.now.isoformat()}, Mock(), corpus.index.connector)
    span = session.read(session.current, 1)["spans"][0]
    assert result["references"][span["citation_id"]]["quote"] == span["quote"] == "Broadcom samples shipped"
    assert corpus.store.history()[0]["id"] == row["id"]
    assert corpus.store.get(row["id"])["result"] == result


@pytest.mark.parametrize("failure", [RuntimeError("offline"), AIMessage(content="not JSON"),
                                      AIMessage(content='{"液冷":"bad"}'), AIMessage(content='{"other":[]}')])
def test_expansion_degrades_to_original(corpus, failure):
    corpus.add(1, "液冷产品已送样")
    model = Mock()
    def invoke(messages):
        if len(messages) == 2 and "同义词" in messages[0].content:
            if isinstance(failure, Exception):
                raise failure
            return failure
        return answer(messages)
    model.invoke.side_effect = invoke
    row = generate_briefing(corpus.store, corpus.index, model, ["液冷"])
    assert row["result"]["queries"] == {"液冷":[]}
    assert row["result"]["status"] == "verified" and model.invoke.call_count == 2


def test_empty_window_skips_generation(corpus):
    corpus.add(1, "CPO", age=timedelta(days=8))
    corpus.add(2, "unrelated")
    model = Mock()
    row = generate_briefing(corpus.store, corpus.index, model, ["CPO"])
    assert row["result"]["status"] == "no_hits" and not row["result"]["references"]
    assert "没有" in row["result"]["summary_markdown"]
    model.invoke.assert_not_called()


def test_fenced_expansion_and_repair_preserves_model_message(corpus):
    corpus.add(1, "liquid cooling samples")
    model = Mock()
    previous = AIMessage(content="invalid", additional_kwargs={"reasoning_content":"retained"})
    def respond(messages):
        if "同义词" in messages[0].content:
            return AIMessage(content='```json\n{"液冷":["liquid cooling"]}\n```')
        if len(messages) == 2:
            return previous
        assert messages[-2] is previous
        assert messages[-2].additional_kwargs["reasoning_content"] == "retained"
        return answer(messages)
    model.invoke.side_effect = respond
    result = generate_briefing(corpus.store, corpus.index, model, ["液冷"])["result"]
    assert result["queries"] == {"液冷":["liquid cooling"]}
    assert result["status"] == "verified" and result["model_calls"] == 3


def test_kioxia_original_date_window_does_not_change_single_article_cutoff(corpus):
    now = datetime(2026, 12, 11, 12, tzinfo=UTC)
    article = corpus.add(1, "Kioxia samples", age=None)
    article.date_provenance.update(raw_publish_date="2026-12-01 14:04:48",
                                   raw_fetch_date="2026-12-11 08:00:00")
    for days in (1, 7):
        assert not search_topics(corpus.index, {"Kioxia":[]}, days=days, as_of=now)
    hit, = search_topics(corpus.index, {"Kioxia":[]}, days=30, as_of=now)
    assert hit["published_at"] is None and article.published_at is None
    assert hit["date_basis"] == dict(source="raw_publish_date", value="2026-12-01 14:04:48", approximate=True)
    session = SimpleNamespace(article={"content_id":2}, cutoff=now)
    corpus.index.embedder.embed_query.return_value = [1., 0.]
    assert corpus.index.search(session, "Kioxia") == []


@pytest.mark.parametrize("published,fetch,expected", [
    ("2026-12-10 00:00:00", "", True),     # UTC-12 can just reach the lower bound.
    ("2026-12-09 23:59:59", "", False),
    ("2026-12-12 02:00:00", "", True),     # UTC+14 can just reach the upper bound.
    ("2026-12-12 02:00:01", "", False),
    ("2026-12-10", "", True),
    ("2026-12-08", "", False),
    ("2026-12-10T12:15:00+01:00", "", False),
    ("", "2026-12-10 12:00:00", True),
    (None, "2026-12-11 12:00:01", False),
    ("", "2026-12-10 11:59:59", False),
    ("", "2026-12-10T07:00:00-05:00", True),
    ("", "invalid", False),
    ("2026-02-30", "2026-12-11 11:00:00", False),
    ("2026-01-01", "2026-12-11 11:00:00", False),
])
def test_briefing_civil_day_and_utc_fetch_bounds(corpus, published, fetch, expected):
    now = datetime(2026, 12, 11, 12, tzinfo=UTC)
    article = corpus.add(1, "CPO", age=None)
    article.date_provenance.update(raw_publish_date=published, raw_fetch_date=fetch)
    hits = search_topics(corpus.index, {"CPO":[]}, days=1, as_of=now)
    assert bool(hits) is expected
    if expected and not published:
        assert hits[0]["date_basis"] == dict(source="raw_fetch_date",
                                             value="2026-12-10T12:00:00+00:00", approximate=False)
        assert hits[0]["published_at"] is None


def test_verified_publication_has_priority_over_both_raw_dates(corpus):
    old = corpus.add(1, "CPO", age=timedelta(days=10))
    recent = corpus.add(2, "CPO")
    old.date_provenance.update(raw_publish_date=str(recent.published_at), raw_fetch_date=str(recent.published_at))
    recent.date_provenance.update(raw_publish_date=str(old.published_at))
    hit, = search_topics(corpus.index, {"CPO":[]}, days=7, as_of=corpus.now)
    assert hit["content_id"] == 2 and hit["date_basis"]["source"] == "published_at"
    recent.date_provenance["verified_interval"] = {"precision":"day", "display":"2026-12-09"}
    hit, = search_topics(corpus.index, {"CPO":[]}, days=7, as_of=corpus.now)
    assert hit["date_basis"] == dict(source="published_at", value="2026-12-09", approximate=True)


@pytest.mark.parametrize("field", ["raw_publish_date", "raw_fetch_date"])
def test_date_evidence_rechecked_even_when_body_does_not_change(corpus, field):
    article = corpus.add(1, "CPO", age=None)
    article.date_provenance[field] = str(corpus.now.replace(tzinfo=None))
    model = Mock()
    def change_date(messages):
        ref, = json.loads(messages[1].content)["references"].values()
        assert ref["date_basis"]["source"] == field and ref["published_at"] is None
        assert "raw_fetch_date" in messages[0].content
        article.date_provenance[field] = "2021-01-01 00:00:00"
        return answer(messages)
    model.invoke.side_effect = change_date
    row = generate_briefing(corpus.store, corpus.index, model, ["CPO"])
    assert row["state"] == "draft" and row["result"]["stop_reason"] == "SOURCE_VERSION_CHANGED"
    assert not corpus.store.history()


def test_no_hits_never_block_retry_or_revive_older_verified_cache(corpus):
    article = corpus.add(1, "CPO", age=None)
    model = Mock()
    model.invoke.side_effect = answer
    def run(force=False):
        return generate_briefing(corpus.store, corpus.index, model, ["CPO"], force=force)
    empty = [run() for _ in range(5)]
    assert len({row["id"] for row in empty}) == 5
    assert all(not row["cached"] and row["result"]["status"] == "no_hits" for row in empty)
    model.invoke.assert_not_called()
    article.date_provenance["raw_publish_date"] = str(corpus.now.replace(tzinfo=None))
    first = run()
    assert first["result"]["status"] == "verified" and not first["cached"]
    assert run()["cached"] and model.invoke.call_count == 1
    article.date_provenance.clear()
    assert run(force=True)["result"]["status"] == "no_hits"
    assert not run()["cached"]
    assert corpus.store.get(empty[0]["id"])["result"]["status"] == "no_hits"
    assert corpus.index.embedder.embed_documents.call_count == 1


def test_multi_topic_report_distinguishes_facts_inference_and_uncovered_topic(corpus):
    corpus.add(1, "CPO samples")
    corpus.add(2, "Liquid cooling samples")
    model = Mock()

    def respond(messages):
        refs = json.loads(messages[1].content)["references"]
        ids = {row["topics"][0]: ref for ref, row in refs.items()}
        data = body(ids["CPO"])
        other = body(ids["liquid cooling"], "liquid cooling")
        data["highlights"].extend(other["highlights"])
        data["topic_sections"].extend(other["topic_sections"])
        data["topic_sections"].append(dict(topic="HBM", status="no_hits", findings="", citations=[],
                                           gap="未检索到相关文章"))
        data["cross_article_synthesis"] = [dict(statement="两类产品可能均处于验证期。", citations=list(ids.values()))]
        return AIMessage(content=json.dumps(data))

    model.invoke.side_effect = respond
    result = generate_briefing(corpus.store, corpus.index, model, ["CPO", "liquid cooling", "HBM"])["result"]
    assert result["status"] == "verified" and result["source_count"] == 2
    assert all(value in result["summary_markdown"] for value in ("事实", "跨文章研判", "信息缺口", "待验证问题"))
    assert result["briefing"]["topic_sections"][-1]["citations"] == []


def test_repair_interrupted_preserves_draft_and_releases_signature(corpus):
    corpus.add(1, "CPO samples")
    model = Mock()
    model.invoke.side_effect = [AIMessage(content="invalid"), TimeoutError("offline")]
    row = generate_briefing(corpus.store, corpus.index, model, ["CPO"])
    assert row["state"] == "draft" and row["result"]["candidate"] == "invalid"
    assert row["result"]["stop_reason"] == "TimeoutError" and row["result"]["references"]
    assert not corpus.store.history() and corpus.store.submit(["CPO"])[1]


def test_courtesy_wrapper_only_and_no_tool_markup():
    raw = json.dumps(body("R-" + "0"*32))
    assert parse_briefing("好的，以下是报告：" + raw + "。") == parse_briefing(raw)
    for invalid in ("<｜DSML｜function_calls>" + raw, raw + "<function_calls>", raw + raw,
                    "请勿采信" + raw, raw.replace("CPO", r"\u0044SML")):
        with pytest.raises(ValueError):
            parse_briefing(invalid)


@pytest.mark.parametrize("field", ["summary","highlights","topic_sections","cross_article_synthesis",
                                    "recommended_articles","open_questions"])
def test_forged_ids_rejected_twice(field):
    ref, fake = "R-"+"a"*32, "R-"+"b"*32
    data = body(ref)
    if field == "summary":
        data[field]["citations"] = [fake]
    elif field == "recommended_articles":
        data[field][0]["citation_id"] = fake
    elif field == "cross_article_synthesis":
        data[field] = [dict(statement="unverified", citations=[ref,fake])]
    elif field == "open_questions":
        data[field] = ["Question " + fake]
    else:
        data[field][0]["citations"] = [fake]
    report = parse_briefing(json.dumps(data))
    refs = {ref:dict(topics=["CPO"], url="https://example.org/1")}
    assert "CITATION_NOT_READ" in briefing_issues(report, refs, ["CPO"])
    with pytest.raises(ValueError):
        verify_briefing(report, refs, ["CPO"], Mock())


def test_topic_claim_must_have_support_and_synthesis_needs_two_articles():
    ref = "R-"+"a"*32
    refs = {ref:dict(topics=["CPO"], url="https://example.org/1")}
    data = body(ref)
    data["topic_sections"][0]["citations"] = []
    data["cross_article_synthesis"] = [dict(statement="trend", citations=[ref,ref])]
    issues = briefing_issues(parse_briefing(json.dumps(data)), refs, ["CPO"])
    assert {"FINDING_WITHOUT_EVIDENCE","SYNTHESIS_REQUIRES_DISTINCT_ARTICLES"} <= set(issues)


@pytest.mark.parametrize("success", [True,False])
def test_one_repair_and_draft_isolation(corpus, success):
    corpus.add(1, "CPO samples")
    model = Mock()
    def respond(messages):
        if len(messages) == 2 or not success:
            return AIMessage(content="<｜DSML｜function_calls>")
        return answer(messages)
    model.invoke.side_effect = respond
    row = generate_briefing(corpus.store, corpus.index, model, ["CPO"])
    assert row["result"]["model_calls"] == model.invoke.call_count == 2
    assert row["state"] == ("completed" if success else "draft")
    if not success:
        assert row["result"]["candidate"].startswith("<")
        assert not corpus.store.history() and corpus.store.get(row["id"]) is None
        assert corpus.store.submit(["CPO"])[1]


def test_changed_article_after_generation_is_draft(corpus):
    corpus.add(1, "CPO samples")
    def replace_article(messages):
        corpus.records[1] = corpus.records[1].model_copy(update={"version":"a"*64})
        return answer(messages)
    model = Mock()
    model.invoke.side_effect = replace_article
    row = generate_briefing(corpus.store, corpus.index, model, ["CPO"])
    assert row["result"]["stop_reason"] == "SOURCE_VERSION_CHANGED"
    assert row["state"] == "draft" and not corpus.store.history()


def test_final_verification_recomputes_quote_and_hash(corpus):
    corpus.add(1, "CPO samples")
    model = Mock()
    model.invoke.side_effect = answer
    result = generate_briefing(corpus.store, corpus.index, model, ["CPO"])["result"]
    ref, = result["references"]
    report = parse_briefing(json.dumps(result["briefing"]))
    for tamper in (dict(quote="invented"), dict(paragraph=-1), dict(paragraph=5)):
        refs = {ref:{**result["references"][ref], **tamper}}
        with pytest.raises(ValueError, match="CITATION_CHANGED"):
            verify_briefing(report, refs, ["CPO"], corpus.index.connector)


def test_fallback_charged_and_six_attempts_maximum(corpus):
    corpus.add(1, "CPO")
    models = [Mock() for _ in range(7)]
    for model in models:
        failure = RuntimeError("unavailable")
        failure.status_code = 429
        model.invoke.side_effect = failure
    models[-1].invoke.side_effect = answer
    row = generate_briefing(corpus.store, corpus.index, models[0], ["CPO"], fallbacks=models[1:])
    assert row["state"] == "draft" and row["result"]["model_calls"] == 6
    assert row["result"]["stop_reason"] == "MODEL_BUDGET_EXHAUSTED:generation"
    assert sum(m.invoke.call_count for m in models) == 6
    models[-1].invoke.assert_not_called()
    row = generate_briefing(corpus.store, corpus.index, models[0], ["CPO"], fallbacks=[models[-1]])
    assert row["result"]["status"] == "verified" and row["result"]["model_calls"] == 2


def test_atomic_duplicate_even_when_forced(corpus):
    gate = Barrier(2, timeout=5)
    def submit(keys):
        gate.wait()
        try:
            return BriefingStore(corpus.index.engine).submit(keys, force=True)[0]["state"]
        except ValueError as exc:
            return str(exc)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit, [["CPO","液冷"], [" 液冷 ", "cpo"]]))
    assert sorted(results) == ["BRIEFING_IN_PROGRESS", "running"]
    with corpus.index.engine.connect() as db:
        assert len(db.execute(select(briefings)).all()) == 1


def test_cache_order_force_expiry_and_history(corpus):
    corpus.add(1, "CPO")
    model = Mock()
    model.invoke.side_effect = answer
    first = generate_briefing(corpus.store, corpus.index, model, ["CPO"])
    cached = generate_briefing(corpus.store, corpus.index, model, [" cpo ", "CPO"])
    assert cached["id"] == first["id"] and cached["cached"] and model.invoke.call_count == 1
    forced = generate_briefing(corpus.store, corpus.index, model, ["CPO"], force=True)
    assert forced["id"] != first["id"] and not forced["cached"]
    old = {**forced["result"], "generated_at":(corpus.now - timedelta(hours=1)).isoformat()}
    with corpus.index.engine.begin() as db:
        db.execute(briefings.update().where(briefings.c.id == forced["id"]).values(result=old))
    fresh = generate_briefing(corpus.store, corpus.index, model, ["CPO"])
    assert fresh["id"] != forced["id"] and model.invoke.call_count == 3
    assert len(corpus.store.history()) == 3 and corpus.store.get(first["id"])
    assert corpus.store.submit(["CPO"], days=1)[1]


@pytest.mark.parametrize("keywords,days", [([],7), (["a"]*6,7), ([" "],7), (["a"],2), (["a"],True)])
def test_bad_parameters_cannot_start_a_job(corpus, keywords, days):
    with pytest.raises(ValueError):
        generate_briefing(corpus.store, corpus.index, Mock(), keywords, days=days)
    with corpus.index.engine.connect() as db:
        assert not db.execute(select(briefings)).first()
