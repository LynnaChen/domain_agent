"""Short topic reports: validate model claims against this run's evidence only."""
import re
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from radar5.domain.contracts import StrictModel
from radar5.domain.report_preflight import parse_report
from radar5.domain.research_session import source_spans
from radar5.domain.source import canonical_url
from radar5.domain.website_contracts import digest


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1200)]
Citation = Annotated[str, Field(pattern=r"^R-[a-f0-9]{32}$")]


class Claim(StrictModel):
    statement: Text
    citations: list[Citation] = Field(min_length=1, max_length=24)


class Highlight(Claim):
    topic: Text
    kind: Literal["fact", "inference"]


class TopicSection(StrictModel):
    topic: Text
    status: Literal["supported", "insufficient", "no_hits"]
    findings: str = Field(max_length=1500)
    gap: str = Field(max_length=500)
    citations: list[Citation] = Field(max_length=24)


class Recommendation(StrictModel):
    citation_id: Citation
    reason: Text


class TopicBriefing(StrictModel):
    summary: Claim
    highlights: list[Highlight] = Field(min_length=1, max_length=5)
    topic_sections: list[TopicSection] = Field(min_length=1, max_length=5)
    cross_article_synthesis: list[Claim] = Field(max_length=5)
    recommended_articles: list[Recommendation] = Field(max_length=12)
    open_questions: list[Text] = Field(max_length=10)


def parse_briefing(text):
    if len(text) > 60000:
        raise ValueError("BRIEFING_TOO_LARGE")
    return parse_report(text, TopicBriefing)


def citation_id(url, text_hash, offset):
    return "R-" + digest([canonical_url(url), text_hash, offset])[:32]


def briefing_date(article, *, since=None, until=None):
    """Return the date evidence, or None when outside the briefing window.

    Never assign a guessed offset to a publication or change ArticleInput.
    """
    provenance = article.date_provenance
    approximate = False
    if article.published_at is not None:
        source = "published_at"
        earliest = latest = article.published_at
        value = article.published_at.isoformat()
        # The field adapter may provide a conservative upper bound for a verified day.
        interval = provenance.get("verified_interval")
        if isinstance(interval, dict) and interval.get("precision") == "day":
            value = interval["display"]
            approximate = True
    else:
        raw = provenance.get("raw_publish_date")
        source = "raw_publish_date"
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            raw = provenance.get("raw_fetch_date")
            source = "raw_fetch_date"
        value = raw.strip() if isinstance(raw, str) else ""
        try:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:[ T][0-9:.+Z-]+)?", value):
                raise ValueError
            stamp = datetime.fromisoformat(value)
            if source == "raw_fetch_date":
                # The host writes fetch timestamps in UTC, unlike publication times.
                if len(value) == 10:
                    raise ValueError
                stamp = stamp if stamp.tzinfo else stamp.replace(tzinfo=UTC)
                value = stamp.astimezone(UTC).isoformat()
            if stamp.tzinfo:
                earliest = latest = stamp.astimezone(UTC)
            else:
                # Civil offsets range from UTC-12 to UTC+14. Keep a possible
                # overlap, including the whole local day for a date-only value.
                approximate = True
                clock = stamp.replace(tzinfo=UTC)
                earliest = clock - timedelta(hours=14)
                latest = clock + timedelta(hours=12)
                if len(value) == 10:
                    latest += timedelta(days=1, microseconds=-1)
        except (ValueError, OverflowError):
            # A malformed publication date must not be superseded by a recent crawl.
            return None if since is not None else {"source": "unknown", "value": None, "approximate": False}
    if (since is not None and latest < since) or (until is not None and earliest > until):
        return None
    return {"source": source, "value": value, "approximate": approximate}


def briefing_issues(report, references, keywords):
    """Validate topic coverage, source scope and all structured or inline IDs."""
    issues = []
    sections = [section.topic for section in report.topic_sections]
    if sorted(sections) != sorted(keywords):
        issues.append("TOPIC_COVERAGE_MISMATCH")
    if len(report.highlights) < min(3, len(references)):
        issues.append("TOO_FEW_HIGHLIGHTS")
    if not references:
        issues.append("NO_EVIDENCE")
    used = set(report.summary.citations)
    for item in [*report.highlights, *report.topic_sections]:
        available = {ref for ref, row in references.items() if item.topic in row["topics"]}
        used.update(item.citations)
        if item.topic not in keywords or not set(item.citations) <= available:
            issues.append("TOPIC_CITATION_MISMATCH")
        if isinstance(item, TopicSection):
            if item.status == "no_hits" and (available or item.findings.strip() or item.citations):
                issues.append("INVALID_EMPTY_TOPIC")
            if item.status != "no_hits" and not available:
                issues.append("TOPIC_WITHOUT_EVIDENCE")
            if item.status != "supported" and not item.gap.strip():
                issues.append("MISSING_GAP")
            if item.status == "supported" and not item.findings.strip():
                issues.append("MISSING_FINDINGS")
            if item.findings.strip() and not item.citations:
                issues.append("FINDING_WITHOUT_EVIDENCE")
    for item in report.cross_article_synthesis:
        used.update(item.citations)
        urls = {canonical_url(references[ref]["url"]) for ref in item.citations if ref in references}
        if len(urls) < 2:
            issues.append("SYNTHESIS_REQUIRES_DISTINCT_ARTICLES")
    used.update(item.citation_id for item in report.recommended_articles)
    inline = set(re.findall(r"(?<![A-Za-z0-9])R-[A-Za-z0-9_-]+", report.model_dump_json()))
    if (used | inline) - references.keys():
        issues.append("CITATION_NOT_READ")
    return list(dict.fromkeys(issues))


def verify_briefing(report, references, keywords, connector):
    """Re-fetch authorized articles after generation, including date and excerpt status."""
    issues = briefing_issues(report, references, keywords)
    if issues:
        raise ValueError(issues[0])
    articles = {}
    verified = {}
    for ref, record in references.items():
        cid, offset = record["content_id"], record["paragraph"]
        if cid not in articles:
            article = connector.article(cid)
            articles[cid] = article, source_spans(article.text), digest(article.text)
        article, spans, text_hash = articles[cid]
        published = article.published_at.isoformat() if article.published_at else None
        if (article.content_id != cid or article.version != record["version"]
                or article.url != record["url"] or article.title != record["title"]
                or article.body_kind != record["body_kind"] or published != record["published_at"]
                or briefing_date(article) != record.get("date_basis")):
            raise ValueError("SOURCE_VERSION_CHANGED")
        if (not 0 <= offset < len(spans) or spans[offset] != record["quote"]
                or ref != citation_id(article.url, text_hash, offset)):
            raise ValueError("CITATION_CHANGED")
        verified[ref] = record
    return verified
