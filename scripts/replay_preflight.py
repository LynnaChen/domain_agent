"""Offline replay: raw candidate text, same-task reference registry JSON, frozen policy JSON."""
import argparse
import json
from pathlib import Path

from radar5.domain.report_preflight import parse_report, report_issues
from radar5.domain.website_contracts import digest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("references", type=Path)
    parser.add_argument("policy", type=Path)
    args = parser.parse_args()
    text = args.candidate.read_bytes().decode("utf-8-sig")
    references = json.loads(args.references.read_text(encoding="utf-8-sig"))
    policy = json.loads(args.policy.read_text(encoding="utf-8-sig"))
    if not isinstance(references, dict) or not policy.get("bundle_id"):
        parser.error("Expected a citation-ID dictionary and the frozen policy bundle")
    clauses = {row["clause_id"]: row["text"] for section in ("business_policy", "decision_policy")
               for row in policy[section]["clauses"]}
    issues = report_issues(text, references, clauses)
    candidate = text if issues else parse_report(text).model_dump_json()
    print(json.dumps({"candidate_hash": digest(candidate), "policy_bundle": policy["bundle_id"],
                      "preflight": "repair" if issues else "passed", "issues": issues,
                      "model_calls": 0}, ensure_ascii=False))
    return int(bool(issues))


if __name__ == "__main__":
    raise SystemExit(main())
