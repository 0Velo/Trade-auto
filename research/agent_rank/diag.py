"""학습 구간만: 군중 크기별, 특징값 분위별 거래당 증거금 수익 (모든 신호)."""
import numpy as np, pandas as pd
f = pd.read_pickle('/home/user/bitback-signal/research/agent_rank/cache/sig_c1.pkl')
f = f[(f.time >= '2021-03-01') & (f.time < '2024-01-01')].copy()
pd.set_option('display.width', 200)
f['cb'] = pd.cut(f.crowd, [0, 1, 2, 4, 8, 15, 100])
print(f.groupby('cb', observed=True).m.agg(['size', 'mean', 'median']).round(4))
print(f.groupby('side').m.agg(['size', 'mean']).round(4))
FE = ['qv24', 'vr', 'brk_atr', 'brk_pct', 'atrp', 'm24', 'm7', 'rs7', 'qvs', 'cs']
# 전체 분위
for c in FE:
    q = pd.qcut(f[c].rank(method='first'), 5, labels=False)
    print(c.ljust(8), ' '.join(f'{v:+.4f}' for v in f.groupby(q).m.mean()))
# 같은 봉 안 순위 (crowd>=3) : 봉 내 백분위 상위/하위 절반
g = f[f.crowd >= 3].copy()
print('within-bar (crowd>=3, n=%d): top-third / mid / bottom-third mean m' % len(g))
for c in FE:
    r = g.groupby('bar')[c].rank(pct=True)
    print(c.ljust(8), f"{g.m[r > 2/3].mean():+.4f} {g.m[(r > 1/3) & (r <= 2/3)].mean():+.4f} {g.m[r <= 1/3].mean():+.4f}")
