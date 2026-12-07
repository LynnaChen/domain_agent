import json
import pytest
from radar5.legacy.core import Profile, collect, compose, run_research
from radar5.legacy.events import Journal


@pytest.mark.parametrize("retrieval", ["off", "text"])
@pytest.mark.parametrize("memory", ["off", "dossier"])
def test_independent_bindings(retrieval, memory):
    result = collect(compose(Profile(retrieval, memory)), "甲")
    assert result["sources"] == (() if retrieval == "off" else ("doc:mar",))
    assert result["history"] == (() if memory == "off" else ("gap:model",))


def test_consumer_swap_and_invalid_configuration():
    assert collect(compose(Profile("graph", "off")), "甲")["sources"] == ("doc:mar", "doc:annex")
    with pytest.raises(ValueError, match="Unknown"):
        compose(Profile("unknown", "off"))


def test_mock_runtime_and_journal(tmp_path):
    class MockRuntime:
        def research(self, subject):
            journal.append("research.opened", subject=subject)
            journal.append("research.settled", result="mock draft")
            return "mock draft"
    path = tmp_path / "trace.jsonl"
    journal = Journal(path, "test")
    assert run_research(MockRuntime(), "甲") == "mock draft"
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert [r["event_id"] for r in records] == ["test/1", "test/2"]
    with pytest.raises(FileExistsError):
        Journal(path, "test")
