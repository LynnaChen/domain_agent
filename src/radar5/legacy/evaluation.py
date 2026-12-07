"""Make four blind judge packets offline. Accept human or model ballots as JSON."""
import argparse
import hashlib
import json
from pathlib import Path

CASES = {
    'sampling': '甲公司冷板 A 在 20°C 开始送样。尚无批量交付记录。',
    'conditions': '样品 A 在 25°C、3 L/min 下为 2.0 kW。样品 B 在 15°C、5 L/min 下为 2.8 kW。',
    'identity': '甲公司和乙公司都有名为 Aqua-X 的产品。只有甲公司公告称已开始量产。',
    'price': '甲公司确认 Aqua-X 已量产，本次公告未披露价格。',
}
RUBRIC = '只依据给定原文。哪个追问抓住了可能改变判断的局限，说明应找哪项可核实证据？无依据的预设扣分。忽略篇幅。返回 packet_hash 原值、winner=A/B/TIE、excerpt=逐字原文片段、reason=简要理由。'


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def packet_set(left, right, seed, reverse):
    if set(left) != set(CASES) or set(right) != set(CASES):
        raise ValueError('Both answer files require exactly the four case keys')
    if len(reverse) > 2 or len(set(reverse)) != len(reverse) or set(reverse) - CASES.keys():
        raise ValueError('At most two distinct case IDs for swapped review')
    packets, keys = {}, {}
    for case, source in CASES.items():
        if any(not isinstance(x[case], str) or not x[case].strip() for x in (left, right)):
            raise ValueError('Every case needs two non-empty candidate questions')
        swapped = hashlib.sha256((seed + case).encode()).digest()[0] % 2
        for order in range(1 + int(case in reverse)):
            key = case if not order else case + '-swap'
            pair = ('baseline', 'candidate') if swapped == order else ('candidate', 'baseline')
            answers = dict(baseline=left[case], candidate=right[case])
            packets[key] = dict(source=source, A=answers[pair[0]], B=answers[pair[1]], instruction=RUBRIC)
            raw = json.dumps(packets[key], sort_keys=True, ensure_ascii=False).encode()
            packets[key]['packet_hash'] = hashlib.sha256(raw).hexdigest()
            keys[key] = pair
    return packets, keys


def summarize(packets, keys, ballots):
    if set(ballots) != set(packets):
        raise ValueError('Expected exactly one ballot per packet')
    outcomes = {}
    for key, ballot in ballots.items():
        if ballot.get('packet_hash') != packets[key]['packet_hash']:
            raise ValueError('Ballot belongs to a different pair or rubric')
        excerpt = ballot['excerpt']
        if not isinstance(excerpt, str) or not excerpt.strip() or excerpt not in packets[key]['source']:
            raise ValueError('Judge excerpt must be in the original source')
        winner = ballot['winner']
        if winner not in ('A', 'B', 'TIE') or not ballot['reason'].strip():
            raise ValueError('Invalid ballot')
        outcomes[key] = 'tie' if winner == 'TIE' else keys[key][int(winner == 'B')]
    return {k: ('human_review' if outcomes.get(k+'-swap', outcomes[k]) != outcomes[k] else outcomes[k]) for k in CASES}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('baseline')
    parser.add_argument('candidate')
    parser.add_argument('--seed', required=True, help='Private experiment seed; keep it away from the judge')
    parser.add_argument('--swap', nargs='*', default=[])
    parser.add_argument('--ballots')
    args = parser.parse_args()
    packets, keys = packet_set(read(args.baseline), read(args.candidate), args.seed, args.swap)
    output = summarize(packets, keys, read(args.ballots)) if args.ballots else packets
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
