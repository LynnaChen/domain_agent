from importlib.resources import files
import shutil
from deepagents import create_deep_agent
from deepagents.backends import FilesystemBackend
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from radar5.legacy.probe_model import ScriptedModel, envelope


def test_native_skill_discovery_from_installed_package(tmp_path):
    shutil.copytree(files("radar5") / "skills", tmp_path / "skills")

    class FinishImmediately(ScriptedModel):
        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            self.received.append(envelope(messages, kwargs.get("tools", [])))
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content="done"))])

    model = FinishImmediately()
    graph = create_deep_agent(model=model, skills=["/skills/"],
                              backend=FilesystemBackend(root_dir=tmp_path, virtual_mode=True))
    graph.invoke({"messages": [("user", "test discovery")]})
    assert "radar-research" in str(model.received[0]["messages"][0]["content"])
