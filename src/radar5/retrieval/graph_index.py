"""Index a curated source relationship against a readable, versioned Connector article."""
import argparse
import os
from radar5.retrieval.business_store import RadarStore, insert_once, relations
from radar5.retrieval.connector import ConnectorClient
from radar5.domain.research_session import ResearchSession
from radar5.domain.website_contracts import digest


def index_relation(store, connector, article_id, offset, owner, subject, relation, other, exact_quote):
    article = connector.article(article_id).model_dump(mode="json")
    from datetime import datetime, UTC
    session = ResearchSession({"created_at":datetime.now(UTC).isoformat(),"policy":{},
        "input":{"article":article}},store,connector)
    page = session.read(session.current, offset)["spans"]
    if not page or not exact_quote.strip() or exact_quote not in page[0]["quote"]:
        raise ValueError("Relation quote must occur in the specified original span")
    if not all(s.strip() for s in [owner,subject,relation,other]) or subject not in exact_quote or other not in exact_quote:
        raise ValueError("Both relation endpoints must appear in the curator's quote")
    ref = page[0]["citation_id"]
    record = session.refs[ref]
    body = {"owner":owner,"subject":subject,"event":relation,"related_entity":other,
        "scope":article["published_at"] or "unknown publication date","statement":exact_quote,
        "references":{ref:record},"origin":"curated_source_index"}
    with store.engine.begin() as db:
        insert_once(db, relations, {"id":digest(body),"owner":owner,"subject":subject,"related_entity":other,"body":body})
    return ref


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("article_id",type=int)
    parser.add_argument("offset",type=int)
    for field in ("owner","subject","relation","other","quote"): parser.add_argument(field)
    a=parser.parse_args()
    store=RadarStore(os.environ["RADAR_MEMORY_DATABASE_URL"])
    client=ConnectorClient(base_url=os.environ["CONNECTOR_URL"],token=os.environ["CONNECTOR_TOKEN"])
    try:
        print(index_relation(store,client,a.article_id,a.offset,a.owner,a.subject,a.relation,a.other,a.quote))
    finally:
        client.close()
        store.engine.dispose()


if __name__=="__main__":
    main()
