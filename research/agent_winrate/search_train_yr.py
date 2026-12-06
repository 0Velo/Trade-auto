"""(2차: 연도별 안정성 컬럼 추가, 같은 격자) 학습 구간(2021-03~2023) 전 코인에서 격자 탐색. 검증/최종 데이터는 여기서 안 씀."""
import itertools
import sys
import time
sys.path.insert(0, '/home/user/bitback-signal/research/agent_winrate')
import numpy as np
import pandas as pd
import wrlib as W

a = W.load_all()
a = a[W.period_mask(a, 'train')].reset_index(drop=True)
cid = a.cid.to_numpy(); ii = a.i.to_numpy(); ncoin = int(cid.max()) + 1
yr = (a.t.dt.year.to_numpy() - 2021).astype(int)

TRIG = {'R14<25': a.s_rsi14 < 25, 'R14<30': a.s_rsi14 < 30, 'R14<35': a.s_rsi14 < 35, 'R2<5': a.s_rsi2 < 5}
T15 = {'-': True, 'ema200': a.s_dema200 > 0}
H4 = {'-': True, 'h4>ema200': a.s_h4_dema200 > 0, 'h4>ema200+5%': a.s_h4_dema200 > 0.05}
BTC = {'-': True, 'btc4h>ema200': a.s_btc_h4_dema200 > 0, 'btc4h>ema200+5%': a.s_btc_h4_dema200 > 0.05}
VOL = {'-': True, 'liqσ>=2.5(저변동)': a.liq_sig >= 2.5, 'liqσ<=2.0(고변동)': a.liq_sig <= 2.0}
R24 = {'-': True, 'r24>-8%': a.s_r24h > -0.08, 'r24<-5%': a.s_r24h < -0.05}
SIDE = {'both': True, 'long': a.side == 1, 'short': a.side == -1}
EXIT = {(2, s, n): None for s in (7, 4, 2) for n in (None, 2, 3)}   # tp1%, 청산/봇손절6%/4%, 시간 없음/24h/3d
for k in EXIT:
    EXIT[k] = W.outcome(a, *k)
EXN = {7: '청산9.5%', 4: '손절6%', 2: '손절4%'}
TN = {None: '30일', 2: '24h', 3: '3일'}


def arr(x):
    return np.ones(len(a), bool) if x is True else x.to_numpy()


dims = [TRIG, T15, H4, BTC, VOL, R24, SIDE]
dims = [{k: arr(v) for k, v in d.items()} for d in dims]
rows = []
t0 = time.time()
for ex, (m, bars, reason) in EXIT.items():
    exitbar = ii + bars
    for combo in itertools.product(*[d.items() for d in dims]):
        mask = combo[0][1].copy()
        for _, v in combo[1:]:
            mask &= v
        if mask.sum() < 200:
            rows.append(dict(zip(['trig', 't15', 'h4', 'btc', 'vol', 'r24', 'side'], [c[0] for c in combo]), exit=f'{EXN[ex[1]]}/{TN[ex[2]]}', n=0))
            continue
        take = W._greedy(cid, ii, exitbar, mask)
        mm = m[take]; n = len(mm)
        cs = np.bincount(cid[take], weights=mm, minlength=ncoin); cn = np.bincount(cid[take], minlength=ncoin)
        sd = mm.std(ddof=1) if n > 1 else np.nan
        rows.append(dict(zip(['trig', 't15', 'h4', 'btc', 'vol', 'r24', 'side'], [c[0] for c in combo]), exit=f'{EXN[ex[1]]}/{TN[ex[2]]}',
                         n=n, win=(mm > 0).mean(), liq=int((reason[take] == 1).sum()), avg=mm.mean(), tstat=mm.mean() / sd * np.sqrt(n),
                         npos=int((cs > 0).sum()), ncoin=int((cn > 0).sum()),
                         **{f'avg{2021+y}': (mm[yr[take] == y].mean() if (yr[take] == y).sum() > 30 else np.nan) for y in range(3)},
                         **{f'n{2021+y}': int((yr[take] == y).sum()) for y in range(3)}))
    print(ex, len(rows), round(time.time() - t0), flush=True)
r = pd.DataFrame(rows)
r.to_csv('/home/user/bitback-signal/results/agent_winrate/train_grid_yr.csv', index=False)
print('combos', len(r), 'evaluated(n>=200 candidates)', (r.n > 0).sum())
