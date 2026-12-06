"""무작위 진입 기준선: 4h 봉마다 무작위 방향으로 진입 (코인당 1포지션), 같은 청산 규칙.
엣지 = 전략 평균 - (롱비중×무작위롱평균 + 숏비중×무작위숏평균). 시드 3개 평균.
사용: from baseline import rand_base; rand_base(arr, P, ex, period)"""
import json
import os

import numpy as np

from core import period_idx, run, stats, load_panel
from signals import to_1h

CACHE = '/home/user/bitback-signal/research/agent_momentum/cache/baseline.json'
_mem = None


def rand_base(arr, P, t, ex, period, unit):
    global _mem
    if _mem is None:
        _mem = json.load(open(CACHE)) if os.path.exists(CACHE) else {}
    key = json.dumps([ex, period, 'pct' if np.nanmax(unit) == 0.01 and np.nanmin(unit) == 0.01 else 'vol'], sort_keys=True)
    if key in _mem:
        return _mem[key]
    C, N = arr.shape[1:]
    i0, i1 = period_idx(t, period)
    L, S = [], []
    for seed in range(3):
        rng = np.random.default_rng(seed)
        sig = rng.choice([-1, 1], size=(C, N // 4)).astype(np.int8)
        ent = to_1h(sig, 4, N)
        tr = run(arr, ent, np.zeros_like(ent), False, unit, ex, i0, i1, path=P)
        s = stats(tr, None)
        L.append(s['avg_long'])
        S.append(s['avg_short'])
    _mem[key] = (float(np.mean(L)), float(np.mean(S)))
    json.dump(_mem, open(CACHE, 'w'))
    return _mem[key]
