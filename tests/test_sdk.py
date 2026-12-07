import json
import pytest
from radar5.legacy.core import Profile
from radar5.legacy.probe import run


@pytest.mark.parametrize("retrieval", ["off", "text"])
@pytest.mark.parametrize("memory", ["off", "dossier"])
def test_real_sdk_order_visibility_and_gate(tmp_path, retrieval, memory):
    records = run(tmp_path / "trace.jsonl", Profile(retrieval, memory))
    kinds = [r["kind"] for r in records]
    step = ["hook.before_model", "model.request_prepared"]
    action = ["decision.recorded", "tool.settled"]
    assert kinds == ["research.opened", *step, *action, *step, *action, *step, "research.settled"]
    assert [r["seq"] for r in records] == list(range(1, 13))
    captured = [r["payload"] for r in records if r["kind"] == "model.request_prepared"]
    for capture in captured:
        system = json.dumps(capture["messages"][0]["content"], ensure_ascii=False)
        assert system.count("RADAR_CONTEXT=") == 1
        assert ("doc:mar" in system) == (retrieval == "text")
        assert ("gap:model" in system) == (memory == "dossier")
        assert capture["controls"]["temperature"] == 0.0
        names = [t["function"]["name"] for t in capture["tools"]]
        assert set(names) == {"read_fixture", "commit_archive"}
    settled = [r["payload"]["disposition"] for r in records if r["kind"] == "tool.settled"]
    assert settled == ["returned", "blocked"]
    assert any(m.get("content") == "blocked by Radar policy" for m in captured[-1]["messages"])


