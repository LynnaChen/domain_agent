from importlib.resources import files
from types import SimpleNamespace
import pytest
from radar5.legacy.baseline import final_reservation, verify_quote
from radar5.domain.contracts import Quote, RadarSpec


def test_five_methods_and_budget():
    root = files("radar5")
    spec = RadarSpec.model_validate_json((root / "domain/radar_spec.json").read_bytes())
    assert {s.question_id for s in spec.dimensions.values()} == {f"Q{i}" for i in range(1, 6)}
    for method in spec.dimensions:
        name = {"business_relevance": "business_relevance", "business": "business_relevance"}.get(method, method)
        assert (root / f"skills/radar-research/methods/{name}.md").read_text(encoding="utf-8").strip()
    assert final_reservation(SimpleNamespace(max_model_calls=20)) == 5


def test_exact_citation_and_stale_version():
    doc = {"admitted": True, "version": "v1", "origin": "CURRENT", "provided_in_input": True}
    store = SimpleNamespace(load=lambda _: {"paragraphs": [{"paragraph_id": "P001", "text": "冷板已送样"}]})
    state = {"documents": {"A": doc}}
    quote = Quote(document_id="A", document_version="v1", paragraph_id="P001", text="已送样")
    assert verify_quote(state, quote, store) is doc
    with pytest.raises(ValueError, match="Stale"):
        verify_quote(state, quote.model_copy(update={"document_version": "v0"}), store)
    with pytest.raises(ValueError, match="verbatim"):
        verify_quote(state, quote.model_copy(update={"text": "已量产"}), store)
