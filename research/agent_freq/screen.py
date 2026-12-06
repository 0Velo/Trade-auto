"""agent_freq 1단계: 학습 구간(2021-03 ~ 2023-12) 만. tf×방향별 필터 그리드 × 청산 6개.
python screen.py TF SIDE  → results/agent_freq/screen_TF_SIDE.csv.gz"""
import itertools
import sys
import time

import numba as nb
import numpy as np
import pandas as pd

sys.path.insert(0, '/home/user/bitback-signal/research/agent_short')
from lib import i15  # noqa: E402

C = '/tmp/claude-0/s/731068033141/scratchpad/freq'
R = '/home/user/bitback-signal/results/agent_freq'
NX = 6
T0, T1 = i15('2021-03-01'), i15('2024-01-01')
YB = [i15('2021-03-01'), i15('2022-01-01'), i15('2023-01-01'), i15('2024-01-01')]
TRIGS = [('rsi14', 20), ('rsi14', 25), ('rsi14', 30), ('rsi14', 35), ('rsi2', 5), ('rsi2', 10), ('bb', 0), ('pull', 25), ('pull', 30)]
TRENDS = ['none', 'ema200']
CGS = [None, -5, 0, 3, 5]
BGS = [None, -5, 0, 3, 5, 'sma']
DVS = [None, 3, 4, 4.75, 6]
R24 = [None, -8, -4, 0]
SMA = {'15m': 'bsma7', '1h': 'bsma20', '4h': 'bsma50'}


@nb.njit(cache=True)
def greedy(ci, e, x, mask):
    n = len(e)
    take = np.zeros(n, np.bool_)
    cur = -1
    nxt = -1
    for j in range(n):
        if not mask[j]:
            continue
        if ci[j] != cur:
            cur = ci[j]
            nxt = -1
        if e[j] <= nxt:
            continue
        take[j] = True
        nxt = x[j]
    return take


def trig_mask(df, trig, L):
    if trig == 'rsi14':
        return df.r14.to_numpy() < L
    if trig == 'rsi2':
        return df.r2.to_numpy() < L
    if trig == 'bb':
        return df.bb.to_numpy()
    return (df.r14.to_numpy() < L) & (df.r14p.to_numpy() >= L)


def base_days():
    """현재 전략(LONG_B) 학습 구간 진입일 (KST)."""
    df = pd.read_pickle(f'{C}/c_15m_1.pkl')
    df = df[(df.e >= T0) & (df.e < T1)].reset_index(drop=True)
    m = (df.r14 < 25) & (df.cg >= 5) & (df.bg >= 5) & (df.dv >= 4.75) & (df.r24 > -8)
    tk = greedy(df.ci.to_numpy(), df.e.to_numpy(), df.x0.to_numpy(), m.to_numpy())
    return np.unique((df.e.to_numpy()[tk] + 36) // 96)


def main(tf, side):
    df = pd.read_pickle(f'{C}/c_{tf}_{side}.pkl')
    df = df[(df.e >= T0) & (df.e < T1)].reset_index(drop=True)
    ci, e = df.ci.to_numpy(), df.e.to_numpy()
    day = (e + 36) // 96
    bdays = base_days()
    isnew = ~np.isin(day, bdays)
    ndays_total = (T1 - T0) // 96
    X = [df[f'x{i}'].to_numpy() for i in range(NX)]
    M = [df[f'm{i}'].to_numpy().astype(np.float64) for i in range(NX)]
    RR = [df[f'why{i}'].to_numpy() for i in range(NX)]
    cg, bg, dv, r24 = (df[k].to_numpy() for k in ('cg', 'bg', 'dv', 'r24'))
    yi = np.searchsorted(YB, e, side='right') - 1
    rows = []
    st = time.time()
    with np.errstate(invalid='ignore'):
        pre = {}
        for (trig, L), trd in itertools.product(TRIGS, TRENDS):
            m0 = trig_mask(df, trig, L)
            if trd == 'ema200':
                m0 = m0 & df.tr.to_numpy()
            for cgv in CGS:
                m1 = m0 if cgv is None else m0 & (cg >= cgv)
                for bgv in BGS:
                    if bgv is None:
                        m2 = m1
                    elif bgv == 'sma':
                        m2 = m1 & df[SMA[tf]].to_numpy()
                    else:
                        m2 = m1 & (bg >= bgv)
                    for dvv in DVS:
                        m3 = m2 if dvv is None else m2 & (dv >= dvv)
                        for rv in R24:
                            m4 = m3 if rv is None else m3 & (r24 > rv)
                            if m4.sum() < 30:
                                continue
                            for xi in range(NX):
                                tk = greedy(ci, e, X[xi], m4)
                                m = M[xi][tk]
                                n = len(m)
                                if n < 30:
                                    continue
                                sdv = m.std(ddof=1)
                                yy = [m[yi[tk] == k] for k in range(3)]
                                cc = ci[tk]
                                cnt = np.bincount(cc, minlength=46)
                                sm = np.bincount(cc, weights=m, minlength=46)
                                ok = cnt >= 3
                                dd = day[tk]
                                nw = isnew[tk]
                                rows.append(dict(tf=tf, side=side, trig=trig, L=L, trend=trd, cg=cgv, bg=bgv, dv=dvv, r24=rv, xi=xi,
                                                 n=n, win=float((m > 0).mean()), avg=float(m.mean()),
                                                 t=float(m.mean() / (sdv / np.sqrt(n))) if sdv > 0 else np.nan,
                                                 liq=int((RR[xi][tk] == 4).sum()),
                                                 y0=float(yy[0].mean()) if len(yy[0]) else np.nan, ny0=len(yy[0]),
                                                 y1=float(yy[1].mean()) if len(yy[1]) else np.nan, ny1=len(yy[1]),
                                                 y2=float(yy[2].mean()) if len(yy[2]) else np.nan, ny2=len(yy[2]),
                                                 cpos=int((sm[ok] > 0).sum()), ctot=int(ok.sum()),
                                                 days=len(np.unique(dd)) / ndays_total, newdays=len(np.unique(dd[nw])) / ndays_total,
                                                 n_new=int(nw.sum()), avg_new=float(m[nw].mean()) if nw.any() else np.nan))
            print(trig, L, trd, len(rows), round(time.time() - st), flush=True)
    pd.DataFrame(rows).to_csv(f'{R}/screen_{tf}_{side}.csv.gz', index=False)


if __name__ == '__main__':
    main(sys.argv[1], int(sys.argv[2]))
