"""Only this integration layer needs Deep Agents and LangChain middleware."""
from dataclasses import asdict
import json
from deepagents import create_deep_agent
from langchain.agents.middleware import AgentMiddleware
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import SystemMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.graph import StateGraph, START, END
from typing_extensions import TypedDict

from radar5.legacy.core import Profile, Services, collect, run_research
from radar5.legacy.events import Journal


class RequestCapture(BaseCallbackHandler):
    """Capture LangChain's prepared chat-model invocation, after middleware."""
    raise_error = True
    run_inline = True

    def __init__(self, journal):
        self.journal = journal

    def on_chat_model_start(self, serialized, messages, *, invocation_params=None, **kwargs):
        for batch in messages:
            self.journal.append("model.request_prepared",
                messages=[m.model_dump(mode="json") for m in batch],
                tools=(invocation_params or {}).get("tools", []),
                controls={k: v for k, v in (invocation_params or {}).items()
                          if k not in {"tools", "_type"}})


class RadarHooks(AgentMiddleware):
    def __init__(self, context, journal):
        self.context = context
        self.journal = journal

    def wrap_model_call(self, request, handler):
        self.journal.append("hook.before_model")
        previous = request.system_message.content_blocks if request.system_message else []
        injected = SystemMessage(content=[*previous, {"type": "text", "text": self.context}])
        business_tools = [t for t in request.tools if getattr(t, "name", None) in
                          {"read_fixture", "commit_archive"}]
        return handler(request.override(system_message=injected, tools=business_tools))

    def wrap_tool_call(self, request, handler):
        call = request.tool_call
        allowed = call["name"] == "read_fixture"
        self.journal.append("decision.recorded", tool=call["name"], call_id=call["id"], allowed=allowed)
        if allowed:
            result = handler(request)
        else:
            result = ToolMessage(content="blocked by Radar policy", tool_call_id=call["id"],
                                 name=call["name"], status="error")
        self.journal.append("tool.settled", tool=call["name"], call_id=call["id"],
                            disposition="returned" if allowed else "blocked")
        return result


class DeepAgentsRuntimeAdapter:
    def __init__(self, services: Services, profile: Profile, model, journal: Journal, *, domain_session=None):
        self.domain_session = domain_session
        self.services = services
        self.profile = profile
        self.model = model
        self.journal = journal
        self.body_calls = []

    def research(self, subject: str) -> str:
        self.journal.append("research.opened", bindings=asdict(self.profile))
        context = "RADAR_CONTEXT=" + json.dumps(collect(self.services, subject), ensure_ascii=False)

        if self.domain_session is not None:
            from radar5.legacy.domain_adapter import run_domain
            return run_domain(self, subject, context)

        @tool
        def read_fixture() -> str:
            """Read authorized fixture evidence."""
            self.body_calls.append("read_fixture")
            return "fixture source receipt"

        @tool
        def commit_archive() -> str:
            """Synthetic forbidden operation for the admission probe."""
            self.body_calls.append("commit_archive")
            return "unexpected execution"

        agent = create_deep_agent(model=self.model, tools=[read_fixture, commit_archive],
                                  middleware=[RadarHooks(context, self.journal)])
        state = agent.invoke({"messages": [("user", subject)]},
                             config={"callbacks": [RequestCapture(self.journal)], "recursion_limit": 16})
        result = state["messages"][-1].text
        self.journal.append("research.settled", result=result)
        return result


class WorkflowState(TypedDict, total=False):
    subject: str
    result: str


def workflow(runtime, *, checkpointer=None, interrupt_before=None):
    graph = StateGraph(WorkflowState)
    def research(state):
        return {"result": run_research(runtime, state["subject"])}
    graph.add_node("research", research)
    graph.add_edge(START, "research")
    graph.add_edge("research", END)
    return graph.compile(checkpointer=checkpointer, interrupt_before=interrupt_before)
