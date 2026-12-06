"""agent_freq 1단계 준비: tf 별 '느슨한 트리거' 후보 봉 전체 + 특징 + 청산별 결과를 미리 계산 (agent_short 캐시/시뮬 재사용).
진입 = 신호 tf 봉 마감 시각의 15m 시가 (봇: 마지막 마감 15m 종가 ≈ 같은 값). 청산은 15m 봉, cons=1 (보수적)."""
import sys
import numpy as np
import pandas as pd
sys.path.insert(0, '/home/user/bitback-signal/research/agent_short')
from lib import Data, TFK, sim_all, exits_args  # noqa: E402

OUT = '/tmp/claude-0/s/731068033141/scratchpad/freq'
EXITS = [dict(tp=10, mh=24), dict(tp=10, mh=12), dict(tp=10, mh=48), dict(tp=10, stop=50, mh=24),
         dict(tp=20, mh=24), dict(tp=10, mh=6)]


def build(D, tf, side):
    k = TFK[tf]
    F = D.tf[tf]
    c = F['close']
    with np.errstate(invalid='ignore'):
        if side > 0:
            r14, r2 = F['rsi14'], F['rsi2']
            trig = (r14 < 35) | (r2 < 10) | (c < F['bb_lo'])
            rr14, rr2 = r14, r2
            rp = F['rsi14p']
            bbf = c < F['bb_lo']
        else:
            trig = (F['rsi14'] > 65) | (F['rsi2'] > 90) | (c > F['bb_hi'])
            rr14, rr2, rp = 100 - F['rsi14'], 100 - F['rsi2'], 100 - F['rsi14p']
            bbf = c > F['bb_hi']
        s = trig & np.isfinite(F['ema200']) & (F['qv24'] >= 5e6)
    ci, mi = np.nonzero(s)
    e = (mi + 1) * k
    ok = e < D.N
    ci, mi, e = ci[ok], mi[ok], e[ok]
    o = np.lexsort((e, ci))
    ci, mi, e = ci[o], mi[o], e[o]
    g = lambda a: a[0, mi] if a.shape[0] == 1 else a[ci, mi]  # noqa: E731
    df = pd.DataFrame(dict(ci=ci, e=e, r14=g(rr14), r2=g(rr2), r14p=g(rp), bb=g(bbf),
                           tr=g(side * (c - F['ema200']) > 0), stk=g((side * (c - F['ema200']) > 0) & (side * (F['ema50'] - F['ema200']) > 0)),
                           cg=g(side * F['cgap4']), bg=g(side * F['bgap4']), dv=g(F['dvol']), r24=g(side * F['ret24']),
                           q=g(F['qv24'])))
    for nm in [x for x in F if x.startswith('bsma')]:
        df[nm] = g(F[nm] == side)
    P = D.p
    sd = np.full(len(e), side, np.int64)
    for xi, ex in enumerate(EXITS):
        x, m, r = sim_all(P[0], P[1], P[2], P[3], ci.astype(np.int64), e.astype(np.int64), sd, *exits_args(ex), 1)
        df[f'x{xi}'] = x
        df[f'm{xi}'] = m.astype(np.float32)
        df[f'why{xi}'] = r.astype(np.int8)
    return df


if __name__ == '__main__':
    import os
    os.makedirs(OUT, exist_ok=True)
    D = Data()
    for tf in ['15m', '1h', '4h']:
        for side in (1, -1):
            df = build(D, tf, side)
            df.to_pickle(f'{OUT}/c_{tf}_{side}.pkl')
            print(tf, side, len(df), flush=True)
