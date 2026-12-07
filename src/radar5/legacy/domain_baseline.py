"""Selected demo_4 citation and finalization functions, relocated into radar5."""


import hashlib
import json
from copy import deepcopy
from radar5.legacy.baseline import _verified_quote, verify_quote
from radar5.domain.contracts import Quote, EvidenceProposal, EvidenceRecord


def digest(value) -> str:
    raw = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def validate_question_refs(state: dict, refs) -> None:
    if len({r.question_id for r in refs}) != len(refs):
        raise ValueError("Duplicate question references")
    for ref in refs:
        current = state.get("questions", {}).get(ref.question_id)
        if current is None or current["revision"] != ref.revision:
            raise ValueError("Unknown or stale question revision")

def make_evidence(state: dict, proposal, store) -> dict:
    validate_question_refs(state, proposal.questions)
    _, quote = _verified_quote(state, proposal.quote, store)
    eid = "E-" + digest(quote.model_dump(mode="json"))
    previous = state.get("evidence", {}).get(eid)
    if previous and previous["traceability"] in {"REVOKED", "REJECTED"}:
        raise ValueError("Revoked evidence requires explicit Harness review, not model resubmission")
    return EvidenceRecord(evidence_id=eid, quote=quote, questions=proposal.questions,
                          traceability="PASSED",
                          semantic_review=previous["semantic_review"] if previous else "NOT_REVIEWED",
                          reasons=previous["reasons"] if previous else []).model_dump(mode="json")


def merge_evidence(previous: dict | None, update: dict | None) -> dict:
    result = deepcopy(previous or {})
    for key, value in (update or {}).items():
        incoming = EvidenceRecord.model_validate(value).model_dump(mode="json")
        if key != incoming["evidence_id"]:
            raise ValueError("Evidence map key does not match evidence ID")
        if key in result:
            old = EvidenceRecord.model_validate(result[key]).model_dump(mode="json")
            if old["quote"] != incoming["quote"]:
                raise ValueError("Cannot rewrite the quote under an existing evidence ID")
            refs = {(r["question_id"], r["revision"]): r for r in old["questions"]}
            refs.update({(r["question_id"], r["revision"]): r for r in incoming["questions"]})
            incoming["questions"] = [refs[k] for k in sorted(refs)]
        # Harness may revoke a record; this reducer must not preserve an old PASSED flag.
        result[key] = incoming
    return result


def expose(work, document_id, pieces):
    meta = work['documents'][document_id]
    rendered = []
    for piece in pieces:
        text = piece['text']
        # Stay within the existing quote limit without asking the model to copy text.
        for offset in range(0, len(text), 800):
            chunk = text[offset:offset + 800]
            span = {'document_id': document_id, 'document_version': meta['version'],
                    'paragraph_id': piece['paragraph_id'],
                    'start': piece.get('start', 0) + offset,
                    'end': piece.get('start', 0) + offset + len(chunk)}
            rid = 'R-' + digest(span)[:20]
            old = work.setdefault('source_refs', {}).get(rid)
            if old is not None and old != span:
                raise ValueError('Citation handle collision')
            work['source_refs'][rid] = span
            rendered.append({**piece, 'start': span['start'], 'end': span['end'],
                             'text': chunk, 'citation_id': rid})
    return rendered

def resolve(work, citation_id, store):
    span = work.get('source_refs', {}).get(citation_id)
    if span is None:
        raise ValueError('Unknown citation: use a citation_id from supplied or read source text')
    meta = work['documents'].get(span['document_id'])
    if meta is None or meta['version'] != span['document_version']:
        raise ValueError('Citation source version changed; read the current source again')
    document = store.load(meta)
    paragraph = next(p['text'] for p in document['paragraphs'] if p['paragraph_id'] == span['paragraph_id'])
    quote = Quote(document_id=span['document_id'], document_version=span['document_version'],
                  paragraph_id=span['paragraph_id'], text=paragraph[span['start']:span['end']])
    verify_quote(work, quote, store)
    return quote


def bind_citations(work, qid, citations, store):
    question = work.get('questions', {}).get(qid)
    if question is None:
        raise ValueError('Unknown question; set the five questions first')
    ref = {'question_id': qid, 'revision': question['revision']}
    ids, accepted, errors = [], [], []
    for rid in dict.fromkeys(citations):
        try:
            if rid.startswith('E-'):
                old = work.get('evidence', {}).get(rid)
                if old is None or old['traceability'] != 'PASSED' or old['semantic_review'] == 'HUMAN_REJECTED':
                    raise ValueError('Unknown or revoked evidence')
                quote = Quote.model_validate(old['quote'])
                verify_quote(work, quote, store)
            else:
                quote = resolve(work, rid, store)
            item = make_evidence(work, EvidenceProposal(proposal_id=rid, questions=[ref],
                                 quote=quote, interpretation=''), store)
            eid = item['evidence_id']
            work['evidence'] = merge_evidence(work.get('evidence', {}), {eid: item})
            ids.append(eid)
            accepted.append({'citation_id': rid, 'proposal_id': rid, 'evidence_id': eid})
        except (ValueError, KeyError) as exc:
            errors.append({'citation_id': rid, 'reason': str(exc)})
    return ref, list(dict.fromkeys(ids)), accepted, errors


def finalization_readiness(state):
    refs = {(qid, q['revision']) for qid, q in state.get('questions', {}).items()}
    usable = []
    for eid, item in state.get('evidence', {}).items():
        doc = state.get('documents', {}).get(item['quote']['document_id'], {})
        if (doc.get('origin') in {'CURRENT', 'DATABASE', 'WEB'}
                and item.get('traceability') == 'PASSED' and item.get('semantic_review') != 'HUMAN_REJECTED'
                and any((q['question_id'], q['revision']) in refs for q in item.get('questions', []))):
            usable.append(eid)
    pending = bool(state.get('research_submission_repair'))
    issues = any(c.get('submission_issues') for c in state.get('dimension_checks', {}).values())
    return {'ready': bool(usable) and not pending and not issues,
            'registered_evidence_count': len(state.get('evidence', {})),
            'usable_source_evidence_count': len(usable), 'pending_submission': pending or issues,
            'question_statuses': {qid: c.get('status', 'NOT_RUN')
                                  for qid, c in state.get('dimension_checks', {}).items()}}

NEXT_ACTION = ('用 update_research 修正被拒绝的问题；已接收的其他判断和引用保留。'
               '引用正文旁 R- 编号或已接收 E- 编号，程序自动维护出处。'
               '不重复填写版本或抄写原文，不必提交笔记。必要时先读资料；读取计入总预算，但不占失败提交修复次数。')


def _target(item):
    for key in ('proposal_id', 'question_id', 'note_id', 'read_id', 'conflict_id', 'item_id'):
        if item.get(key):
            return key + ':' + str(item[key])
    return '__submission__'


def failed_submission(state, *, call_id, code, details=None):
    previous = state.get('research_submission_repair') or {}
    return {'epistemic_type': 'CONTROL_FEEDBACK_NOT_EVIDENCE', 'status': 'PENDING',
            'failed_call_id': call_id, 'code': code,
            'research_revision': state.get('research_revision', 0),
            'pending_items': {**deepcopy(previous.get('pending_items', {})),
                              '__submission__': {'code': code, **(details or {})}},
            'last_attempt_committed': False, 'next_action': NEXT_ACTION}


def submission_receipt(state, arguments, result, call_id):
    """Preserve unresolved earlier items across partial and empty submissions."""
    prior = state.get('research_submission_repair') or {}
    pending = deepcopy(prior.get('pending_items', {}))
    if result.get('status') not in {'SUCCESS', 'PARTIAL'}:
        return failed_submission(state, call_id=call_id, code='SUBMISSION_NOT_COMMITTED',
            details={'status': result.get('status'), 'fields': result.get('fields', []),
                     'message': result.get('reason', 'Evidence submission did not complete')})
    accepted = {'proposal_id:' + x['proposal_id'] for x in result.get('accepted_evidence', [])}
    accepted.update('question_id:' + x['question']['question_id'] for x in result.get('checks', [])
                    if not x.get('submission_issues'))
    accepted.update('note_id:' + x['note_id'] for x in result.get('research_notes', []))
    accepted.update('read_id:' + x['read_id'] for x in result.get('processed_reads', []))
    accepted.update('conflict_id:' + x for x in result.get('accepted_conflicts', []))
    accepted.update('item_id:' + x for x in result.get('accepted_items', []))
    rejected = {_target(item): item for item in result.get('rejected', [])}
    accepted.update('conflict_id:' + x['conflict_id'] for x in arguments.get('conflicts', [])
                    if isinstance(x, dict) and x.get('conflict_id') and 'conflict_id:' + x['conflict_id'] not in rejected)
    for target in accepted:
        pending.pop(target, None)
    if accepted:
        pending.pop('__submission__', None)
    pending.update(deepcopy(rejected))
    if not pending:
        return None
    return {'epistemic_type': 'CONTROL_FEEDBACK_NOT_EVIDENCE', 'status': 'PENDING',
            'failed_call_id': call_id, 'code': 'SUBMISSION_ITEMS_PENDING',
            'research_revision': state.get('research_revision', 0), 'pending_items': pending,
            'last_attempt_committed': bool(accepted), 'next_action': NEXT_ACTION}
