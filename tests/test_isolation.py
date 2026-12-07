from importlib.machinery import PathFinder
from pathlib import Path
import sys
from types import SimpleNamespace

from radar5.legacy import core
from radar5.legacy.episode import EpisodicMemory
from radar5.legacy.adapter import workflow
from langgraph.checkpoint.memory import InMemorySaver


def test_installed_wheel_isolation():
    assert Path(core.__file__).resolve().is_relative_to(Path(sys.prefix) / "Lib/site-packages")
    assert PathFinder.find_spec("demo_4") is None
    assert "demo_4" not in sys.modules


def test_episode_does_not_recall_same_source():
    case = SimpleNamespace(article=SimpleNamespace(version="July", url="July-url"))
    old = SimpleNamespace(article_version="March", article_url="March-url")
    assert EpisodicMemory.eligible(old, case, None)
    old.article_url = "July-url"
    assert not EpisodicMemory.eligible(old, case, None)


def test_outer_graph_checkpoint_resume():
    calls = []
    class ReplayRuntime:
        def research(self, subject):
            calls.append(subject)
            return "replayed"
    saver = InMemorySaver()
    config = {"configurable": {"thread_id": "resume-test"}}
    graph = workflow(ReplayRuntime(), checkpointer=saver, interrupt_before=["research"])
    graph.invoke({"subject": "甲"}, config)
    assert not calls
    resumed = workflow(ReplayRuntime(), checkpointer=saver)
    assert resumed.invoke(None, config)["result"] == "replayed"
    assert calls == ["甲"]

