"""최종 후보 3개 (검증에서 확정, 이후 수정 없음) + 비교 기준(봇 현재 qv24, random) 을 학습/검증/최종 전 구간에 한 번 실행.
cons=1 (보수적) 이 본 결과, cons=2 (봉 모양 가정) 는 민감도 참고."""
import numpy as np, pandas as pd
from port import simulate
C = '/home/user/bitback-signal/research/agent_rank/cache/'
R = '/home/user/bitback-signal/results/agent_rank/'
z = np.load(C + 'panel.npz'); close4 = z['b4'][3]; coins = list(z['coins'])
T8 = {'BTC', 'ETH', 'SOL', 'XRP', 'BNB', 'DOGE', 'ADA', 'AVAX'}
CANDS = {
    'F1 m24 10%x5 new2': dict(key='m24', pct=0.10, maxpos=5, max_new=2),
    'F2 m24 4%x12 new4': dict(key='m24', pct=0.04, maxpos=12, max_new=4),
    'F3 m24 2%x25 new4': dict(key='m24', pct=0.02, maxpos=25, max_new=4),
    'REF bot qv24 10%x5 new2': dict(key='qv24', pct=0.10, maxpos=5, max_new=2),
    'REF qv24 4%x12 new4': dict(key='qv24', pct=0.04, maxpos=12, max_new=4),
    'REF qv24 2%x25 new4': dict(key='qv24', pct=0.02, maxpos=25, max_new=4),
}
rows, eqs = [], {}
for cons in [1, 2]:
    f = pd.read_pickle(C + f'sig_c{cons}.pkl')
    for per in ['train', 'val', 'final']:
        for name, kw in list(CANDS.items()) + [('REF random 10%x5 new2', None)]:
            if kw is None:
                rs = [simulate(f, close4, per, key='random', pct=0.10, maxpos=5, max_new=2, rng=np.random.default_rng(s)) for s in range(10)]
                r = {a: float(np.median([x[a] for x in rs])) for a in rs[0]}
                rows.append(dict(cons=cons, period=per, name=name, **r))
                continue
            r, taken, ff, eqc = simulate(f, close4, per, record=True, **kw)
            tj = np.array([x[0] for x in taken]); m = ff.m.to_numpy()[tj]; sub = ff.iloc[tj]
            pnl = np.array([x[4] for x in taken], float)
            lg = sub.side.to_numpy() > 0
            t8 = np.array([coins[c] in T8 for c in sub.coin])
            pc = sub.assign(m=m).groupby('coin').m.agg(['size', 'mean'])
            pc = pc[pc['size'] >= 5]
            r.update(pf=float(m[m > 0].sum() / -m[m <= 0].sum()), hold_h=float(sub.hold_h.mean()), med_m=float(np.median(m)),
                     worst=float(m.min()), n_long=int(lg.sum()), avg_long=float(m[lg].mean()) if lg.any() else np.nan,
                     n_short=int((~lg).sum()), avg_short=float(m[~lg].mean()) if (~lg).any() else np.nan,
                     avg_t8=float(m[t8].mean()) if t8.any() else np.nan, n_t8=int(t8.sum()),
                     avg_rest=float(m[~t8].mean()) if (~t8).any() else np.nan, n_rest=int((~t8).sum()),
                     coins_plus=f'{int((pc["mean"] > 0).sum())}/{len(pc)}', usdt_pnl=float(np.nansum(pnl)),
                     n_stop=int((sub.reason == 0).sum()), n_time=int((sub.reason == 4).sum()))
            rows.append(dict(cons=cons, period=per, name=name, **r))
            if cons == 1:
                from port import bar_range
                b0, b1 = bar_range(per)
                t = pd.date_range('2021-01-01', periods=close4.shape[1], freq='4h', tz='UTC')[b0:b1 + 1]
                eqs[f'{name}|{per}'] = pd.Series(eqc[:len(t)], index=t[:len(eqc)]).resample('ME').last()
d = pd.DataFrame(rows)
d.to_csv(R + 'final_metrics.csv', index=False)
pd.concat(eqs, axis=1).to_csv(R + 'equity_monthly.csv')
pd.set_option('display.width', 300); pd.set_option('display.max_rows', 300); pd.set_option('display.max_columns', 40)
cols = ['cons', 'period', 'name', 'end', 'mdd', 'n', 'win', 'avg_m', 'med_m', 'pf', 'avg_mp', 'liq', 'skip_m', 'n_sig', 'hold_h',
        'avg_long', 'avg_short', 'n_long', 'n_short', 'avg_t8', 'avg_rest', 'coins_plus', 'worst', 'n_stop', 'n_time']
print(d[[c for c in cols if c in d]].round(4).to_string())
