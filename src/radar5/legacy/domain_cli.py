"""Run the P1 decision consumer without importing the SDK or starting a model."""
import argparse
import json
from pathlib import Path
from radar5.legacy.core import Profile, compose
from radar5.legacy.domain_cases import exercise, sample
from radar5.legacy.domain_types import ResearchMove


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--domain", choices=["generic", "five-dimension"], default="five-dimension")
    parser.add_argument("--case", choices=["company", "a", "b", "unread", "insufficient", "budget", "bad-citation"],
                        default="company")
    parser.add_argument("--moves", type=Path, help="Replay your own JSON array of ResearchMove objects")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    provider = compose(Profile("off", "off", args.domain)).domain
    session = sample(args.case)
    if args.moves:
        for i, record in enumerate(json.loads(args.moves.read_text(encoding="utf-8-sig"))):
            provider.step(session, ResearchMove.model_validate(record), call_id=f"input-{i}")
    else:
        exercise(provider, session, args.case)
    data = {"provider": args.domain, "case": args.case, "calls": session.calls,
            "directive": provider.assess(session).model_dump(mode="json"),
            "facts": [r.model_dump(mode="json") for r in session.facts.values() if session.current_finding(r)],
            "trace": [event.model_dump(mode="json") for event in session.events]}
    if args.output:
        args.output.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        print(json.dumps(data))


if __name__ == "__main__":
    main()
