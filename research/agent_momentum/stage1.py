"""1단계: 학습 구간(2021-03 ~ 2023-12)만. 신호 계열 × 기본 청산 4종.
사용: python stage1.py {xs|tsm|brk}"""
import itertools
import json
import sys
import time

import pandas as pd

from core import load_panel, load_path15, period_idx, run, stats
from signals import Ctx, brk, tsm, xs

FAM = sys.argv[1] if len(sys.argv) > 1 and __name__ == '__main__' else 'xs'
OUT = f'/home/user/bitback-signal/research/agent_momentum/cache/stage1_{FAM}.csv'

# 기본 청산 4종 (가격 % 단위, 증거금 = ×10)
EXITS = {
    'E1_sl7': dict(tp=0, sl=7, maxh=720),                       # 신호청산 위주, 손절 7%
    'E2_tp1': dict(tp=1, sl=5, maxh=72),                        # 사용자 선호: 익절 +1% (증거금 +10%)
    'E3_trail': dict(tp=0, sl=5, ta=3, td=1.5, maxh=336),       # 트레일: +3% 에서 켜고 1.5% 뒤따라감
    'E4_tp5be': dict(tp=5, sl=3, be_t=1, be_l=0.2, maxh=168),   # 익절 5%, 손절 3%, +1% 가면 본절(+0.2%)
}

if FAM == 'xs':
    GRID = [dict(L=L, skip=sk, score=sc, R=R, K=K, side=sd, regime=rg) for L, sk, sc, R, K, sd, rg in itertools.product(
        [3, 7, 14, 30, 60], [0, 1], ['ret', 'radj'], [1, 3, 7], [3, 5], ['long', 'short', 'both'], ['none', 'align'])]
    f = lambda ctx, p: xs(ctx, **p)  # noqa: E731
    use_hold = True
elif FAM == 'tsm':
    GRID = [dict(L=L, theta=th, k=k, side=sd, regime=rg) for L, th, k, sd, rg in itertools.product(
        [3, 7, 14, 30, 60], [0, 0.5, 1.0], [4, 24], ['long', 'short', 'both'], ['none', 'align'])]
    f = lambda ctx, p: tsm(ctx, **p)  # noqa: E731
    use_hold = True
else:
    GRID = [dict(k=k, N=N, vm=vm, trend=tr, regime=rg, side=sd) for k, N, vm, tr, rg, sd in itertools.product(
        [1, 4], [20, 55], [0, 1.5, 2.5], ['none', 'ema200'], ['none', 'align'], ['long', 'short', 'both'])]
    f = lambda ctx, p: brk(ctx, **p)  # noqa: E731
    use_hold = False

if __name__ == '__main__':
    arr, t, coins = load_panel()
    ctx = Ctx(arr, coins)
    P = load_path15()   # 청산 경로 15분봉, cons=2
    i0, i1 = period_idx(t, 'train')
    rows = []
    t0 = time.time()
    for p in GRID:
        ent, hold = f(ctx, p)
        for en, ex in EXITS.items():
            tr = run(arr, ent, hold, use_hold, ctx.unit_pct, ex, i0, i1, path=P)
            s = stats(tr, coins)
            rows.append(dict(fam=FAM, sig=json.dumps(p), exit=en, **s))
    df = pd.DataFrame(rows)
    df.to_csv(OUT, index=False)
    print(FAM, '조합', len(df), f'{time.time() - t0:.0f}s')
