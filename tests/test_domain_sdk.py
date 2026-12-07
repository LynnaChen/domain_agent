import json
import pytest
from radar5.legacy.domain_probe import probe


@pytest.mark.parametrize("provider", ["generic", "five-dimension"])
def test_sdk_receipts_and_repair(tmp_path, provider):
    path = tmp_path / "sdk.jsonl"
    result, model = probe(path, provider)
    events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert events[0]["payload"]["bindings"]["domain"] == provider
    requests = [e["payload"] for e in events if e["kind"] == "model.request_prepared"]
    assert result["calls"] == len(model.received) == len(requests) == 8
    assert requests == model.received
    assert all([t["function"]["name"] for t in r["tools"]] == ["propose_move"] for r in requests)
    assert ("同一对象的时间线" in json.dumps(requests[0]["messages"], ensure_ascii=False)) == (provider == "five-dimension")
    assert events[-1]["kind"] == "research.settled"
    decisions = [e["payload"] for e in events if e["kind"] == "decision.recorded"]
    assert decisions[1]["reason"] == "UNSUPPORTED_SUBJECT_OR_EVENT"
    assert "Q2" in decisions[1]["after"]["repairs"] and not decisions[2]["after"]["repairs"]
    assert decisions[-1]["receipt"]["stop"] == result["directive"]["phase"] == "FINALIZE"
    assert result["directive"]["questions"]["Q2"] == "PARTIAL"
    assert [(r["subject"], r["predicate"]) for r in result["facts"]] == [("甲公司", "delivery")]
    assert [e["kind"] for e in events][1:-1] == [
        "hook.before_model", "model.request_prepared", "decision.recorded", "tool.settled"] * 8


@pytest.mark.parametrize("scenario,case,reason", [
    ("text", "company", "MODEL_ENDED_WITHOUT_ACCEPTED_STOP"),
    ("forbidden", "company", "TOOL_NOT_ADMITTED"),
    ("multiple", "company", "ONE_MOVE_PER_TURN"),
    ("repair", "budget", "BUDGET_RESERVED_FOR_REVIEW")])
def test_sdk_early_end_and_budget(tmp_path, scenario, case, reason):
    path = tmp_path / "deny.jsonl"
    result, model = probe(path, scenario=scenario, case=case)
    assert result["directive"]["phase"] == "PARTIAL_STOP"
    assert reason in result["directive"]["reasons"]
    assert result["calls"] == len(model.received) == 1 and not result["facts"]
    if scenario == "forbidden":
        events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        decision = next(e["payload"] for e in events if e["kind"] == "decision.recorded")
        assert not decision["allowed"] and decision["reason"] == reason
