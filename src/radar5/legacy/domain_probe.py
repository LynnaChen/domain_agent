"""Run a real Deep Agents/LangGraph integration with deterministic, local proposals."""
import argparse
import json
from pathlib import Path
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from radar5.legacy.adapter import DeepAgentsRuntimeAdapter, workflow
from radar5.legacy.core import Profile, compose
from radar5.legacy.domain_cases import proposal, sample
from radar5.legacy.events import Journal
from radar5.legacy.probe_model import ScriptedModel, envelope


class LocalProposalModel(ScriptedModel):
    scenario: str = "repair"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        controls = {"stop": stop, **{k: v for k, v in kwargs.items() if k != "tools"}}
        self.received.append(envelope(messages, kwargs.get("tools", []), controls))
        index = len(self.received)
        if self.scenario == "text":
            answer = AIMessage(content="A 已交付，我宣布完成")
        elif self.scenario == "multiple":
            args = {"move": proposal("read", target="july").model_dump(mode="json")}
            answer = AIMessage(content="", tool_calls=[
                dict(name="propose_move", args=args, id=f"multi-{i}") for i in (1, 2)])
        elif self.scenario == "forbidden":
            answer = AIMessage(content="", tool_calls=[dict(name="write_file", args={}, id="forbidden")])
        else:
            if index == 1:
                move = proposal("read", target="july")
            elif index in {2, 3}:
                read = next(json.loads(m.content) for m in messages if isinstance(m, ToolMessage))
                citation = read["receipt"]["spans"][0]["citation_id"]
                move = proposal("submit", subject="A" if index == 2 else "甲公司",
                                predicate="delivery", citations=[citation])
            elif index <= 7:
                qid = ("Q1", "Q3", "Q4", "Q5")[index - 4]
                gaps = {"Q1": "缺同条件历史先例", "Q3": "缺合格参考总体",
                        "Q4": "缺采用关系原文", "Q5": "缺适用的政策条款"}
                move = proposal("defer", qid, gap=gaps[qid])
            else:
                move = proposal("stop", gap="已列明公司进展和产品缺口")
            answer = AIMessage(content="", tool_calls=[dict(name="propose_move",
                               args={"move": move.model_dump(mode="json")}, id=f"p1-{index}")])
        return ChatResult(generations=[ChatGeneration(message=answer)])


def probe(path, domain="five-dimension", scenario="repair", case="company"):
    profile = Profile("off", "off", domain)
    model = LocalProposalModel(scenario=scenario)
    adapter = DeepAgentsRuntimeAdapter(compose(profile), profile, model, Journal(path, "p1-sdk"),
                                       domain_session=sample(case))
    output = workflow(adapter).invoke({"subject": "研究甲公司七月交付，核实 A 型号"})
    return json.loads(output["result"]), model


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("journal", type=Path)
    parser.add_argument("--domain", choices=["generic", "five-dimension"], default="five-dimension")
    args = parser.parse_args()
    outcome, model = probe(args.journal, args.domain)
    print(json.dumps({"calls": len(model.received), "directive": outcome["directive"]}))


if __name__ == "__main__":
    main()
