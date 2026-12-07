"""Research experiences: visibility and recall, with original audit records intact."""
from copy import deepcopy


class EpisodicMemory:
    @staticmethod
    def eligible(payload, case, matches):
        # A record of this same article must not masquerade as independent history.
        return payload.article_version != case.article.version and payload.article_url != case.article.url

    @staticmethod
    def descriptor_fields(payload):
        return {}

    @staticmethod
    def visible_payload(payload):
        """Project usable findings; never rewrite the persisted research record."""
        value = deepcopy(payload)
        views = value.get('epistemic_views', {})
        blocked = {key: view for key, view in views.items()
                   if view.get('status') == 'STALE' or view.get('verdict') not in {None, 'SUPPORTED'}}
        blocked_text = {view.get('text') for view in blocked.values() if view.get('text')}
        value['events'] = [event for event in value.get('events', [])
                           if event.get('statement') not in blocked_text
                           and event.get('semantic_review') != 'HUMAN_REJECTED']
        value['research_notes'] = [note for note in value.get('research_notes', [])
                                   if 'note:' + note['note_id'] not in blocked]
        for view in blocked.values():
            view['text'] = ''
            view.pop('scope', None)
        value.pop('verification_records', None)
        feedback = value.get('verification_feedback', {})
        value['verification_feedback'] = {key: feedback[key] for key in ('action', 'reason') if key in feedback}
        if any(key.startswith('support:') for key in blocked) and value.get('judgment'):
            value['judgment'] = None
        return value

    @classmethod
    def searchable(cls, payload):
        payload = cls.visible_payload(payload)
        parts = [payload['article_title'], payload['useful_when'], *payload['subjects'],
                 *[event['statement'] for event in payload['events']],
                 *[gap['question'] for gap in payload['gaps']]]
        parts.extend(note['content'] for note in payload.get('research_notes', []))
        for feedback in payload['expert_feedback']:
            parts.extend(feedback[key] for key in ('point', 'reason', 'correction'))
        return ' '.join(parts)
