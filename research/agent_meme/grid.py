"""펌프/덤프 평균회귀 그리드 — 학습·검증 구간만 계산 (최종 구간은 이 스크립트에서 절대 안 돌림).

사전 고정한 선택 절차 (결과 보기 전에 정함):
  학습 통과: 거래 ≥150, 거래 코인 ≥10, 평균 증거금수익 >0, PF >1.1, 플러스 코인 비율 ≥50%
  학습 순위: 거래당 증거금수익의 t-통계 (mean/sd*sqrt(n))
  → 학습 상위 20개 + (익절 1% 고정 조합 중 학습 상위 10개) 를 검증에 그대로 적용
  검증 통과: 거래 ≥100, 평균 >0, PF >1.1, 플러스 코인 비율 ≥50%
  최종 후보: 검증 t-통계 상위 2개 + 익절 1% 조합 중 검증 통과 최상위 1개 (최대 3개)
"""
import itertools
import json
import sys
import time

import numpy as np
import pandas as pd

sys.path.insert(0, '/home/user/bitback-signal/research/agent_meme')
from common import TRAIN, VAL, coins, entry_signal, features, load, period_idx, sim  # noqa: E402

OUT = '/home/user/bitback-signal/results/agent_meme'

ABS = {1: (4, 6, 10), 4: (8, 12, 20), 12: (12, 20, 30), 24: (15, 25, 40)}
ZS = (3, 4, 5, 6)
DEV = {24: (4, 6, 8), 72: (4, 6, 8), 168: (4, 6, 8)}
ENTRIES = []
for side in (-1, 1):
    for vol in (0, 3):
        for conf in (0, 1):
            for n, ts in ABS.items():
                ENTRIES += [('abs', side, n, t, vol, conf) for t in ts]
            for n in ABS:
                ENTRIES += [('z', side, n, t, vol, conf) for t in ZS]
            for n, ts in DEV.items():
                ENTRIES += [('dev', side, n, t, vol, conf) for t in ts]
EXITS = list(itertools.product((0.01, 0.02, 0.03, 0.05), (0.03, 0.05, 0.095), (6, 24, 72)))
COMBOS = [(e, x) for e in ENTRIES for x in EXITS]


def main():
    cs = coins()
    nE, nX = len(ENTRIES), len(EXITS)
    print(f'코인 {len(cs)}개, 진입 {nE} × 청산 {nX} = 조합 {nE * nX}', flush=True)
    # stats[entry, exit, coin, period(0 train,1 val), field] field: n, sum, sumsq, wins, liq, pos, neg, bars
    st = np.zeros((nE, nX, len(cs), 2, 8))
    t0 = time.time()
    for ci, s in enumerate(cs):
        df = load(s)
        f = features(df)
        o, h, l, c = (df[k].to_numpy() for k in ('open', 'high', 'low', 'close'))
        a0, a1 = period_idx(df.index, TRAIN)
        b0, b1 = period_idx(df.index, VAL)
        for ei, (kind, side, n, thr, vol, conf) in enumerate(ENTRIES):
            sg = entry_signal(f, kind, side, n, thr, vol, conf)
            for xi, (tp, sl, hold) in enumerate(EXITS):
                for pi, (i0, i1) in enumerate(((a0, a1), (b0, b1))):
                    if i1 <= i0:
                        continue
                    _, r, b, x = sim(o, h, l, c, sg, side, tp, sl, hold, i0, i1)
                    if len(r):
                        st[ei, xi, ci, pi] = (len(r), r.sum(), (r * r).sum(), (r > 0).sum(), (x == 2).sum(),
                                              r[r > 0].sum(), -r[r <= 0].sum(), b.sum())
        print(f'{s} {time.time() - t0:.0f}s', flush=True)
    np.save(f'{OUT}/grid_stats.npy', st)
    json.dump({'coins': cs, 'entries': ENTRIES, 'exits': EXITS}, open(f'{OUT}/grid_meta.json', 'w'))


if __name__ == '__main__':
    main()
