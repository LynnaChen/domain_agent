import pytest
from radar5.legacy.evaluation import CASES, packet_set, summarize


def test_blind_pairing_and_swapped_disagreement():
    base = dict.fromkeys(CASES, '是否值得关注？')
    new = dict(zip(CASES, ['什么证明量产？', '温度流量能否统一？', '哪家公司的产品？', '价格有可核实来源吗？']))
    packets, key = packet_set(base, new, 'fixture', ['identity', 'price'])
    assert len(packets) == 6
    ballots = {}
    for k, packet in packets.items():
        assert 'candidate' not in packet
        winner = 'A' if key[k][0] == 'candidate' else 'B'
        ballots[k] = dict(winner=winner, reason='问题具体', excerpt=packet['source'][:5], packet_hash=packet['packet_hash'])
    ballots['price-swap']['winner'] = 'TIE'
    assert summarize(packets, key, ballots) == dict(sampling='candidate', conditions='candidate',
                                                     identity='candidate', price='human_review')
    ballots['sampling']['excerpt'] = '不存在的引文'
    with pytest.raises(ValueError):
        summarize(packets, key, ballots)

