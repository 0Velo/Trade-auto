"""2단계 결과에서 학습 기준으로 후보 고르기 (검증 데이터 안 봄)."""
import json
import pandas as pd
from core import load_panel, load_path15
from signals import Ctx
from baseline import rand_base

pd.set_option('display.width', 280); pd.set_option('display.max_colwidth', 120)
d = pd.concat([pd.read_csv(f'cache/stage2_{p}.csv') for p in (0, 1)])
print('2단계 조합', len(d))
ok = d[(d.n >= 150) & (d.plus_frac >= .6) & (d.liq <= 0.01 * d.n) & (d.pf > 1.1)]
print('필터 통과', len(ok))
print(d.groupby('sig').apply(lambda x: pd.Series(dict(frac_pos=(x.avg > 0).mean(), med=x.avg.median(), best=x.tstat.max()))).to_string())
best = ok.sort_values('tstat', ascending=False).drop_duplicates('sig')
tp1 = ok[ok.exit.str.contains('"tp": 1,') & ok.exit.str.contains('pct')].sort_values('tstat', ascending=False).drop_duplicates('fam')
tp1 = tp1.assign(tag='TP1')
best = best.assign(tag='best')
cand = pd.concat([best, tp1])
arr, t, coins = load_panel(); P = load_path15(); ctx = Ctx(arr, coins)
rb = []
for r in cand.itertuples():
    ex = json.loads(r.exit)
    unit = ctx.unit_pct if ex.pop('unit') == 'pct' else ctx.unit_vol
    bl, bs = rand_base(arr, P, t, ex, 'train', unit)
    rb.append((r.n_long * bl + r.n_short * bs) / r.n)
cand['rand'] = rb
cand['edge'] = cand.avg - cand.rand
cand = cand[cand.edge > 0]
cand.to_csv('cache/cands.csv', index=False)
print(cand[['tag', 'fam', 'sig', 'exit', 'n', 'win', 'avg', 'rand', 'edge', 'pf', 'tstat', 'plus', 'avg_long', 'avg_short', 'hold_h', 'liq']].to_string())
