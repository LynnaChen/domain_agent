"""Run the fixed real-SDK/local-model probe, saving durable records."""
import argparse
import json
from pathlib import Path
from uuid import uuid4
from radar5.legacy.adapter import DeepAgentsRuntimeAdapter, workflow
from radar5.legacy.core import Profile, compose
from radar5.legacy.events import Journal
from radar5.legacy.probe_model import ScriptedModel


def run(path: Path, profile: Profile):
    journal = Journal(path, uuid4().hex)
    model = ScriptedModel()
    runtime = DeepAgentsRuntimeAdapter(compose(profile), profile, model, journal)
    result = workflow(runtime).invoke({"subject": "甲"})["result"]
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    prepared = [e["payload"] for e in records if e["kind"] == "model.request_prepared"]
    if not model.received or prepared != model.received:
        raise ValueError("Callback capture differs from the model's inbound messages or tool schemas")
    if runtime.body_calls != ["read_fixture"] or result != "fixture finished":
        raise ValueError("Tool gate or completion mismatch")
    return records


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("journal", type=Path)
    parser.add_argument("--retrieval", choices=["off", "text", "graph"], default="text")
    parser.add_argument("--memory", choices=["off", "dossier"], default="dossier")
    args = parser.parse_args()
    rows = run(args.journal, Profile(args.retrieval, args.memory))
    print(json.dumps([r["kind"] for r in rows]))
