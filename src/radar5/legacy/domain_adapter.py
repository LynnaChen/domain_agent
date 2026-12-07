"""Synchronous P1 bridge. The SDK owns the loop; the provider owns the decisions."""
import json

from deepagents import create_deep_agent
from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import AIMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from pydantic import ValidationError

from radar5.legacy.adapter import RequestCapture
from radar5.legacy.domain_types import ResearchMove


class EndResearch(Exception):
    """The run has reached a domain boundary before another model dispatch."""


@tool
def propose_move(move: ResearchMove) -> str:
    """Propose one research action. Use target for search/read/revise. For submit use
    subject, predicate and citation IDs returned by read. Predicates in this slice:
    disclosure, sampling, delivery, event (other dated milestone), peer, adoption, deployment. Defer names a genuine gap.
    Stop requests review. Choose your hypothesis, question, query and path at each turn.
    """
    raise RuntimeError("Domain middleware must settle the proposal before tool execution")


class DecisionHooks(AgentMiddleware):
    def __init__(self, provider, session, journal, context):
        self.provider = provider
        self.session = session
        self.journal = journal
        self.context = context
        self.turn_id = ""
        self.methods = provider.methods()

    def wrap_model_call(self, request, handler):
        self.turn_id = f"model-{self.session.calls + 1}"
        if not self.provider.open_turn(self.session, self.turn_id):
            raise EndResearch("BUDGET_RESERVED_FOR_REVIEW" if not self.session.closed else "ACCEPTED_STOP")
        directive = self.provider.assess(self.session).model_dump(mode="json")
        plan = {qid: [q["revision"], q["question"]] for qid, q in self.session.state["questions"].items()}
        instructions = ("Use propose_move for one action per turn, including a request to stop. "
                        "Reports come from accepted receipts. Historical method examples use older tool names. "
                        "Use only the tool in the current request.\n")
        content = instructions + self.methods + "\n" + self.context + "\nRADAR_TURN=" + json.dumps(
            {"questions": plan, "directive": directive,
             "input_documents": sorted(p.document_id for p in self.session.sources.values()
                                       if p.origin == "CURRENT" and self.session.visible(p)),
             "target_event": self.session.target_event.model_dump() if self.session.target_event else None}, ensure_ascii=False)
        previous = request.system_message.content_blocks if request.system_message else []
        self.journal.append("hook.before_model", turn_id=self.turn_id, directive=directive)
        response = handler(request.override(
            system_message=SystemMessage(content=[*previous, {"type": "text", "text": content}]),
            tools=[t for t in request.tools if getattr(t, "name", "") == "propose_move"]))
        for msg in response.result:
            if not isinstance(msg, AIMessage):
                continue
            calls = [*msg.tool_calls, *msg.invalid_tool_calls]
            if len(calls) > 1 or msg.invalid_tool_calls or any(c["name"] != "propose_move" for c in calls):
                reason = ("ONE_MOVE_PER_TURN" if len(calls) > 1 else
                          "MALFORMED_PROPOSAL" if msg.invalid_tool_calls else "TOOL_NOT_ADMITTED")
                for call in calls:
                    self.reject(call, reason)
                raise EndResearch(reason)
        return response

    def reject(self, call, reason):
        view = self.provider.assess(self.session).model_dump(mode="json")
        self.journal.append("decision.recorded", turn_id=self.turn_id, call_id=call.get("id"),
                            tool=call.get("name"), proposal=call.get("args"), before=view, after=view,
                            allowed=False, reason=reason)
        self.journal.append("tool.settled", call_id=call.get("id"), disposition="blocked", reason=reason)

    def wrap_tool_call(self, request, handler):
        call = request.tool_call
        try:
            if call["name"] != "propose_move":
                raise ValueError("TOOL_NOT_ADMITTED")
            move = ResearchMove.model_validate(call["args"]["move"])
            event = self.provider.step(self.session, move, call_id=call["id"], turn_id=self.turn_id)
        except (KeyError, ValidationError, ValueError) as exc:
            self.reject(call, str(exc))
            return ToolMessage(content=str(exc), name=call["name"], tool_call_id=call["id"], status="error")
        data = event.model_dump(mode="json")
        self.journal.append("decision.recorded", turn_id=self.turn_id, call_id=call["id"], **data)
        self.journal.append("tool.settled", call_id=call["id"], receipt=event.receipt,
                            disposition="returned" if event.allowed else "blocked")
        return ToolMessage(content=json.dumps(data, ensure_ascii=False), name=call["name"],
                           tool_call_id=call["id"], status="success" if event.allowed else "error")


def run_domain(adapter, subject, context):
    provider, session, journal = adapter.services.domain, adapter.domain_session, adapter.journal
    hooks = DecisionHooks(provider, session, journal, context)
    agent = create_deep_agent(model=adapter.model, tools=[propose_move], middleware=[hooks])
    try:
        agent.invoke({"messages": [("user", subject)]}, config={
            "callbacks": [RequestCapture(journal)], "recursion_limit": 8 * session.budget.max_model_calls + 16})
        reason = "MODEL_ENDED_WITHOUT_ACCEPTED_STOP"
    except EndResearch as exc:
        reason = str(exc)
    result = provider.finish(session, reason)
    journal.append("research.settled", **result)
    return json.dumps(result, ensure_ascii=False)
