"""Local checks on the exact report before a paid rubric call."""
import json
import re

from pydantic import ValidationError

from radar5.domain.business_types import Report, ReportDraft


TOOL_MARKUP = re.compile(r"\bDSML\b|<\s*/?\s*(?:function_calls?|tool_calls?|invoke)(?=[\s>/])", re.I)
TOOL_REPAIR = ("RAW_TOOL_MARKUP: 不要输出 DSML、function_calls 或 invoke 等工具调用文本。"
               "若工具仍开放请使用正式 tool call；工具已关闭时只输出唯一 JSON，无法核实处写明缺口或弃权。")


# Only discard presentation words. A substantive caveat outside the object
# could change the decision and must go back to the author for repair.
COURTESY = re.compile(
    r"(?:[\s,:：，。.!！、]|您好|好的?|当然|可以|收到|明白|了|以下|以上|如下|下面|这里|"
    r"是|为|的|已|您|请|本次|这份|修订|修正|修改|更新|整理|更正|后|完整|最终|所需|"
    r"报告|结果|内容|答复|输出|供参考|仅供参考|谢谢|供您参考|希望对您有帮助|"
    r"json|ok|sure|certainly|here(?:'s)?|below|is|the|my|your|a|revised|corrected|"
    r"final|requested|updated|complete|report|response|thank you|thanks)*", re.I)
FENCE = "\x60" * 3


def parse_report(text, schema=Report):
    if TOOL_MARKUP.search(text):
        raise ValueError(TOOL_REPAIR)
    body = text.strip()
    try:
        report = schema.model_validate_json(body)
    except ValidationError as exc:
        # Keep schema errors intact. Decode exactly one outer object, then
        # validate the material on both sides before accepting its contents.
        if exc.errors(include_input=False)[0]["type"] != "json_invalid":
            raise
        start = body.find("{")
        if not 0 <= start <= 160:
            raise
        try:
            _, end = json.JSONDecoder().raw_decode(body, start)
        except (ValueError, RecursionError):
            raise exc from None
        before, after = body[:start].strip(), body[end:].strip()
        if len(after) > 160:
            raise exc
        opening = re.search(FENCE + r"(?:json)?\s*$", before, re.I)
        if opening and after.startswith(FENCE):
            before, after = before[:opening.start()], after[len(FENCE):]
        if not COURTESY.fullmatch(before) or not COURTESY.fullmatch(after):
            raise exc
        report = schema.model_validate_json(body[start:end])
    if TOOL_MARKUP.search(report.model_dump_json()):
        raise ValueError(TOOL_REPAIR)
    return report


def report_issues(text, references, clauses, *, question_ids=None):
    if len(text) > 60000:
        return ["CANDIDATE_TOO_LARGE_FOR_REVIEW"]
    try:
        report = parse_report(text, ReportDraft)
    except ValidationError as exc:
        return [f"{'.'.join(map(str, e['loc'])) or 'report'}: {e['msg']}"
                for e in exc.errors(include_input=False, include_url=False)]
    except ValueError as exc:
        return [str(exc)]

    issues = report.completeness_issues()
    prose = {"reason": report.reason}
    for name, items in (("answers", report.answers), ("facts", report.facts)):
        for i, item in enumerate(items):
            prefix = f"{name}[{i}]"
            for j, ref in enumerate(item.citations):
                if ref not in references:
                    issues.append(f"{prefix}.citations[{j}]: CITATION_NOT_READ {ref}")
            if name == "answers":
                prose[prefix + ".conclusion"] = item.conclusion
                prose[prefix + ".gap"] = item.gap
            else:
                prose[prefix + ".statement"] = item.statement
    declared = set(report.policy_clause_ids)
    for field, value in prose.items():
        for ref in re.findall(r"(?<![a-zA-Z0-9_-])R-[0-9a-f]{32}(?![a-zA-Z0-9_-])", value):
            if ref not in references:
                issues.append(f"{field}: CITATION_NOT_READ {ref}")
    for i, clause in enumerate(report.policy_clause_ids):
        if clause not in clauses:
            issues.append(f"policy_clause_ids[{i}]: UNKNOWN_POLICY_CLAUSE {clause}")
    # Only explicit identifiers in the candidate count. Reading a clause is not using it.
    for clause in sorted(clauses.keys() - declared):
        token = re.compile(r"(?<![A-Za-z0-9_/#:-])" + re.escape(clause) + r"(?![A-Za-z0-9_/#:-])")
        for field, value in prose.items():
            if token.search(value):
                issues.append(f"{field}: POLICY_NOT_LISTED {clause}")
    for i, res in enumerate(report.resolutions):
        if question_ids is not None and res.question_id not in question_ids:
            hint = "本次无历史待查问题，resolutions 必须为 []，勿填 Q1–Q5" if not question_ids else "仅限本次检索到的历史 open_question id，勿填 Q1–Q5"
            issues.append(f"resolutions[{i}].question_id: UNKNOWN_RESOLUTION_BASIS {res.question_id} ({hint})")
        if not 0 <= res.fact_index < len(report.facts):
            issues.append(f"resolutions[{i}].fact_index: UNKNOWN_RESOLUTION_BASIS {res.fact_index}")
    return issues
