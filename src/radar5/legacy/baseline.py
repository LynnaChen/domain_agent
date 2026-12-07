from datetime import datetime
from radar5.domain.contracts import Quote

def quote_positions(paragraph: str, text: str):
    """Only U+00A0 and U+0020 are equivalent; offsets keep their original meaning."""
    if not text.strip():
        return
    source, needle = paragraph.replace("\u00a0", " "), text.replace("\u00a0", " ")
    position = source.find(needle)
    while position >= 0:
        yield position
        position = source.find(needle, position + 1)


def _verified_quote(state: dict, quote: Quote, store) -> tuple[dict, Quote]:
    meta = state.get("documents", {}).get(quote.document_id)
    if meta is None or not meta.get("admitted"):
        raise ValueError("Document has not been admitted")
    if meta["version"] != quote.document_version:
        raise ValueError("Stale document version")
    if meta["origin"] in {"DATABASE", "WEB"}:
        published = meta.get("published_at")
        if published is None or datetime.fromisoformat(published) >= datetime.fromisoformat(state["as_of"]):
            raise ValueError("Historical source date missing or beyond cutoff")
        if meta.get("updated_at") and datetime.fromisoformat(meta["updated_at"]) > datetime.fromisoformat(state["as_of"]):
            raise ValueError("Source was updated after cutoff")
    document = store.load(meta)
    paragraph = next((p["text"] for p in document["paragraphs"] if p["paragraph_id"] == quote.paragraph_id), None)
    positions = quote_positions(paragraph, quote.text) if paragraph is not None else iter(())
    position = next(positions, None)
    if position is None:
        raise ValueError("Quote does not occur verbatim in the specified paragraph")
    if not meta["provided_in_input"]:
        ranges = [r for r in meta["read_ranges"] if r["paragraph_id"] == quote.paragraph_id]
        while not any(r["start"] <= position and r["end"] >= position + len(quote.text) for r in ranges):
            position = next(positions, None)
            if position is None:
                raise ValueError("Quoted text has not been returned by the reading tool")
    # Store and hash the actual source substring, never the normalized comparison text.
    canonical = quote.model_copy(update={"text": paragraph[position:position + len(quote.text)]})
    return meta, canonical


def verify_quote(state: dict, quote: Quote, store) -> dict:
    meta, _ = _verified_quote(state, quote, store)
    return meta


def final_reservation(budget, state=None, candidate=None):
    # Final answer + optional format fix + review + content fix + changed-basis review.
    return max(1, min(budget.max_model_calls - 1, 5))



