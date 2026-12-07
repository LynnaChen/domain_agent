"""Local scripted chat model; all responses synthetic. No provider HTTP client."""
from typing import Any
from pydantic import Field
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool


def envelope(messages, tools, controls=None):
    return {"messages": [m.model_dump(mode="json") for m in messages], "tools": tools, "controls": controls or {}}


class ScriptedModel(BaseChatModel):
    received: list[dict] = Field(default_factory=list)
    model_name: str = "radar-local-probe"

    @property
    def _llm_type(self):
        return "radar-local-probe"

    def bind_tools(self, tools, **kwargs):
        schemas = [convert_to_openai_tool(tool) for tool in tools]
        return self.bind(tools=schemas, temperature=0.0, **kwargs)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs: Any):
        controls = {"stop": stop, **{k: v for k, v in kwargs.items() if k != "tools"}}
        self.received.append(envelope(messages, kwargs.get("tools", []), controls))
        index = len(self.received)
        if index < 3:
            name = "read_fixture" if index == 1 else "commit_archive"
            answer = AIMessage(content="", tool_calls=[dict(
                name=name, args={}, id=f"probe-call-{index}", type="tool_call")])
        else:
            answer = AIMessage(content="fixture finished")
        return ChatResult(generations=[ChatGeneration(message=answer)])

